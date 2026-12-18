"""ESP32-CAM & USB kamera için optimize ArUco hedef hizalama, masa kenarı koruma ve HUD modülü."""
from __future__ import annotations

import base64
from dataclasses import dataclass
import threading
import time
from typing import Any

import numpy as np

from vince.config import cfg, get_logger
from vince.tools import hardware, usb_cam

log = get_logger("tools.vision")

_JPEG_SOI = b"\xff\xd8"
_JPEG_EOI = b"\xff\xd9"
_MAX_STREAM_BUF = 512 * 1024


@dataclass
class VisionConfig:
    frame_width: int = 640
    frame_height: int = 480
    target_id: int = 1
    border_ids: tuple[int, ...] = (2, 3, 4, 5)
    tolerance_px: int = 35
    target_stop_px: float = 145.0
    target_slow_px: float = 95.0
    border_warn_px: float = 65.0
    border_crit_px: float = 95.0
    ema_alpha: float = 0.45
    loss_grace_s: float = 0.45
    search_pwm: int = 95
    max_pwm: int = 210
    min_turn_pwm: int = 105
    step_duration_ms: int = 260
    cmd_interval_s: float = 0.14


@dataclass
class NavigationDecision:
    state: str
    left_pwm: int
    right_pwm: int
    duration_ms: int
    deviation_pct: int
    status_text: str
    color_bgr: tuple[int, int, int]
    marker_size_px: float = 0.0
    active_id: int | None = None
    target_center: tuple[int, int] | None = None

    def to_vince_command(self) -> str:
        if self.left_pwm == 0 and self.right_pwm == 0:
            return "S"
        return f"M,{self.left_pwm},{self.right_pwm},{self.duration_ms}"

    def to_legacy_packet(self) -> str:
        mag = max(abs(self.left_pwm), abs(self.right_pwm))
        pct = int(round((mag / 255.0) * 100))
        return f"<{self.state},{pct},{self.deviation_pct}>"


def marker_mean_edge_px(pts: np.ndarray) -> float:
    """4 köşenin 4 kenar ortalaması (çapraz yaklaşımlarda kararlı mesafe kestirimi)."""
    arr = np.asarray(pts, dtype=np.float32).reshape(4, 2)
    return 0.25 * (
        float(np.linalg.norm(arr[0] - arr[1]))
        + float(np.linalg.norm(arr[1] - arr[2]))
        + float(np.linalg.norm(arr[2] - arr[3]))
        + float(np.linalg.norm(arr[3] - arr[0]))
    )


