"""ESP32-CAM yüksek hızlı USB Seri Port (921600 baud) kamera sürücüsü ve canlı önizleme kontrolcüsü."""
from __future__ import annotations

import base64
import struct
import threading
import time
from typing import Any, Iterator

from vince.config import cfg, get_logger
from vince.tools import hardware

log = get_logger("tools.usb_cam")

USB_BAUD = 921600
FRAME_MAGIC = b"\xAA\x55\xFE\xED"
_JPEG_SOI = b"\xff\xd8"
_MAX_FRAME_LEN = 220_000
_MAX_RX_BUF = 512 * 1024

_active_stream_lock = threading.Lock()
_active_serial: Any = None
_active_port: str = ""
_active_live_meta: dict[str, Any] = {}
_pending_cfg: tuple[str, int] | None = None


def is_usb_source(url: str) -> bool:
    s = str(url or "").strip().lower()
    if not s:
        return False
    if s.startswith("usb://") or s == "usb":
        return True
    if s.startswith("com") and s[3:].isdigit():
        return True
    return False


def resolve_usb_port(spec: str = "usb://auto") -> str | None:
    """'usb://COM3', 'COM3' veya 'usb://auto' değerini gerçek COM port adına çözer."""
    raw = str(spec or "").strip()
    low = raw.lower()
    if low.startswith("usb://"):
        body = raw[6:].strip()
    elif low == "usb":
        body = "auto"
    else:
        body = raw

    if body and body.lower() != "auto":
        return body.upper() if body.lower().startswith("com") else body

    ports = hardware.list_serial_ports()
    if not ports:
        return None

    def _score(item: dict[str, str]) -> int:
        desc = str(item.get("description") or "").lower()
        if any(k in desc for k in ("ch340", "cp210", "usb-serial", "esp")):
            return 0
        return 1

    ordered = sorted(ports, key=_score)
    dev = str(ordered[0].get("device") or "").strip()
    return dev or None


def _open_esp_serial(port: str, baud: int = USB_BAUD, timeout: float = 0.2):
    import serial

    ser = serial.Serial(port, baud, timeout=timeout)
    # CH340 / ESP32-CAM-MB reset pinini normal çalışma modunda serbest bırak (EN=HIGH, IO0=HIGH)
    ser.dtr = False
    ser.rts = False
    return ser


def _handshake_usb(ser, timeout_s: float = 4.5) -> dict[str, Any] | None:
    """USB_PING gönderip USB_PONG yanıtını okur; gerekirse tek normal-boot darbesi uygular."""
    deadline = time.monotonic() + timeout_s
    next_ping = time.monotonic() + 0.15
    pulse_at = time.monotonic() + 1.8
    pulsed = False
    saw_any = False
    buf = bytearray()

    while time.monotonic() < deadline:
        now = time.monotonic()
        if not saw_any and not pulsed and now >= pulse_at:
            pulsed = True
            ser.dtr = False
            ser.rts = True
            time.sleep(0.10)
            ser.rts = False
            next_ping = time.monotonic() + 0.40
        if now >= next_ping:
            try:
                ser.write(b"USB_STOP\nUSB_PING\n")
                ser.flush()
            except Exception:  # noqa: BLE001
                return None
            next_ping = now + 0.55

        chunk = ser.read(512)
        if not chunk:
            continue
        saw_any = True
        buf.extend(chunk)
        if len(buf) > 8192:
            del buf[:-4096]
        text = buf.decode("utf-8", errors="ignore")
        if "USB_PONG:" in text:
            tail = text.split("USB_PONG:", 1)[1]
            line = tail.splitlines()[0].strip()
            parts = line.split("\t")
            res_key = parts[0].strip() if len(parts) > 0 else "vga"
            dims = parts[1].strip() if len(parts) > 1 else "640x480"
            fps_s = parts[2].strip() if len(parts) > 2 else "20"
            pid = parts[3].strip() if len(parts) > 3 else "0x5640"
            ip = parts[4].strip() if len(parts) > 4 else ""
            w, h = 640, 480
            if "x" in dims.lower():
                try:
                    ws, hs = dims.lower().split("x", 1)
                    w, h = int(ws), int(hs)
                except ValueError:
                    pass
            try:
                fps_i = int(fps_s)
            except ValueError:
                fps_i = 20
            return {
                "res": res_key,
                "width": w,
                "height": h,
                "fps": fps_i,
                "pid": pid,
                "ip": ip,
            }
    return None


