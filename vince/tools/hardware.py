"""Robot donanım köprüsü (Arduino/ESP32 seri port + güvenlik filtresi + MockRobot)."""
from __future__ import annotations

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
        self, mode: str | None = None, port: str | None = None, baud: int | None = None
    ) -> dict[str, Any]:
        target_mode = (mode if mode is not None else str(cfg("robot", "mode", default="mock"))).strip().lower()
        with self._lock:
            self._backend.close()
            if target_mode == "serial":
                self._backend = SerialRobot(port=port, baud=baud)
            else:
                self._backend = MockRobot()
            return self._backend.status()

    def reconnect(self) -> dict[str, Any]:
        with self._lock:
            if isinstance(self._backend, SerialRobot):
                self._backend.reconnect()
                return self._backend.status()
        return self.reconfigure()


def create_robot() -> BaseRobot:
    return SerialRobot() if str(cfg("robot", "mode", default="mock")).lower() == "serial" else MockRobot()


robot = RobotController(create_robot())
