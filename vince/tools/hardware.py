"""Robot donanım köprüsü (Arduino/ESP32 seri port + kablosuz Wi-Fi UDP + güvenlik filtresi + MockRobot)."""
from __future__ import annotations

import socket
import threading
from typing import Any

from vince.config import cfg, get_logger

logger = get_logger(__name__)


def list_serial_ports() -> list[dict[str, str]]:
    """Mevcut COM/seri portları listeler."""
    try:
        from serial.tools import list_ports

        ports = sorted(list_ports.comports(), key=lambda p: str(p.device))
        return [
            {
                "device": str(p.device),
                "description": str(getattr(p, "description", "") or p.device),
            }
            for p in ports
        ]
    except Exception:  # noqa: BLE001
        return []


class SafetyFilter:
    def __init__(self) -> None:
        self.max_speed = int(cfg("safety", "max_speed", default=255))
        self.max_duration_ms = int(cfg("safety", "max_duration_ms", default=5000))
        self.angle_min = int(cfg("safety", "servo_angle_min", default=0))
        self.angle_max = int(cfg("safety", "servo_angle_max", default=180))

    def validate_motor(self, left: int, right: int, duration_ms: int) -> tuple[bool, str]:
        if not (-self.max_speed <= left <= self.max_speed):
            return False, f"Sol motor hızı ({left}) sınır dışında [-{self.max_speed}, {self.max_speed}]."
        if not (-self.max_speed <= right <= self.max_speed):
            return False, f"Sağ motor hızı ({right}) sınır dışında [-{self.max_speed}, {self.max_speed}]."
        if not (0 < duration_ms <= self.max_duration_ms):
            return False, f"Hareket süresi ({duration_ms} ms) maksimum {self.max_duration_ms} ms sınırını aştı."
        return True, ""

    def validate_head(self, angle: int) -> tuple[bool, str]:
        if not (self.angle_min <= angle <= self.angle_max):
            return False, f"Servo açısı ({angle}°) [{self.angle_min}, {self.angle_max}] aralığı dışında."
        return True, ""


class BaseRobot:
    def __init__(self) -> None:
        self.safety = SafetyFilter()

    def send_motor(self, left: int, right: int, duration_ms: int) -> str:
        ok, reason = self.safety.validate_motor(left, right, duration_ms)
        if not ok:
            logger.warning("🛑 Güvenlik filtresi reddetti: %s", reason)
            return f"ERR,{reason}"
        return self._send_raw(f"M,{left},{right},{duration_ms}\n")

    def send_head(self, angle: int) -> str:
        ok, reason = self.safety.validate_head(angle)
        if not ok:
            logger.warning("🛑 Güvenlik filtresi reddetti: %s", reason)
            return f"ERR,{reason}"
        return self._send_raw(f"H,{angle}\n")

    def stop(self) -> str:
        return self._send_raw("S\n")

    def close(self) -> None:
        pass

    def status(self) -> dict[str, Any]:
        return {"mode": "base", "connected": False, "port": None, "baud": None, "error": ""}

    def _send_raw(self, cmd: str) -> str:
        raise NotImplementedError


class MockRobot(BaseRobot):
    def status(self) -> dict[str, Any]:
        return {"mode": "mock", "connected": True, "port": None, "baud": None, "error": ""}

    def _send_raw(self, cmd: str) -> str:
        logger.info("🔌 [MockRobot]: %s -> OK", cmd.strip())
        return "OK"