class ArucoNavigator:
    """2 katmanlı (1: Masa kenarı güvenliği, 2: Oransal hedef hizalama) karar motoru."""

    def __init__(self, config: VisionConfig | None = None) -> None:
        self.cfg = config or VisionConfig()
        self._smooth_x: float | None = None
        self._smooth_size: float | None = None
        self._last_target_seen: float = 0.0
        self._last_border_seen: float = 0.0
        self._last_border_decision: NavigationDecision | None = None
        self._last_target_decision: NavigationDecision | None = None
        self._last_turn_dir: int = 1

    def reset(self) -> None:
        self._smooth_x = None
        self._smooth_size = None
        self._last_target_seen = 0.0
        self._last_border_seen = 0.0
        self._last_border_decision = None
        self._last_target_decision = None

    def _ema(self, prev: float | None, val: float) -> float:
        if prev is None:
            return val
        a = self.cfg.ema_alpha
        return prev * (1.0 - a) + val * a

    def decide(
        self,
        detections: dict[int, np.ndarray],
        frame_width: int | None = None,
        now: float | None = None,
    ) -> NavigationDecision:
        t_now = time.monotonic() if now is None else float(now)
        w = int(frame_width or self.cfg.frame_width)
        center_x = w // 2
        dur = self.cfg.step_duration_ms

        # 1. KATMAN: DÜŞME KORUMASI — EN YAKIN (EN BÜYÜK) SINIRI SEÇ
        border_hits: list[tuple[float, int]] = []
        for bid in self.cfg.border_ids:
            if bid in detections:
                border_hits.append((marker_mean_edge_px(detections[bid]), bid))

        if border_hits:
            border_hits.sort(key=lambda item: item[0], reverse=True)
            size_px, active_bid = border_hits[0]
            if size_px >= self.cfg.border_crit_px:
                rev = -min(self.cfg.max_pwm, 175)
                dec = NavigationDecision(
                    state="GERI_CEKIL",
                    left_pwm=rev,
                    right_pwm=rev,
                    duration_ms=dur,
                    deviation_pct=0,
                    status_text=f"TEHLIKE! MASA KENARI (ID:{active_bid}) - GERI CEKIL",
                    color_bgr=(61, 77, 255),  # #FF4D3D (BGR)
                    marker_size_px=size_px,
                    active_id=active_bid,
                )
            else:
                dec = NavigationDecision(
                    state="ACIL_DUR",
                    left_pwm=0,
                    right_pwm=0,
                    duration_ms=0,
                    deviation_pct=0,
                    status_text=f"SINIR ALGILANDI (ID:{active_bid}) - DURDURULDU",
                    color_bgr=(61, 77, 255),
                    marker_size_px=size_px,
                    active_id=active_bid,
                )
            self._last_border_seen = t_now
            self._last_border_decision = dec
            return dec

        if self._last_border_decision is not None and (t_now - self._last_border_seen) < self.cfg.loss_grace_s:
            return NavigationDecision(
                state="ACIL_DUR",
                left_pwm=0,
                right_pwm=0,
                duration_ms=0,
                deviation_pct=0,
                status_text="SINIR KONTROL BEKLEMESI - DURDURULDU",
                color_bgr=(61, 77, 255),
            )

        # 2. KATMAN: HEDEF HİZALAMA VE YUMUŞAK YANAŞMA
        if self.cfg.target_id in detections:
            pts = np.asarray(detections[self.cfg.target_id], dtype=np.float32).reshape(4, 2)
            raw_x = float(np.mean(pts[:, 0]))
            raw_y = float(np.mean(pts[:, 1]))
            raw_size = marker_mean_edge_px(pts)

            sx = self._ema(self._smooth_x, raw_x)
            ssize = self._ema(self._smooth_size, raw_size)
            self._smooth_x = sx
            self._smooth_size = ssize

            err_x = sx - center_x
            dev_pct = int(np.clip((err_x / max(1.0, w * 0.5)) * 100.0, -100.0, 100.0))

            if ssize >= self.cfg.target_stop_px:
                dec = NavigationDecision(
                    state="HEDEF_TAMAM",
                    left_pwm=0,
                    right_pwm=0,
                    duration_ms=0,
                    deviation_pct=dev_pct,
                    status_text="HEDEFE HIZALANDI VE ULASILDI",
                    color_bgr=(255, 255, 255),
                    marker_size_px=ssize,
                    active_id=self.cfg.target_id,
                    target_center=(int(sx), int(raw_y)),
                )
            elif abs(err_x) > self.cfg.tolerance_px:
                turn_pwm = int(
                    np.clip(
                        self.cfg.min_turn_pwm
                        + (abs(dev_pct) / 100.0) * (self.cfg.max_pwm - self.cfg.min_turn_pwm),
                        self.cfg.min_turn_pwm,
                        self.cfg.max_pwm,
                    )
                )
                if err_x < 0:
                    self._last_turn_dir = -1
                    dec = NavigationDecision(
                        state="SOLA_HIZALA",
                        left_pwm=-turn_pwm,
                        right_pwm=turn_pwm,
                        duration_ms=dur,
                        deviation_pct=dev_pct,
                        status_text=f"SOLA HIZALA | HATA {int(err_x)}px | PWM {turn_pwm}",
                        color_bgr=(235, 235, 235),
                        marker_size_px=ssize,
                        active_id=self.cfg.target_id,
                        target_center=(int(sx), int(raw_y)),
                    )
                else:
                    self._last_turn_dir = 1
                    dec = NavigationDecision(
                        state="SAGA_HIZALA",
                        left_pwm=turn_pwm,
                        right_pwm=-turn_pwm,
                        duration_ms=dur,
                        deviation_pct=dev_pct,
                        status_text=f"SAGA HIZALA | HATA +{int(err_x)}px | PWM {turn_pwm}",
                        color_bgr=(235, 235, 235),
                        marker_size_px=ssize,
                        active_id=self.cfg.target_id,
                        target_center=(int(sx), int(raw_y)),
                    )
            else:
                fwd = min(self.cfg.max_pwm, 190 if ssize < self.cfg.target_slow_px else 130)
                trim = int(np.clip(err_x * 0.45, -20, 20))
                l_pwm = int(np.clip(fwd + trim, 90, self.cfg.max_pwm))
                r_pwm = int(np.clip(fwd - trim, 90, self.cfg.max_pwm))
                dec = NavigationDecision(
                    state="ILERI",
                    left_pwm=l_pwm,
                    right_pwm=r_pwm,
                    duration_ms=dur,
                    deviation_pct=dev_pct,
                    status_text=f"ILERI | BOYUT {int(ssize)}px | PWM {l_pwm}/{r_pwm}",
                    color_bgr=(255, 255, 255),
                    marker_size_px=ssize,
                    active_id=self.cfg.target_id,
                    target_center=(int(sx), int(raw_y)),
                )

            self._last_target_seen = t_now
            self._last_target_decision = dec
            return dec

        # 3. KATMAN: KISA KAYIP TOLERANSI -> ARAMA
        if self._last_target_decision is not None and (t_now - self._last_target_seen) < self.cfg.loss_grace_s:
            return NavigationDecision(
                state="BEKLE",
                left_pwm=0,
                right_pwm=0,
                duration_ms=0,
                deviation_pct=self._last_target_decision.deviation_pct,
                status_text="HEDEF DOGRULANIYOR...",
                color_bgr=(180, 180, 180),
            )

        self._smooth_x = None
        self._smooth_size = None
        sp = self.cfg.search_pwm
        l_s, r_s = (sp, -sp) if self._last_turn_dir >= 0 else (-sp, sp)
        return NavigationDecision(
            state="ARAMA",
            left_pwm=l_s,
            right_pwm=r_s,
            duration_ms=dur,
            deviation_pct=0,
            status_text="HEDEF ARANIYOR",
            color_bgr=(185, 185, 185),
        )