def _extract_framed_jpeg(buf: bytearray) -> bytes | None:
    """Tampondaki EN TAZE geçerli binary-çerçeveli JPEG karesini ayıklar."""
    latest: bytes | None = None
    while True:
        idx = buf.find(FRAME_MAGIC)
        if idx < 0:
            if len(buf) > 3:
                del buf[:-3]
            break
        if idx > 0:
            del buf[:idx]
        if len(buf) < 8:
            break
        flen = struct.unpack("<I", buf[4:8])[0]
        if flen < 128 or flen > _MAX_FRAME_LEN:
            del buf[:4]
            continue
        total = 8 + flen
        if len(buf) < total:
            break
        payload = bytes(buf[8:total])
        del buf[:total]
        if payload.startswith(_JPEG_SOI):
            latest = payload
    if len(buf) > _MAX_RX_BUF:
        last_m = buf.rfind(FRAME_MAGIC)
        if last_m > 0:
            del buf[:last_m]
        else:
            buf.clear()
    return latest


def iter_usb_mjpeg_frames(
    port_spec: str,
    stop_ev: threading.Event,
    fps: int | None = None,
    resolution: str | None = None,
) -> Iterator[bytes]:
    """ESP32-CAM'den 921600 baud USB Seri Port üzerinden sıfır gecikmeli JPEG kareleri üretir."""
    global _active_serial, _active_port, _pending_cfg

    port = resolve_usb_port(port_spec)
    if not port:
        raise RuntimeError("USB'ye takılı ESP32-CAM portu bulunamadı.")

    ser = _open_esp_serial(port, USB_BAUD, timeout=0.15)
    try:
        meta = _handshake_usb(ser, timeout_s=4.5)
        if meta is None:
            raise RuntimeError(f"{port} üzerinde ESP32-CAM USB kamera yanıt vermedi.")

        with _active_stream_lock:
            _active_serial = ser
            _active_port = port
            _active_live_meta.clear()
            _active_live_meta.update(meta)
            _active_live_meta["port"] = port

        res_req = str(resolution or cfg("camera", "esp_resolution", default="") or "").strip().lower()
        fps_req = fps if fps is not None else cfg("camera", "esp_fps", default=None)
        if res_req or fps_req:
            ser.write(f"USB_CFG:{res_req}\t{fps_req or ''}\n".encode("utf-8"))
            ser.flush()
            time.sleep(0.08)

        ser.reset_input_buffer()
        ser.write(b"USB_START\n")
        ser.flush()

        buf = bytearray()
        while not stop_ev.is_set():
            with _active_stream_lock:
                pend = _pending_cfg
                _pending_cfg = None
            if pend is not None:
                p_res, p_fps = pend
                try:
                    ser.write(f"USB_CFG:{p_res}\t{p_fps}\n".encode("utf-8"))
                    ser.flush()
                except Exception:  # noqa: BLE001
                    pass

            n_wait = getattr(ser, "in_waiting", 0)
            chunk = ser.read(max(4096, min(32768, n_wait or 4096)))
            if not chunk:
                continue
            buf.extend(chunk)
            jpg = _extract_framed_jpeg(buf)
            if jpg is not None:
                yield jpg
    finally:
        with _active_stream_lock:
            if _active_serial is ser:
                _active_serial = None
                _active_port = ""
                _active_live_meta.clear()
        try:
            ser.write(b"USB_STOP\n")
            ser.flush()
            time.sleep(0.05)
        except Exception:  # noqa: BLE001
            pass
        try:
            ser.dtr = False
            ser.rts = False
            ser.close()
        except Exception:  # noqa: BLE001
            pass