class SerialRobot(BaseRobot):
    def __init__(self, port: str | None = None, baud: int | None = None) -> None:
        super().__init__()
        raw_port = port if port is not None else cfg("robot", "port", default="COM3")
        raw_baud = baud if baud is not None else cfg("robot", "baud", default=115200)
        self.port: str = str(raw_port or "COM3").strip() or "COM3"
        try:
            self.baud: int = int(raw_baud)
        except (TypeError, ValueError):
            self.baud = 115200
        self.ser: Any = None
        self.last_error: str = ""
        self._lock = threading.Lock()
        self.connect()

    @property
    def is_connected(self) -> bool:
        return bool(self.ser and getattr(self.ser, "is_open", False))

    def connect(self) -> bool:
        with self._lock:
            self._close_unlocked()
            try:
                import serial

                self.ser = serial.Serial(self.port, self.baud, timeout=1.0)
                self.last_error = ""
                logger.info("🔌 Seri port bağlı: %s (%d baud)", self.port, self.baud)
            except Exception as e:  # noqa: BLE001
                logger.error("Seri port açılamadı (%s): %s", self.port, e)
                self.ser = None
                self.last_error = str(e)
            return self.is_connected

    def reconnect(self) -> bool:
        return self.connect()

    def _close_unlocked(self) -> None:
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:  # noqa: BLE001
                pass
            self.ser = None

    def close(self) -> None:
        with self._lock:
            self._close_unlocked()

    def status(self) -> dict[str, Any]:
        conn = self.is_connected
        return {
            "mode": "serial",
            "connected": conn,
            "port": self.port,
            "baud": self.baud,
            "error": "" if conn else self.last_error,
        }

    def _send_raw(self, cmd: str) -> str:
        with self._lock:
            if not self.is_connected:
                return "ERR,PORT_NOT_OPEN"
            try:
                self.ser.write(cmd.encode("ascii"))
                return self.ser.readline().decode("ascii", errors="ignore").strip() or "OK"
            except Exception as e:  # noqa: BLE001
                self.last_error = str(e)
                self._close_unlocked()
                return f"ERR,{e}"


def _local_ipv4_subnets() -> list[tuple[str, str]]:
    """Yerel özel IPv4 arayüzleri için (prefix 'a.b.c', own_ip) çiftlerini döndürür."""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = str(info[4][0])
            if ip.startswith(("127.", "169.254.")):
                continue
            parts = ip.split(".")
            if len(parts) == 4:
                pref = f"{parts[0]}.{parts[1]}.{parts[2]}"
                if pref not in seen:
                    seen.add(pref)
                    out.append((pref, ip))
    except OSError:
        pass
    return out


def _local_broadcast_targets() -> list[str]:
    """Windows çoklu ağ bağdaştırıcılarında broadcast'in doğru arayüzden çıkması için yerel alt ağları listeler."""
    targets: list[str] = ["255.255.255.255"]
    for pref, _ip in _local_ipv4_subnets():
        bcast = f"{pref}.255"
        if bcast not in targets:
            targets.append(bcast)
    return targets


def _arp_table_ips(prefixes: list[str]) -> list[str]:
    """Windows/Linux ARP tablosundaki mevcut yerel IP'leri hızlıca okur (sıfır ağ yükü)."""
    import re
    import subprocess

    if not prefixes:
        return []
    out: list[str] = []
    seen: set[str] = set()
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            ["arp", "-a"],
            capture_output=True,
            text=True,
            timeout=1.0,
            creationflags=flags,
        )
        for m in re.findall(r"\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\b", res.stdout or ""):
            if m.endswith((".0", ".255")) or m in seen:
                continue
            if any(m.startswith(p + ".") for p in prefixes):
                seen.add(m)
                out.append(m)
    except Exception:  # noqa: BLE001
        pass
    return out


def _device_cache_path():
    from vince.config import DATA_DIR

    return DATA_DIR / "device_ips.json"


def _load_cached_device_ip(key: str) -> str:
    import json

    try:
        p = _device_cache_path()
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            val = str(data.get(key) or "").strip()
            if val:
                return val
    except Exception:  # noqa: BLE001
        pass
    return ""