def _create_aruco_detector():
    import cv2

    aruco_dict = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    params = cv2.aruco.DetectorParameters()
    return cv2.aruco.ArucoDetector(aruco_dict, params)


def process_bgr_frame(
    frame_bgr: np.ndarray,
    navigator: ArucoNavigator,
    detector: Any | None = None,
    draw: bool = True,
    fps: float = 0.0,
    now: float | None = None,
) -> tuple[NavigationDecision, np.ndarray, list[int]]:
    """Tek BGR karesinde ArUco tespit + karar + monokrom HUD çizimi yapar."""
    import cv2

    cfg_v = navigator.cfg
    frame = frame_bgr
    if frame.shape[1] != cfg_v.frame_width or frame.shape[0] != cfg_v.frame_height:
        frame = cv2.resize(frame, (cfg_v.frame_width, cfg_v.frame_height))
    elif draw:
        frame = frame.copy()

    det = detector if detector is not None else _create_aruco_detector()
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    corners, ids, _ = det.detectMarkers(gray)

    detections: dict[int, np.ndarray] = {}
    found_ids: list[int] = []
    if ids is not None:
        for i, mid in enumerate(ids.flatten()):
            imid = int(mid)
            detections[imid] = corners[i][0]
            found_ids.append(imid)

    decision = navigator.decide(detections, frame_width=cfg_v.frame_width, now=now)

    if draw:
        w, h = cfg_v.frame_width, cfg_v.frame_height
        cx = w // 2
        # İnce hizalama koridoru (monokrom HUD)
        cv2.line(frame, (cx, 32), (cx, h - 32), (210, 210, 210), 1)
        cv2.line(frame, (cx - cfg_v.tolerance_px, 32), (cx - cfg_v.tolerance_px, h - 32), (110, 110, 110), 1)
        cv2.line(frame, (cx + cfg_v.tolerance_px, 32), (cx + cfg_v.tolerance_px, h - 32), (110, 110, 110), 1)

        # Tespit edilen ArUco çerçeveleri (sınır tehlikesi = mercan #FF4D3D, hedef = beyaz)
        for mid, pts in detections.items():
            poly = np.asarray(pts, dtype=np.int32).reshape((-1, 1, 2))
            is_border = mid in cfg_v.border_ids
            col = (61, 77, 255) if is_border else (255, 255, 255)
            cv2.polylines(frame, [poly], True, col, 2)
            p0 = tuple(int(v) for v in pts[0])
            lbl = f"SINIR {mid}" if is_border else (f"HEDEF {mid}" if mid == cfg_v.target_id else f"ID {mid}")
            cv2.putText(frame, lbl, (p0[0], max(44, p0[1] - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.48, col, 1, cv2.LINE_AA)

        if decision.target_center is not None:
            tx, ty = decision.target_center
            cv2.circle(frame, (tx, ty), 5, (61, 77, 255), -1)
            cv2.line(frame, (cx, ty), (tx, ty), (240, 240, 240), 1)

        # Üst ve alt telemetri şeritleri
        cv2.rectangle(frame, (0, 0), (w, 30), (10, 10, 10), -1)
        top_txt = f"ARUCO | {decision.state} | {decision.to_vince_command()} | {fps:.1f} FPS"
        cv2.putText(frame, top_txt, (10, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (245, 245, 245), 1, cv2.LINE_AA)

        cv2.rectangle(frame, (0, h - 30), (w, h), (10, 10, 10), -1)
        cv2.putText(frame, decision.status_text, (10, h - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.48, decision.color_bgr, 1, cv2.LINE_AA)

    return decision, frame, sorted(found_ids)


class VisionController:
    """Arka planda sıfır gecikmeli ArUco görüntü işleme + Vince donanım köprüsü."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._active_http: Any = None
        self._running: bool = False
        self._connected: bool = False
        self._drive_motors: bool = False
        self._source: str = ""
        self._navigator = ArucoNavigator()
        self._last_decision: NavigationDecision | None = None
        self._last_ids: list[int] = []
        self._last_jpeg_b64: str = ""
        self._last_frame_ts: float = 0.0
        self._last_error: str = ""
        self._fps: float = 0.0
        self._last_cmd_str: str = ""
        self._last_cmd_ts: float = 0.0

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running

    @staticmethod
    def _default_url() -> str:
        raw = str(cfg("camera", "stream_url", default="http://vince-cam.local:81/stream") or "").strip()
        if not raw:
            return "http://vince-cam.local:81/stream"
        if raw.isdigit():
            return raw
        if usb_cam.is_usb_source(raw):
            low = raw.lower()
            if low == "usb" or low == "usb://":
                return "usb://auto"
            return raw if low.startswith("usb://") else ("usb://" + raw.upper())
        return raw if raw.startswith(("http://", "https://")) else ("http://" + raw)

    def start(self, url: str = "", drive_motors: bool = False) -> dict[str, Any]:
        try:
            import cv2  # noqa: F401
        except ImportError:
            return {
                "ok": False,
                "message": "OpenCV (opencv-python-headless) kurulu değil.",
            }

        self.stop()
        try:
            usb_cam.usb_preview_controller.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            from vince.tools import face_vision as _fv
            _fv.face_controller.stop()
        except Exception:  # noqa: BLE001
            pass
        src = str(url or "").strip() or self._default_url()
        if usb_cam.is_usb_source(src):
            low = src.lower()
            if low in ("usb", "usb://"):
                src = "usb://auto"
            elif not low.startswith("usb://"):
                src = "usb://" + src.upper()
        elif not src.isdigit() and not src.startswith(("http://", "https://")):
            src = "http://" + src

        with self._lock:
            self._stop_ev.clear()
            self._running = True
            self._connected = False
            self._drive_motors = bool(drive_motors)
            self._source = src
            self._navigator.reset()
            self._last_decision = None
            self._last_ids = []
            self._last_jpeg_b64 = ""
            self._last_error = ""
            self._fps = 0.0
            self._last_cmd_str = ""
            self._last_cmd_ts = 0.0
            self._thread = threading.Thread(target=self._worker, args=(src,), daemon=True, name="vince-vision")
            self._thread.start()

        log.info("👁️ ArUco görüntü işleme başlatıldı: %s (motor=%s)", src, drive_motors)
        return {"ok": True, "source": src, "drive_motors": bool(drive_motors)}

    def stop(self) -> dict[str, Any]:
        with self._lock:
            was_running = self._running
            was_driving = self._drive_motors
            self._stop_ev.set()
            self._running = False
            self._connected = False
            http_obj = self._active_http
            self._active_http = None
            thr = self._thread
            self._thread = None

        # Aktif HTTP akış soketini anında kes -> ESP32-CAM hemen boşa düşüp 5 sn'de soğur
        if http_obj is not None:
            try:
                http_obj.close()
            except Exception:  # noqa: BLE001
                pass

        if thr is not None and thr.is_alive() and thr is not threading.current_thread():
            thr.join(timeout=2.0)

        if was_running or was_driving:
            try:
                hardware.robot.stop()
            except Exception:  # noqa: BLE001
                pass
            log.info("⏹️ ArUco görüntü işleme durduruldu ve acil dur (S) gönderildi.")

        return {"ok": True, "stopped": was_running}

    def set_drive_motors(self, enabled: bool) -> dict[str, Any]:
        val = bool(enabled)
        with self._lock:
            prev = self._drive_motors
            self._drive_motors = val
            self._last_cmd_str = ""
        if prev and not val:
            try:
                hardware.robot.stop()
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True, "drive_motors": val}

    def _dispatch_motor(self, decision: NavigationDecision) -> None:
        with self._lock:
            if not self._drive_motors:
                return
            last_cmd = self._last_cmd_str
            last_ts = self._last_cmd_ts

        cmd_str = decision.to_vince_command()
        now = time.monotonic()
        is_stop = cmd_str == "S"
        changed = cmd_str != last_cmd
        due_keepalive = (not is_stop) and ((now - last_ts) >= 0.20)

        if not changed and not due_keepalive:
            return
        if changed and not is_stop and (now - last_ts) < self._navigator.cfg.cmd_interval_s:
            return

        try:
            if is_stop:
                hardware.robot.stop()
            else:
                hardware.robot.send_motor(decision.left_pwm, decision.right_pwm, decision.duration_ms)
        except Exception as e:  # noqa: BLE001
            log.debug("Robot motor gönderim hatası: %s", e)

        with self._lock:
            self._last_cmd_str = cmd_str
            self._last_cmd_ts = now

    def _handle_frame(self, frame_bgr: np.ndarray, detector: Any, frame_times: list[float]) -> None:
        import cv2

        now = time.monotonic()
        frame_times.append(now)
        while len(frame_times) > 12:
            frame_times.pop(0)
        fps = (len(frame_times) - 1) / max(0.05, frame_times[-1] - frame_times[0]) if len(frame_times) >= 2 else 0.0

        decision, annotated, found_ids = process_bgr_frame(
            frame_bgr, self._navigator, detector=detector, draw=True, fps=fps, now=now
        )
        self._dispatch_motor(decision)

        ok, jpg = cv2.imencode(".jpg", annotated, [int(cv2.IMWRITE_JPEG_QUALITY), 72])
        b64 = base64.b64encode(jpg.tobytes()).decode("ascii") if ok else ""

        with self._lock:
            self._connected = True
            self._last_decision = decision
            self._last_ids = found_ids
            self._last_jpeg_b64 = b64
            self._last_frame_ts = now
            self._fps = fps
            self._last_error = ""

    def _iter_mjpeg_frames(self, url: str):
        import cv2
        import httpx

        client = httpx.Client(timeout=httpx.Timeout(connect=3.5, read=5.0, write=3.0, pool=3.0))
        with self._lock:
            self._active_http = client
        try:
            with client.stream("GET", url) as resp:
                resp.raise_for_status()
                buf = bytearray()
                for chunk in resp.iter_bytes(chunk_size=4096):
                    if self._stop_ev.is_set():
                        return
                    if not chunk:
                        continue
                    buf.extend(chunk)
                    if len(buf) > _MAX_STREAM_BUF:
                        # Yalnızca en son SOI başlangıcını tut (gecikme birikmesin)
                        last_soi = buf.rfind(_JPEG_SOI)
                        buf = bytearray(buf[last_soi:]) if last_soi >= 0 else bytearray()
                        continue

                    # Tamponda birden fazla JPEG varsa yalnızca EN TAZE kareyi çöz
                    latest_jpg: bytes | None = None
                    while True:
                        soi = buf.find(_JPEG_SOI)
                        if soi < 0:
                            buf.clear()
                            break
                        if soi > 0:
                            del buf[:soi]
                        eoi = buf.find(_JPEG_EOI, 2)
                        if eoi < 0:
                            break
                        latest_jpg = bytes(buf[: eoi + 2])
                        del buf[: eoi + 2]

                    if latest_jpg is not None:
                        arr = np.frombuffer(latest_jpg, dtype=np.uint8)
                        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                        if frame is not None:
                            yield frame
        finally:
            with self._lock:
                if self._active_http is client:
                    self._active_http = None
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass

    def _run_local_webcam(self, cam_index: int, detector: Any, frame_times: list[float]) -> None:
        import cv2

        cap = cv2.VideoCapture(cam_index)
        if not cap.isOpened():
            with self._lock:
                self._connected = False
                self._last_error = f"Yerel kamera ({cam_index}) açılamadı."
            cap.release()
            self._stop_ev.wait(1.5)
            return
        try:
            while not self._stop_ev.is_set():
                ok, frame = cap.read()
                if not ok or frame is None:
                    break
                self._handle_frame(frame, detector, frame_times)
                self._stop_ev.wait(0.06)
        finally:
            cap.release()

    def _worker(self, source: str) -> None:
        detector = _create_aruco_detector()
        frame_times: list[float] = []

        while not self._stop_ev.is_set():
            try:
                if source.isdigit():
                    self._run_local_webcam(int(source), detector, frame_times)
                elif usb_cam.is_usb_source(source):
                    import cv2
                    import numpy as np

                    for jpg in usb_cam.iter_usb_mjpeg_frames(source, self._stop_ev):
                        if self._stop_ev.is_set():
                            break
                        arr = np.frombuffer(jpg, dtype=np.uint8)
                        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                        if frame is None:
                            continue
                        self._handle_frame(frame, detector, frame_times)
                else:
                    resolved = hardware.resolve_esp_cam_stream_url(source)
                    if resolved != source:
                        source = resolved
                        with self._lock:
                            self._source = source
                    for frame in self._iter_mjpeg_frames(source):
                        if self._stop_ev.is_set():
                            break
                        self._handle_frame(frame, detector, frame_times)
            except Exception as exc:  # noqa: BLE001
                if not self._stop_ev.is_set():
                    if not source.isdigit() and not usb_cam.is_usb_source(source):
                        hardware.invalidate_esp_cam_cache()
                        found_ip = hardware.discover_esp_cam_ip(timeout_s=0.6)
                        if found_ip:
                            source = f"http://{found_ip}:81/stream"
                            with self._lock:
                                self._source = source
                    with self._lock:
                        self._connected = False
                        self._last_error = f"Kamera akışı kesildi: {exc}"
                    # Akış koptuysa güvenlik gereği motorları durdur
                    if self._drive_motors:
                        try:
                            hardware.robot.stop()
                        except Exception:  # noqa: BLE001
                            pass
                    self._stop_ev.wait(1.5)
            finally:
                with self._lock:
                    self._connected = False

    def snapshot(self, include_frame: bool = True) -> dict[str, Any]:
        with self._lock:
            dec = self._last_decision
            return {
                "running": self._running,
                "connected": self._connected,
                "drive_motors": self._drive_motors,
                "source": self._source,
                "state": dec.state if dec else ("BAGLANIYOR" if self._running else "KAPALI"),
                "status_text": dec.status_text if dec else (self._last_error or ("Kamera bekleniyor..." if self._running else "ArUco takip kapalı.")),
                "vince_cmd": dec.to_vince_command() if dec else "S",
                "legacy_packet": dec.to_legacy_packet() if dec else "<DUR,0,0>",
                "active_id": dec.active_id if dec else None,
                "detected_ids": list(self._last_ids),
                "marker_size_px": round(dec.marker_size_px, 1) if dec else 0.0,
                "deviation_pct": dec.deviation_pct if dec else 0,
                "fps": round(self._fps, 1),
                "error": self._last_error,
                "frame_b64": self._last_jpeg_b64 if (include_frame and self._running) else "",
            }


vision_controller = VisionController()


def robot_vision(action: str = "status", drive_motors: bool = False, url: str = "") -> str:
    """Sesli komutlar için ArUco otonom hedef hizalama ve masa kenarı koruma aracı."""
    act = str(action or "status").strip().lower()
    if act == "start":
        res = vision_controller.start(url=url, drive_motors=bool(drive_motors))
        if not res.get("ok"):
            return str(res.get("message") or "ArUco görüntü işleme başlatılamadı.")
        mode_lbl = "motor sürüşü açık" if drive_motors else "yalnızca izleme modunda"
        return f"ArUco görüntü işleme başlatıldı ({mode_lbl}, kaynak: {res['source']})."
    if act == "stop":
        vision_controller.stop()
        return "ArUco görüntü işleme durduruldu, motorlara acil dur gönderildi ve kamera 5 saniye içinde uykuya geçecek."
    if act == "status":
        snap = vision_controller.snapshot(include_frame=False)
        if not snap["running"]:
            return "ArUco görüntü işleme şu an kapalı."
        if not snap["connected"]:
            return f"ArUco görüntü işleme açık ama kameraya bağlanılıyor ({snap['error'] or snap['source']})."
        ids_str = ", ".join(str(i) for i in snap["detected_ids"]) if snap["detected_ids"] else "yok"
        motor_lbl = "motorlar aktif" if snap["drive_motors"] else "simülasyon"
        return (
            f"ArUco aktif ({motor_lbl}, {snap['fps']} FPS): durum {snap['state']}, "
            f"komut {snap['vince_cmd']}, görünen etiketler: {ids_str}."
        )
    return f"Bilinmeyen robot_vision işlemi: {act}. Desteklenenler: start, stop, status."