def configure_usb_camera(port_spec: str, fps: int, resolution: str) -> dict[str, Any]:
    """USB kamera FPS ve çözünürlüğünü (akış açıkken bile canlı olarak) değiştirir."""
    global _pending_cfg

    res_key = str(resolution or "vga").strip().lower()
    fps_val = max(1, min(30, int(fps)))

    with _active_stream_lock:
        if _active_serial is not None:
            _pending_cfg = (res_key, fps_val)
            _active_live_meta["res"] = res_key
            _active_live_meta["fps"] = fps_val
            return {"ok": True, "applied_live": True, "port": _active_port, "res": res_key, "fps": fps_val}

    port = resolve_usb_port(port_spec)
    if not port:
        return {"ok": False, "applied_live": False, "error": "USB kamera portu bulunamadı."}

    ser = _open_esp_serial(port, USB_BAUD, timeout=0.2)
    try:
        meta = _handshake_usb(ser, timeout_s=4.0)
        if meta is None:
            return {"ok": False, "applied_live": False, "error": f"{port} yanıt vermedi."}
        ser.write(f"USB_CFG:{res_key}\t{fps_val}\n".encode("utf-8"))
        ser.flush()
        time.sleep(0.2)
        return {"ok": True, "applied_live": True, "port": port, "res": res_key, "fps": fps_val}
    finally:
        try:
            ser.dtr = False
            ser.rts = False
            ser.close()
        except Exception:  # noqa: BLE001
            pass


def capture_usb_jpeg(port_spec: str, resolution: str = "") -> bytes:
    """USB üzerinden tek bir net JPEG karesi çeker (akış varsa en son kareyi kullanır)."""
    if usb_preview_controller.is_running:
        frame = usb_preview_controller.latest_jpeg()
        if frame:
            return frame

    port = resolve_usb_port(port_spec)
    if not port:
        raise RuntimeError("USB kamera portu bulunamadı.")

    ser = _open_esp_serial(port, USB_BAUD, timeout=0.2)
    try:
        meta = _handshake_usb(ser, timeout_s=4.5)
        if meta is None:
            raise RuntimeError(f"{port} üzerinde ESP32-CAM yanıt vermedi.")
        ser.reset_input_buffer()
        res_clean = str(resolution or "").strip().lower()
        cmd = f"USB_SNAP:{res_clean}\n" if res_clean else "USB_SNAP\n"
        ser.write(cmd.encode("utf-8"))
        ser.flush()

        buf = bytearray()
        deadline = time.monotonic() + 6.0
        while time.monotonic() < deadline:
            chunk = ser.read(4096)
            if not chunk:
                continue
            buf.extend(chunk)
            jpg = _extract_framed_jpeg(buf)
            if jpg is not None:
                return jpg
        raise RuntimeError("USB kameradan fotoğraf karesi zaman aşımına uğradı.")
    finally:
        try:
            ser.dtr = False
            ser.rts = False
            ser.close()
        except Exception:  # noqa: BLE001
            pass