def _save_cached_device_ip(key: str, ip: str) -> None:
    import json

    ip_s = str(ip or "").strip()
    if not ip_s:
        return
    try:
        p = _device_cache_path()
        data: dict[str, Any] = {}
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                data = {}
        if data.get(key) == ip_s:
            return
        data[key] = ip_s
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def discover_udp_device(
    port: int,
    probe: bytes = b"PING\n",
    expected_tag: str = "PONG",
    timeout_s: float = 0.85,
) -> tuple[str, str] | None:
    """Yerel Wi-Fi ağında Windows ARP kuyruğunu taşırmadan hızlı (broadcast + ARP + 24'lü blok) ESP32 keşfi yapar."""
    import time as _t

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)

        def _drain_for(wait_s: float) -> tuple[str, str] | None:
            end_ts = _t.monotonic() + max(0.015, wait_s)
            while _t.monotonic() < end_ts:
                rem = max(0.01, end_ts - _t.monotonic())
                sock.settimeout(rem)
                try:
                    data, addr = sock.recvfrom(256)
                except OSError:
                    return None
                txt = data.decode("ascii", errors="ignore").strip()
                if expected_tag in txt or txt == "OK":
                    return str(addr[0]), txt
            return None

        subnets = _local_ipv4_subnets()
        prefixes = [pref for pref, _own in subnets]
        own_ips = {own for _pref, own in subnets}

        # 1) Hızlı katman: Broadcast + mevcut ARP tablosundaki IP'ler (~10–90 ms)
        for target in _local_broadcast_targets():
            try:
                sock.sendto(probe, (target, int(port)))
            except OSError:
                pass
        for arp_ip in _arp_table_ips(prefixes):
            if arp_ip not in own_ips:
                try:
                    sock.sendto(probe, (arp_ip, int(port)))
                except OSError:
                    pass
        found = _drain_for(min(0.14, timeout_s))
        if found is not None:
            return found

        if not subnets:
            return None

        # 2) Windows ARP kuyruğu taşmasın diye 24'lü bloklar halinde /24 unicast tarama
        # (Windows aynı anda ~24-32 yarım ARP girişi tutar; 24'lü bloklarda hiçbir paket kaybolmaz!)
        all_targets: list[str] = []
        for pref, own_ip in subnets:
            for host_id in range(1, 255):
                ip = f"{pref}.{host_id}"
                if ip != own_ip:
                    all_targets.append(ip)

        chunk_size = 24
        for idx in range(0, len(all_targets), chunk_size):
            batch = all_targets[idx : idx + chunk_size]
            for ip in batch:
                try:
                    sock.sendto(probe, (ip, int(port)))
                except OSError:
                    pass
            # Her blok için 38 ms bekle; yanıt gelirse anında çık
            found = _drain_for(0.038)
            if found is not None:
                return found

        # Kuyrukta kalan son geç yanıtlar için kısa bekleme
        found = _drain_for(max(0.18, min(0.45, float(timeout_s) * 0.4)))
        if found is not None:
            return found
    finally:
        try:
            sock.close()
        except OSError:
            pass
    return None


_CAM_CACHE_LOCK = threading.Lock()
_CACHED_CAM_IP: str = ""
_CACHED_CAM_TS: float = 0.0


def invalidate_esp_cam_cache() -> None:
    global _CACHED_CAM_IP, _CACHED_CAM_TS
    with _CAM_CACHE_LOCK:
        _CACHED_CAM_IP = ""
        _CACHED_CAM_TS = 0.0


def _probe_udp_ip(ip: str, port: int, probe: bytes, expected_tag: str, timeout_s: float = 0.18) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(timeout_s)
        sock.sendto(probe, (ip, int(port)))
        data, _addr = sock.recvfrom(256)
        txt = data.decode("ascii", errors="ignore").strip()
        return bool(expected_tag in txt or txt == "OK")
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass


def discover_esp_cam_ip(port: int = 4211, timeout_s: float = 0.85, use_cache: bool = False) -> str | None:
    """Aynı Wi-Fi'daki ESP32-CAM'in değişen IP adresini UDP 4211 üzerinden otomatik bulur."""
    global _CACHED_CAM_IP, _CACHED_CAM_TS
    import time as _t

    if use_cache:
        with _CAM_CACHE_LOCK:
            cached = _CACHED_CAM_IP or _load_cached_device_ip("cam_ip")
            age = (_t.monotonic() - _CACHED_CAM_TS) if _CACHED_CAM_IP else 0.0
        if cached and age < 45.0:
            if _probe_udp_ip(cached, port, b"VINCE_CAM_DISCOVER\n", "VINCE_CAM", timeout_s=0.16):
                with _CAM_CACHE_LOCK:
                    _CACHED_CAM_IP = cached
                    _CACHED_CAM_TS = _t.monotonic()
                return cached

    found = discover_udp_device(port=port, probe=b"VINCE_CAM_DISCOVER\n", expected_tag="VINCE_CAM", timeout_s=timeout_s)
    if found:
        with _CAM_CACHE_LOCK:
            _CACHED_CAM_IP = found[0]
            _CACHED_CAM_TS = _t.monotonic()
        _save_cached_device_ip("cam_ip", found[0])
        return found[0]
    return None


