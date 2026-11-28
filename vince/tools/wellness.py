"""Proaktif odak ve sağlık monitörü (sıfır API maliyetli Win32 telemetrisi)."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import os
from pathlib import Path
import threading
import time

import yaml

from vince.config import ROOT_DIR, cfg, get_logger, load_config

log = get_logger("tools.wellness")
_IS_WINDOWS = os.name == "nt"


@dataclass(frozen=True)
class WellnessAlert:
    kind: str  # "break" | "battery" | "ram"
    title: str
    message: str
    spoken_hint: str


if _IS_WINDOWS:
    class _LASTINPUTINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("dwTime", wintypes.DWORD),
        ]

    class _MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", wintypes.DWORD),
            ("dwMemoryLoad", wintypes.DWORD),
            ("ullTotalPhys", ctypes.c_uint64),
            ("ullAvailPhys", ctypes.c_uint64),
            ("ullTotalPageFile", ctypes.c_uint64),
            ("ullAvailPageFile", ctypes.c_uint64),
            ("ullTotalVirtual", ctypes.c_uint64),
            ("ullAvailVirtual", ctypes.c_uint64),
            ("sullAvailExtendedVirtual", ctypes.c_uint64),
        ]

    class _SYSTEM_POWER_STATUS(ctypes.Structure):
        _fields_ = [
            ("ACLineStatus", wintypes.BYTE),
            ("BatteryFlag", wintypes.BYTE),
            ("BatteryLifePercent", wintypes.BYTE),
            ("SystemStatusFlag", wintypes.BYTE),
            ("BatteryLifeTime", wintypes.DWORD),
            ("BatteryFullLifeTime", wintypes.DWORD),
        ]


def _get_idle_seconds() -> float:
    if not _IS_WINDOWS:
        return 0.0
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        lii = _LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if not user32.GetLastInputInfo(ctypes.byref(lii)):
            return 0.0
        tick_now = kernel32.GetTickCount()
        elapsed_ms = (tick_now - lii.dwTime) & 0xFFFFFFFF
        return elapsed_ms / 1000.0
    except Exception:
        return 0.0


def _get_foreground_process() -> tuple[str, str]:
    if not _IS_WINDOWS:
        return ("", "")
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ("", "")

        title_buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, title_buf, 256)
        title = title_buf.value.strip()

        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = ""
        if pid.value:
            handle = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
            if handle:
                try:
                    exe_buf = ctypes.create_unicode_buffer(512)
                    size = wintypes.DWORD(512)
                    if kernel32.QueryFullProcessImageNameW(handle, 0, exe_buf, ctypes.byref(size)):
                        proc_name = Path(exe_buf.value).name
                finally:
                    kernel32.CloseHandle(handle)
        return (proc_name, title)
    except Exception:
        return ("", "")


def _get_memory_and_battery() -> tuple[int | None, int | None, bool | None]:
    if not _IS_WINDOWS:
        return (None, None, None)
    ram_pct: int | None = None
    battery_pct: int | None = None
    on_ac: bool | None = None
    try:
        kernel32 = ctypes.windll.kernel32
        mem = _MEMORYSTATUSEX()
        mem.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
            ram_pct = int(mem.dwMemoryLoad)

        pwr = _SYSTEM_POWER_STATUS()
        if kernel32.GetSystemPowerStatus(ctypes.byref(pwr)):
            has_battery = (pwr.BatteryFlag & 128) == 0 and pwr.BatteryFlag != 255
            if has_battery and pwr.BatteryLifePercent <= 100:
                battery_pct = int(pwr.BatteryLifePercent)
            if pwr.ACLineStatus in (0, 1):
                on_ac = pwr.ACLineStatus == 1
    except Exception:
        pass
    return (ram_pct, battery_pct, on_ac)


def _format_duration(seconds: float) -> str:
    mins = max(0, int(seconds // 60))
    hours, rem = divmod(mins, 60)
    if hours:
        return f"{hours} sa {rem} dk"
    return f"{rem} dk"


class FocusHealthMonitor:
    """Kesintisiz odak süresini, boşta kalmayı ve temel sistem sağlığını izler."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.enabled: bool = True
        self.paused: bool = False
        self.break_interval_sec: float = 50 * 60.0
        self.idle_reset_sec: float = 3 * 60.0
        self.battery_warn_pct: int = 20
        self.ram_warn_pct: int = 88
        self.cooldown_sec: float = 25 * 60.0

        self.active_streak_sec: float = 0.0
        self.total_active_sec: float = 0.0
        self.last_step_at: float | None = None
        self.last_idle_sec: float = 0.0
        self.current_app: str = ""
        self.current_title: str = ""
        self.last_ram_pct: int | None = None
        self.last_battery_pct: int | None = None
        self.last_on_ac: bool | None = None
        self._high_ram_ticks: int = 0
        self._last_alert_at: dict[str, float] = {}
        self.reload_config()

    def reload_config(
        self,
        *,
        enabled: bool | None = None,
        break_interval_min: int | float | None = None,
    ) -> None:
        with self._lock:
            self.enabled = bool(cfg("wellness", "enabled", default=True) if enabled is None else enabled)
            b_min = cfg("wellness", "break_interval_min", default=50) if break_interval_min is None else break_interval_min
            self.break_interval_sec = max(5, int(b_min)) * 60.0
            self.idle_reset_sec = max(1, int(cfg("wellness", "idle_reset_min", default=3))) * 60.0
            self.battery_warn_pct = max(5, min(50, int(cfg("wellness", "battery_warn_pct", default=20))))
            self.ram_warn_pct = max(60, min(98, int(cfg("wellness", "ram_warn_pct", default=88))))
            self.cooldown_sec = max(5, int(cfg("wellness", "cooldown_min", default=25))) * 60.0

    def reset_break(self) -> None:
        with self._lock:
            self.active_streak_sec = 0.0
            self._last_alert_at.pop("break", None)

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            self.paused = bool(paused)
            if not self.paused:
                self.last_step_at = time.monotonic()

    def set_enabled(self, enabled: bool, persist: bool = False) -> None:
        val = bool(enabled)
        with self._lock:
            self.enabled = val
            self.paused = False
            if not val:
                self.active_streak_sec = 0.0
                self._last_alert_at.pop("break", None)
            else:
                self.last_step_at = time.monotonic()
        if persist:
            try:
                cfg_path = ROOT_DIR / "config.yaml"
                conf = load_config(reload=True)
                conf.setdefault("wellness", {})["enabled"] = val
                cfg_path.write_text(yaml.safe_dump(conf, allow_unicode=True, sort_keys=False), encoding="utf-8")
                load_config(reload=True)
            except Exception as e:  # noqa: BLE001
                log.debug("Odak durumu config.yaml'a yazılamadı: %s", e)

    def _can_alert(self, kind: str, now: float) -> bool:
        prev = self._last_alert_at.get(kind)
        return prev is None or (now - prev) >= self.cooldown_sec

    def step(
        self,
        *,
        now: float | None = None,
        idle_sec: float | None = None,
        app_name: str | None = None,
        window_title: str | None = None,
        ram_pct: int | None = None,
        battery_pct: int | None = None,
        on_ac: bool | None = None,
    ) -> list[WellnessAlert]:
        """Tek bir telemetri örneği alır ve gerekiyorsa proaktif uyarı listesi döndürür."""
        ts = time.monotonic() if now is None else float(now)
        idle = _get_idle_seconds() if idle_sec is None else max(0.0, float(idle_sec))
        if app_name is None and window_title is None:
            app, title = _get_foreground_process()
        else:
            app, title = (app_name or ""), (window_title or "")

        if ram_pct is None and battery_pct is None and on_ac is None:
            mem_pct, bat_pct, ac = _get_memory_and_battery()
        else:
            mem_pct, bat_pct, ac = ram_pct, battery_pct, on_ac

        alerts: list[WellnessAlert] = []
        with self._lock:
            dt = 0.0 if self.last_step_at is None else max(0.0, min(ts - self.last_step_at, 120.0))
            self.last_step_at = ts
            self.last_idle_sec = idle
            self.current_app = app
            self.current_title = title
            self.last_ram_pct = mem_pct
            self.last_battery_pct = bat_pct
            self.last_on_ac = ac

            if not self.enabled or self.paused:
                return []

            if idle >= self.idle_reset_sec:
                if self.active_streak_sec > 0:
                    log.debug("Odak sayacı boşta kalma (%.0fs) ile sıfırlandı.", idle)
                self.active_streak_sec = 0.0
                self._last_alert_at.pop("break", None)
            else:
                self.active_streak_sec += dt
                self.total_active_sec += dt

            if self.active_streak_sec >= self.break_interval_sec and self._can_alert("break", ts):
                self._last_alert_at["break"] = ts
                mins = int(round(self.active_streak_sec / 60.0))
                alerts.append(
                    WellnessAlert(
                        kind="break",
                        title="Vince — Mola Zamanı",
                        message=f"{mins} dakikadır aralıksız ekrandasın. 3-5 dakika kalkıp su içip gözlerini dinlendir.",
                        spoken_hint=(
                            f"Kullanıcı {mins} dakikadır aralıksız bilgisayar başında. "
                            f"Kısa, doğal ve tek cümlelik bir mola ve su içme önerisi yap."
                        ),
                    )
                )

            if bat_pct is not None and ac is False and bat_pct <= self.battery_warn_pct:
                if self._can_alert("battery", ts):
                    self._last_alert_at["battery"] = ts
                    alerts.append(
                        WellnessAlert(
                            kind="battery",
                            title="Vince — Düşük Pil",
                            message=f"Pil seviyesi %{bat_pct} ve cihaz prizde değil. Şarjı bağlaman iyi olur.",
                            spoken_hint=f"Pil seviyesi yüzde {bat_pct} seviyesine düştü, şarja takmayı kısaca hatırlat.",
                        )
                    )
            elif ac is True or (bat_pct is not None and bat_pct > self.battery_warn_pct + 5):
                self._last_alert_at.pop("battery", None)

            if mem_pct is not None and mem_pct >= self.ram_warn_pct:
                self._high_ram_ticks += 1
                if self._high_ram_ticks >= 2 and self._can_alert("ram", ts):
                    self._last_alert_at["ram"] = ts
                    alerts.append(
                        WellnessAlert(
                            kind="ram",
                            title="Vince — Yüksek RAM",
                            message=f"Bellek kullanımı sürekli %{mem_pct} üzerinde. Ağır sekmeleri kapatabilirsin.",
                            spoken_hint=f"RAM kullanımı yüzde {mem_pct} düzeyinde seyrediyor, kullanılmayan sekmeleri kapatmayı kısaca öner.",
                        )
                    )
            else:
                self._high_ram_ticks = 0

        return alerts

    def status_dict(self) -> dict:
        with self._lock:
            streak_min = int(round(self.active_streak_sec / 60.0))
            break_min = int(round(self.break_interval_sec / 60.0))
            return {
                "enabled": self.enabled,
                "paused": self.paused,
                "streak_min": streak_min,
                "total_min": int(round(self.total_active_sec / 60.0)),
                "break_interval_min": break_min,
                "idle_sec": int(round(self.last_idle_sec)),
                "current_app": self.current_app,
                "ram_pct": self.last_ram_pct,
                "battery_pct": self.last_battery_pct,
                "on_ac": self.last_on_ac,
                "label": (
                    f"ODAK {streak_min}/{break_min} DK"
                    if self.enabled and not self.paused
                    else "ODAK KAPALI"
                ),
            }

    def status_text(self) -> str:
        s = self.status_dict()
        parts = [
            f"Odak Durumu: {'Aktif' if s['enabled'] and not s['paused'] else 'Duraklatılmış/Kapalı'}",
            f"Kesintisiz Çalışma: {_format_duration(s['streak_min'] * 60)} (mola eşiği: {s['break_interval_min']} dk)",
            f"Toplam Aktif Süre: {_format_duration(s['total_min'] * 60)}",
        ]
        if s["current_app"]:
            parts.append(f"Ön Plan Uygulaması: {s['current_app']}")
        if s["ram_pct"] is not None:
            parts.append(f"RAM Kullanımı: %{s['ram_pct']}")
        if s["battery_pct"] is not None:
            plug = "Prizde" if s["on_ac"] else "Pilde"
            parts.append(f"Pil: %{s['battery_pct']} ({plug})")
        return " | ".join(parts)


monitor = FocusHealthMonitor()


def focus_status(action: str = "status", reset: bool = False, persist: bool = True) -> str:
    """Ekrandaki ODAK sayacını yönetir: status, disable (kapat), enable (aç), pause (duraklat), reset (sıfırla)."""
    act = str(action or "status").strip().lower()
    if reset and act in ("status", ""):
        act = "reset"
    if act in ("disable", "off", "stop", "kapat"):
        monitor.set_enabled(False, persist=persist)
        return "Odak modu ve mola sayacı kapatıldı."
    if act in ("enable", "on", "start", "ac", "aç", "resume"):
        monitor.set_enabled(True, persist=persist)
        return f"Odak modu ve mola sayacı açıldı. {monitor.status_text()}"
    if act in ("pause", "duraklat"):
        monitor.set_paused(True)
        return f"Odak sayacı duraklatıldı. {monitor.status_text()}"
    if act in ("reset", "sifirla", "sıfırla"):
        monitor.reset_break()
        return f"Mola sayacı sıfırlandı. {monitor.status_text()}"
    monitor.step()
    return monitor.status_text()