def get_usb_cam_status(port_spec: str = "usb://auto") -> dict[str, Any]:
    with _active_stream_lock:
        if _active_serial is not None and _active_live_meta:
            m = dict(_active_live_meta)
            pid = str(m.get("pid") or "").upper()
            sensor = "OV5640" if "5640" in pid else ("OV2640" if "2640" in pid else "ESP32-CAM")
            summary = f"{sensor} · USB ({m.get('port', '')}) · {m.get('width', 640)}×{m.get('height', 480)} · {m.get('fps', 20)} FPS · CANLI"
            return {
                "ok": True,
                "online": True,
                "awake": True,
                "fps": m.get("fps"),
                "resolution": m.get("res"),
                "stream_url": f"usb://{m.get('port', 'auto')}",
                "capture_url": f"usb://{m.get('port', 'auto')}",
                "summary": summary,
            }

    port = resolve_usb_port(port_spec)
    if not port:
        return {
            "ok": False,
            "online": False,
            "awake": False,
            "stream_url": "usb://auto",
            "capture_url": "usb://auto",
            "summary": "USB kablosuyla takılı ESP32-CAM portu bulunamadı.",
        }

    try:
        ser = _open_esp_serial(port, USB_BAUD, timeout=0.2)
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "online": False,
            "awake": False,
            "stream_url": f"usb://{port}",
            "capture_url": f"usb://{port}",
            "summary": f"USB port ({port}) açılamadı: {e}",
        }

    try:
        meta = _handshake_usb(ser, timeout_s=4.0)
        if meta is None:
            return {
                "ok": False,
                "online": False,
                "awake": False,
                "stream_url": f"usb://{port}",
                "capture_url": f"usb://{port}",
                "summary": f"USB ({port}) yanıt vermedi — ESP32-CAM kablosunu kontrol et.",
            }
        pid = str(meta.get("pid") or "").upper()
        sensor = "OV5640" if "5640" in pid else ("OV2640" if "2640" in pid else "ESP32-CAM")
        summary = f"{sensor} · USB ({port}) · {meta['width']}×{meta['height']} · {meta['fps']} FPS · HAZIR"
        return {
            "ok": True,
            "online": True,
            "awake": False,
            "fps": meta["fps"],
            "resolution": meta["res"],
            "stream_url": f"usb://{port}",
            "capture_url": f"usb://{port}",
            "summary": summary,
        }
    finally:
        try:
            ser.dtr = False
            ser.rts = False
            ser.close()
        except Exception:  # noqa: BLE001
            pass


class UsbPreviewController:
    """KAMERA çekmecesindeki '▶ CANLI' modu için ham USB JPEG önizleme kontrolcüsü."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._running = False
        self._connected = False
        self._url = ""
        self._fps = 0.0
        self._status = "USB önizleme kapalı."
        self._last_jpg: bytes = b""

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running

    def latest_jpeg(self) -> bytes:
        with self._lock:
            return self._last_jpg

    def start(self, url: str = "usb://auto") -> dict[str, Any]:
        target = str(url or "usb://auto").strip() or "usb://auto"
        with self._lock:
            self._stop_locked()
            self._url = target
            self._stop_ev.clear()
            self._running = True
            self._connected = False
            self._fps = 0.0
            self._last_jpg = b""
            self._status = "USB kameraya bağlanılıyor…"
            self._thread = threading.Thread(target=self._worker, name="vince-usb-preview", daemon=True)
            self._thread.start()
        return {"ok": True, "running": True, "url": target}

    def _stop_locked(self) -> None:
        self._stop_ev.set()
        th = self._thread
        self._running = False
        self._connected = False
        self._thread = None
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=2.0)
        self._status = "USB önizleme durduruldu."

    def stop(self) -> dict[str, Any]:
        with self._lock:
            self._stop_locked()
        return {"ok": True, "running": False}

    def _worker(self) -> None:
        frames = 0
        t0 = time.monotonic()
        while not self._stop_ev.is_set():
            try:
                for jpg in iter_usb_mjpeg_frames(self._url, self._stop_ev):
                    if self._stop_ev.is_set():
                        break
                    frames += 1
                    now = time.monotonic()
                    dt = now - t0
                    cur_fps = self._fps
                    if dt >= 0.5:
                        cur_fps = frames / dt
                        frames = 0
                        t0 = now
                    with self._lock:
                        self._connected = True
                        self._last_jpg = jpg
                        self._fps = round(cur_fps, 1)
                        self._status = f"USB CANLI · {self._fps} FPS ({len(jpg) / 1024:.1f} KB)"
            except Exception as e:  # noqa: BLE001
                with self._lock:
                    self._connected = False
                    self._status = f"USB bağlantısı bekleniyor: {e}"
                if self._stop_ev.wait(1.0):
                    break

    def snapshot(self, include_frame: bool = True) -> dict[str, Any]:
        with self._lock:
            out: dict[str, Any] = {
                "ok": True,
                "running": self._running,
                "connected": self._connected,
                "fps": self._fps,
                "status_text": self._status,
            }
            if include_frame and self._last_jpg:
                out["frame_b64"] = base64.b64encode(self._last_jpg).decode("ascii")
            return out


usb_preview_controller = UsbPreviewController()