def resolve_esp_cam_stream_url(url: str = "", force_discover: bool = False) -> str:
    """mDNS (.local) 3.5 sn DNS takılmasını atlayarak ESP32-CAM akış adresini ~25 ms'de çözümler."""
    from urllib.parse import urlparse

    raw = str(url or "").strip() or "http://vince-cam.local:81/stream"
    low = raw.lower()
    if low.isdigit() or low.startswith("usb://") or low == "usb" or low.startswith("com"):
        return raw
    if not low.startswith(("http://", "https://")):
        raw = "http://" + raw

    p = urlparse(raw)
    host = (p.hostname or "").strip()
    is_ip = bool(host and all(part.isdigit() and 0 <= int(part) <= 255 for part in host.split(".")) and len(host.split(".")) == 4)

    # 1) Doğrudan IPv4 verilmişse ve zorla keşif istenmiyorsa hızlı UDP doğrulama yap (~10 ms)
    if is_ip and not force_discover:
        if _probe_udp_ip(host, 4211, b"VINCE_CAM_DISCOVER\n", "VINCE_CAM", timeout_s=0.16):
            global _CACHED_CAM_IP, _CACHED_CAM_TS
            import time as _t

            with _CAM_CACHE_LOCK:
                _CACHED_CAM_IP = host
                _CACHED_CAM_TS = _t.monotonic()
            return raw

    # 2) .local veya eski IP ise önce önbellek/UDP 4211 ile 25 ms'de gerçek IP'yi bul
    found_ip = discover_esp_cam_ip(timeout_s=0.65, use_cache=not force_discover)
    if found_ip:
        return f"http://{found_ip}:81/stream"
    return raw


class WifiRobot(BaseRobot):
    """ESP32-U robota kablosuz Wi-Fi UDP (varsayılan port 4210) üzerinden düşük gecikmeli komut yollar."""

    def __init__(self, host: str | None = None, port: int | None = None) -> None:
        super().__init__()
        raw_host = host if host is not None else cfg("robot", "wifi_host", default="vince-robot.local")
        raw_port = port if port is not None else cfg("robot", "wifi_port", default=4210)
        self.host: str = str(raw_host or "vince-robot.local").strip() or "vince-robot.local"
        try:
            self.port: int = max(1, min(65535, int(raw_port)))
        except (TypeError, ValueError):
            self.port = 4210
        self.resolved_ip: str = ""
        self.last_error: str = ""
        self._connected: bool = False
        self._sock: socket.socket | None = None
        self._lock = threading.Lock()
        self._last_discover_ts: float = 0.0
        self._mdns_failed: bool = False
        self._consecutive_misses: int = 0
        self.connect()

    @property
    def is_connected(self) -> bool:
        return bool(self._connected and self.resolved_ip)

    def _ensure_socket(self) -> socket.socket:
        if self._sock is None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.settimeout(0.6)
            self._sock = sock
        return self._sock

    def _probe_addr(self, sock: socket.socket, ip: str, timeout_s: float = 0.7) -> tuple[bool, str, str]:
        sock.settimeout(timeout_s)
        try:
            sock.sendto(b"PING\n", (ip, self.port))
            data, addr = sock.recvfrom(256)
            txt = data.decode("ascii", errors="ignore").strip()
            if "PONG" in txt or txt == "OK":
                return True, str(addr[0]), txt
        except OSError:
            pass
        return False, "", ""

    def connect(self, force_discover: bool = False) -> bool:
        import time as _t

        with self._lock:
            sock = self._ensure_socket()
            self._connected = False
            self.last_error = ""

            # 0) Önce son bilinen (bellek veya disk önbelleği) IP'yi dene (~6 ms anlık bağlanma!)
            cand_ip = self.resolved_ip or _load_cached_device_ip("robot_ip")
            if cand_ip:
                ok, rip, _txt = self._probe_addr(sock, cand_ip, timeout_s=0.20)
                if ok:
                    self.resolved_ip = rip
                    self._connected = True
                    self._consecutive_misses = 0
                    _save_cached_device_ip("robot_ip", rip)
                    logger.info("📡 Wi-Fi robot hızlı bağlandı: %s:%d", self.resolved_ip, self.port)
                    return True

            host_low = self.host.lower()
            is_local_mdns = host_low.endswith(".local")

            # 1) Sabit IP / normal hostname ise doğrudan dene (.local Windows hotspot'ta 3.5 sn donduğu için önce UDP tara!)
            if host_low != "auto" and not is_local_mdns:
                try:
                    ip = socket.gethostbyname(self.host)
                except OSError:
                    ip = ""
                if ip:
                    ok, rip, _txt = self._probe_addr(sock, ip, timeout_s=0.28)
                    if ok:
                        self.resolved_ip = rip
                        self._connected = True
                        self._consecutive_misses = 0
                        logger.info("📡 Wi-Fi robot bağlı: %s:%d", self.resolved_ip, self.port)
                        return True

            # 2) Hızlı 2 dalgalı UDP ağ keşfi (~20 ms! .local için Windows DNS donmasını tamamen atlar)
            now = _t.monotonic()
            if not force_discover and (now - self._last_discover_ts) < 2.0:
                self.last_error = f"{self.host}:{self.port} bekleniyor…"
                return False
            self._last_discover_ts = now

            found = discover_udp_device(port=self.port, probe=b"PING\n", expected_tag="PONG", timeout_s=0.55)
            if found is not None:
                self.resolved_ip = found[0]
                self._connected = True
                self._consecutive_misses = 0
                _save_cached_device_ip("robot_ip", self.resolved_ip)
                logger.info("📡 Wi-Fi robot keşfedildi ve bağlandı: %s:%d", self.resolved_ip, self.port)
                return True

            # 3) Son çare: .local mDNS yalnızca UDP keşfi bulamadıysa ve daha önce başarısız olmadıysa dene
            if is_local_mdns and not self._mdns_failed:
                try:
                    ip = socket.gethostbyname(self.host)
                except OSError:
                    ip = ""
                    self._mdns_failed = True
                if ip:
                    ok, rip, _txt = self._probe_addr(sock, ip, timeout_s=0.35)
                    if ok:
                        self.resolved_ip = rip
                        self._connected = True
                        self._consecutive_misses = 0
                        logger.info("📡 Wi-Fi robot (mDNS) bağlı: %s:%d", self.resolved_ip, self.port)
                        return True

            self.last_error = f"{self.host}:{self.port} yanıt vermedi (ESP32 aynı Wi-Fi'da açık mı?)"
            logger.warning("📡 Wi-Fi robot bulunamadı: %s", self.last_error)
            return False

    def reconnect(self) -> bool:
        self._mdns_failed = False
        return self.connect(force_discover=True)

    def close(self) -> None:
        with self._lock:
            self._connected = False
            if self._sock is not None:
                try:
                    self._sock.close()
                except OSError:
                    pass
                self._sock = None

    def status(self) -> dict[str, Any]:
        conn = self.is_connected
        label = self.resolved_ip or self.host
        return {
            "mode": "wifi",
            "connected": conn,
            "port": f"{label}:{self.port}",
            "host": self.host,
            "ip": self.resolved_ip,
            "wifi_port": self.port,
            "baud": None,
            "error": "" if conn else self.last_error,
        }

    def send_fast_udp(self, cmd: str) -> str:
        """Manuel WASD / canlı takip için beklemesiz (sıfır kuyruk) UDP komutu yollar."""
        if not self.is_connected:
            self.connect()
        payload = cmd if cmd.endswith("\n") else (cmd + "\n")
        with self._lock:
            if not self.is_connected:
                return "ERR,WIFI_NOT_CONNECTED"
            sock = self._ensure_socket()
            try:
                # Eski geç kalmış UDP yanıtlarını temizle
                sock.settimeout(0.0)
                try:
                    while True:
                        sock.recvfrom(256)
                except OSError:
                    pass
                sock.sendto(payload.encode("ascii"), (self.resolved_ip, self.port))
                sock.settimeout(0.06)
                try:
                    data, _addr = sock.recvfrom(256)
                    return data.decode("ascii", errors="ignore").strip() or "OK"
                except OSError:
                    # Tek UDP yanıtı gecikirse bağlantıyı düşürme; hızı koru
                    return "OK"
            except OSError as e:
                self.last_error = str(e)
                self._connected = False
                return f"ERR,{e}"

    def _send_raw(self, cmd: str) -> str:
        if not self.is_connected:
            self.connect()
        payload = cmd if cmd.endswith("\n") else (cmd + "\n")
        with self._lock:
            if not self.is_connected:
                return "ERR,WIFI_NOT_CONNECTED"
            sock = self._ensure_socket()
            # Eski yanıtları temizle + tek paket kaybında hemen bağlantıyı koparmadan 1 kez hızlı tekrar dene
            last_err: Exception | None = None
            for attempt in range(2):
                try:
                    sock.settimeout(0.0)
                    try:
                        while True:
                            sock.recvfrom(256)
                    except OSError:
                        pass
                    sock.sendto(payload.encode("ascii"), (self.resolved_ip, self.port))
                    sock.settimeout(0.14 if attempt == 0 else 0.22)
                    data, _addr = sock.recvfrom(256)
                    self._consecutive_misses = 0
                    return data.decode("ascii", errors="ignore").strip() or "OK"
                except OSError as e:
                    last_err = e
            self._consecutive_misses += 1
            self.last_error = str(last_err)
            if self._consecutive_misses >= 3:
                self._connected = False
            return f"ERR,{last_err}"


class RobotController:
    """Modül genelindeki robot referansını değiştirmeden canlı mod/port değişimi ve yeniden bağlanma sağlar."""

    def __init__(self, backend: BaseRobot | None = None) -> None:
        self._lock = threading.Lock()
        self._backend: BaseRobot = backend if backend is not None else create_robot()

    def send_motor(self, left: int, right: int, duration_ms: int) -> str:
        return self._backend.send_motor(left, right, duration_ms)

    def send_head(self, angle: int) -> str:
        return self._backend.send_head(angle)

    def stop(self) -> str:
        return self._backend.stop()

    def close(self) -> None:
        with self._lock:
            self._backend.close()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return self._backend.status()

    def reconfigure(
        self,
        mode: str | None = None,
        port: str | None = None,
        baud: int | None = None,
        wifi_host: str | None = None,
        wifi_port: int | None = None,
    ) -> dict[str, Any]:
        target_mode = (mode if mode is not None else str(cfg("robot", "mode", default="mock"))).strip().lower()
        with self._lock:
            self._backend.close()
            if target_mode == "serial":
                self._backend = SerialRobot(port=port, baud=baud)
            elif target_mode == "wifi":
                self._backend = WifiRobot(host=wifi_host, port=wifi_port)
            else:
                self._backend = MockRobot()
            return self._backend.status()

    def reconnect(self) -> dict[str, Any]:
        with self._lock:
            if isinstance(self._backend, (SerialRobot, WifiRobot)):
                self._backend.reconnect()
                return self._backend.status()
        return self.reconfigure()


def create_robot() -> BaseRobot:
    mode = str(cfg("robot", "mode", default="mock")).strip().lower()
    if mode == "serial":
        return SerialRobot()
    if mode == "wifi":
        return WifiRobot()
    return MockRobot()


robot = RobotController(create_robot())
