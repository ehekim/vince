"""Bilgisayar kontrol araçları (Spotify, YouTube, medya tuşları, uygulamalar, sistem, PowerShell)."""
from __future__ import annotations

import ctypes
from ctypes import POINTER, c_float, c_int, c_void_p, wintypes
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
import webbrowser

from vince.config import get_logger
from vince.tools import desktop_agent, internet
from vince.tools import spotify as spp

logger = get_logger(__name__)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

_VK_MAP = {
    "play_pause": 0xB3,
    "next": 0xB0,
    "prev": 0xB1,
    "stop": 0xB2,
    "volume_up": 0xAF,
    "volume_down": 0xAE,
    "mute": 0xAD,
}

_APP_SHORTCUTS: dict[str, str] = {
    "spotify": "spotify:",
    "antigravity": "antigravity",
    "anti gravity": "antigravity",
    "google antigravity": "antigravity",
    "agy": "antigravity",
    "chrome": "chrome",
    "firefox": "firefox",
    "edge": "msedge",
    "vscode": "code",
    "vs code": "code",
    "not defteri": "notepad",
    "notepad": "notepad",
    "hesap makinesi": "calc",
    "calc": "calc",
    "dosya gezgini": "explorer",
    "explorer": "explorer",
    "ayarlar": "ms-settings:",
    "settings": "ms-settings:",
    "görev yöneticisi": "taskmgr",
    "taskmgr": "taskmgr",
    "paint": "mspaint",
    "terminal": "wt",
    "powerpoint": "powerpnt",
    "sunum": "powerpnt",
    "word": "winword",
    "excel": "excel",
    "kamera": "microsoft.windows.camera:",
    "youtube": "https://www.youtube.com",
    "whatsapp": "https://web.whatsapp.com",
    "gmail": "https://mail.google.com",
    "e-posta": "https://mail.google.com",
    "google": "https://www.google.com",
    "takvim": "https://calendar.google.com",
}

_LOCAL_APP_DOTCOM_ALIASES: dict[str, str] = {
    "notepad.com": "notepad",
    "notdefteri.com": "not defteri",
    "calc.com": "calc",
    "hesapmakinesi.com": "hesap makinesi",
    "paint.com": "paint",
    "mspaint.com": "paint",
    "explorer.com": "explorer",
    "taskmgr.com": "taskmgr",
    "cmd.com": "cmd",
    "powershell.com": "powershell",
}


def _is_windows() -> bool:
    return os.name == "nt"


def _focus_browser() -> None:
    if not _is_windows():
        return

    def _do_focus() -> None:
        try:
            hwnd = desktop_agent.find_browser_hwnd()
            if hwnd:
                desktop_agent.focus_window_handle(hwnd)
        except Exception:  # noqa: BLE001
            pass

    t = threading.Timer(0.7, _do_focus)
    t.daemon = True
    t.start()


_KEYEVENTF_EXTENDEDKEY = 0x0001
_KEYEVENTF_KEYUP = 0x0002
_CLSCTX_ALL = 23
_COINIT_MULTITHREADED = 0x0
_RPC_E_CHANGED_MODE = -2147417850  # 0x80010106


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_parts(cls, d1: int, d2: int, d3: int, d4: tuple[int, ...]) -> "_GUID":
        return cls(d1, d2, d3, (ctypes.c_ubyte * 8)(*d4))


_CLSID_MMDeviceEnumerator = _GUID.from_parts(0xBCDE0395, 0xE52F, 0x467C, (0x8E, 0x3D, 0xC4, 0x57, 0x92, 0x91, 0x69, 0x2E))
_IID_IMMDeviceEnumerator = _GUID.from_parts(0xA95664D2, 0x9614, 0x4F35, (0xA7, 0x46, 0xDE, 0x8D, 0xB6, 0x36, 0x17, 0xE6))
_IID_IAudioEndpointVolume = _GUID.from_parts(0x5CDF2C82, 0x841E, 0x4546, (0x97, 0x22, 0x0C, 0xF7, 0x40, 0x78, 0x22, 0x9A))

_VT_RELEASE = ctypes.WINFUNCTYPE(ctypes.c_ulong, c_void_p)
_VT_GET_DEFAULT_ENDPOINT = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, c_int, c_int, POINTER(c_void_p))
_VT_ACTIVATE = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, POINTER(_GUID), wintypes.DWORD, c_void_p, POINTER(c_void_p))
_VT_SET_MASTER_SCALAR = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, c_float, c_void_p)
_VT_GET_MASTER_SCALAR = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, POINTER(c_float))
_VT_SET_MUTE = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, c_int, c_void_p)
_VT_GET_MUTE = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, POINTER(c_int))


def _com_method(ptr: c_void_p, slot: int, proto):
    vtbl = ctypes.cast(ctypes.cast(ptr, POINTER(c_void_p))[0], POINTER(c_void_p))
    return proto(vtbl[slot])


def _release_com(ptr: c_void_p | None) -> None:
    if ptr:
        try:
            _com_method(ptr, 2, _VT_RELEASE)(ptr)
        except Exception:  # noqa: BLE001
            pass


def _with_endpoint_volume(fn):
    ole32 = ctypes.windll.ole32
    ole32.CoInitializeEx.argtypes = [c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoUninitialize.argtypes = []
    ole32.CoUninitialize.restype = None
    ole32.CoCreateInstance.argtypes = [POINTER(_GUID), c_void_p, wintypes.DWORD, POINTER(_GUID), POINTER(c_void_p)]
    ole32.CoCreateInstance.restype = ctypes.c_long

    hr_init = int(ole32.CoInitializeEx(None, _COINIT_MULTITHREADED))
    need_uninit = hr_init in (0, 1)
    if hr_init < 0 and hr_init != _RPC_E_CHANGED_MODE:
        raise OSError(f"CoInitializeEx failed: {hr_init:#x}")

    enum_ptr = c_void_p()
    dev_ptr = c_void_p()
    vol_ptr = c_void_p()
    try:
        hr = int(
            ole32.CoCreateInstance(
                ctypes.byref(_CLSID_MMDeviceEnumerator),
                None,
                _CLSCTX_ALL,
                ctypes.byref(_IID_IMMDeviceEnumerator),
                ctypes.byref(enum_ptr),
            )
        )
        if hr < 0 or not enum_ptr.value:
            raise OSError(f"CoCreateInstance(MMDeviceEnumerator) failed: {hr:#x}")

        get_ep = _com_method(enum_ptr, 4, _VT_GET_DEFAULT_ENDPOINT)
        hr_ep = -1
        for role in (1, 0):  # eMultimedia, fallback eConsole
            hr_ep = int(get_ep(enum_ptr, 0, role, ctypes.byref(dev_ptr)))
            if hr_ep >= 0 and dev_ptr.value:
                break
        if hr_ep < 0 or not dev_ptr.value:
            raise OSError(f"GetDefaultAudioEndpoint failed: {hr_ep:#x}")

        activate = _com_method(dev_ptr, 3, _VT_ACTIVATE)
        hr_act = int(
            activate(
                dev_ptr,
                ctypes.byref(_IID_IAudioEndpointVolume),
                _CLSCTX_ALL,
                None,
                ctypes.byref(vol_ptr),
            )
        )
        if hr_act < 0 or not vol_ptr.value:
            raise OSError(f"IMMDevice.Activate(IAudioEndpointVolume) failed: {hr_act:#x}")

        return fn(vol_ptr)
    finally:
        _release_com(vol_ptr)
        _release_com(dev_ptr)
        _release_com(enum_ptr)
        if need_uninit:
            ole32.CoUninitialize()


def _read_endpoint_state(vol_ptr: c_void_p) -> tuple[int, bool]:
    lvl = c_float(0.0)
    muted = c_int(0)
    hr_v = int(_com_method(vol_ptr, 9, _VT_GET_MASTER_SCALAR)(vol_ptr, ctypes.byref(lvl)))
    if hr_v < 0:
        raise OSError(f"GetMasterVolumeLevelScalar failed: {hr_v:#x}")
    hr_m = int(_com_method(vol_ptr, 15, _VT_GET_MUTE)(vol_ptr, ctypes.byref(muted)))
    if hr_m < 0:
        raise OSError(f"GetMute failed: {hr_m:#x}")
    pct = max(0, min(100, int(round(float(lvl.value) * 100.0))))
    return pct, bool(muted.value)


def _get_system_volume_state() -> tuple[int, bool]:
    return _with_endpoint_volume(_read_endpoint_state)


def _set_system_volume(percent: int, unmute: bool = True) -> tuple[int, bool]:
    target = max(0, min(100, int(percent)))

    def _op(vol_ptr: c_void_p) -> tuple[int, bool]:
        if unmute and target > 0:
            hr_m = int(_com_method(vol_ptr, 14, _VT_SET_MUTE)(vol_ptr, 0, None))
            if hr_m < 0:
                raise OSError(f"SetMute(False) failed: {hr_m:#x}")
        hr_v = int(_com_method(vol_ptr, 7, _VT_SET_MASTER_SCALAR)(vol_ptr, c_float(target / 100.0), None))
        if hr_v < 0:
            raise OSError(f"SetMasterVolumeLevelScalar failed: {hr_v:#x}")
        return _read_endpoint_state(vol_ptr)

    return _with_endpoint_volume(_op)


def _set_system_mute(muted: bool) -> tuple[int, bool]:
    flag = 1 if muted else 0

    def _op(vol_ptr: c_void_p) -> tuple[int, bool]:
        hr_m = int(_com_method(vol_ptr, 14, _VT_SET_MUTE)(vol_ptr, flag, None))
        if hr_m < 0:
            raise OSError(f"SetMute failed: {hr_m:#x}")
        return _read_endpoint_state(vol_ptr)

    return _with_endpoint_volume(_op)


def _send_media_key(vk: int, repeat: int = 1) -> None:
    user32 = ctypes.windll.user32
    for i in range(max(1, repeat)):
        user32.keybd_event(vk, 0, _KEYEVENTF_EXTENDEDKEY, 0)
        user32.keybd_event(vk, 0, _KEYEVENTF_EXTENDEDKEY | _KEYEVENTF_KEYUP, 0)
        if i + 1 < repeat:
            time.sleep(0.015)


def media_control(action: str, steps: int = 5, level: int | None = None) -> str:
    if not _is_windows():
        return "Medya tuşları yalnızca Windows'ta desteklenir."
    act = action.strip().lower()

    if act in ("set_volume", "volume_up", "volume_down", "mute", "unmute", "get_volume"):
        try:
            if act == "get_volume":
                pct, is_muted = _get_system_volume_state()
                return f"Bilgisayar sesi %{pct} ({'sessizde' if is_muted else 'açık'})."
            if act == "set_volume":
                target = max(0, min(100, int(steps if level is None else level)))
                actual, is_muted = _set_system_volume(target, unmute=(target > 0))
                return f"Bilgisayar sesi %{actual} olarak ayarlandı." + (" (sessizden çıkarıldı)" if target > 0 and not is_muted else "")
            if act == "volume_up":
                old_pct, _ = _get_system_volume_state()
                delta = max(2, min(100, int(steps) * 2))
                target = min(100, old_pct + delta)
                actual, _ = _set_system_volume(target, unmute=True)
                return f"Bilgisayar sesi %{old_pct} -> %{actual} olarak artırıldı."
            if act == "volume_down":
                old_pct, _ = _get_system_volume_state()
                delta = max(2, min(100, int(steps) * 2))
                target = max(0, old_pct - delta)
                actual, _ = _set_system_volume(target, unmute=False)
                return f"Bilgisayar sesi %{old_pct} -> %{actual} olarak kısıldı."
            if act == "mute":
                _set_system_mute(True)
                return "Bilgisayar sesi kapatıldı (sessiz)."
            if act == "unmute":
                old_pct, _ = _get_system_volume_state()
                if old_pct <= 0:
                    actual, _ = _set_system_volume(25, unmute=True)
                else:
                    actual, _ = _set_system_mute(False)
                return f"Bilgisayar sesi açıldı (%{actual})."
        except Exception as e:  # noqa: BLE001
            logger.warning("Core Audio ses kontrolü başarısız (%s), tuş yedeğine geçiliyor: %s", act, e)
            if act in _VK_MAP:
                repeat = max(1, min(50, int(steps))) if act in ("volume_up", "volume_down") else 1
                _send_media_key(_VK_MAP[act], repeat=repeat)
                return f"Medya komutu uygulandı (yedek): {act}"
            return f"Sistem ses kontrolü başarısız: {e}"

    if act not in _VK_MAP:
        return f"Geçersiz medya komutu: {action}"
    _send_media_key(_VK_MAP[act], repeat=1)
    return f"Medya komutu uygulandı: {act}"


def spotify_control(action: str, query: str = "", volume: int | None = None) -> str:
    act = action.strip().lower()
    q = query.strip()

    try:
        if spp.is_configured():
            if act in ("play", "search"):
                return spp.play(q)
            if act in ("pause", "resume", "play_pause", "next", "prev", "set_volume", "volume_up", "volume_down"):
                return spp.control(act, value=volume)
            if act == "now_playing":
                return spp.now_playing()
    except Exception as e:  # noqa: BLE001
        logger.warning("Spotify Web API hatası: %s", e)

    if act == "now_playing":
        np = spp.desktop_now_playing()
        return np or "Spotify Web API bağlı değil veya şu an çalan parça başlığı okunamıyor."
    if act in ("set_volume", "volume_up", "volume_down"):
        return (
            "Spotify'ın kendi sesini bilgisayar sesinden ayrı kontrol etmek için Ayarlar ekranından "
            "Spotify Bağla ile giriş yapman gerekiyor."
        )
    if act in ("pause", "resume", "play_pause"):
        return media_control("play_pause")
    if act == "next":
        return media_control("next")
    if act == "prev":
        return media_control("prev")
    if act == "open":
        if _is_windows():
            try:
                os.startfile("spotify:")  # type: ignore[attr-defined]
                return "Spotify açıldı."
            except Exception:  # noqa: BLE001
                pass
        webbrowser.open("https://open.spotify.com")
        return "Spotify web açıldı."
    if act in ("play", "search"):
        if not q:
            return media_control("play_pause")
        track_id = None
        try:
            from ddgs import DDGS

            for backend in ("yahoo", "auto"):
                try:
                    hits = (
                        DDGS(timeout=6).text(
                            f"{q} site:open.spotify.com/track",
                            region="tr-tr",
                            max_results=5,
                            backend=backend,
                        )
                        or []
                    )
                except TypeError:
                    hits = (
                        DDGS().text(
                            f"{q} site:open.spotify.com/track",
                            region="tr-tr",
                            max_results=5,
                            backend=backend,
                        )
                        or []
                    )
                except Exception:  # noqa: BLE001
                    continue
                for h in hits:
                    href = h.get("href") or ""
                    m = re.search(r"open\.spotify\.com/track/([A-Za-z0-9]+)", href)
                    if m:
                        track_id = m.group(1)
                        break
                if track_id:
                    break
        except Exception:  # noqa: BLE001
            pass

        target_uri = f"spotify:track:{track_id}" if track_id else f"spotify:search:{urllib.parse.quote(q)}"
        if _is_windows():
            try:
                os.startfile(target_uri)  # type: ignore[attr-defined]
                desktop_agent.window_control("focus", "spotify")
                time.sleep(1.8)
                desktop_agent.keyboard_shortcut("enter")
                time.sleep(0.2)
                desktop_agent.keyboard_shortcut("space")
                return (
                    f"Spotify'da '{q}' açıldı ve oynatma denendi. Kesin doğrudan oynatma ve ses kontrolü "
                    "için Ayarlar'dan Spotify Bağla yapabilirsin."
                )
            except Exception:  # noqa: BLE001
                pass
        webbrowser.open(
            f"https://open.spotify.com/track/{track_id}"
            if track_id
            else f"https://open.spotify.com/search/{urllib.parse.quote(q)}"
        )
        return f"Spotify web'de '{q}' açıldı."
    return f"Bilinmeyen Spotify komutu: {action}"


def youtube_play(query: str) -> str:
    q = query.strip()
    if not q:
        webbrowser.open("https://www.youtube.com")
        return "YouTube açıldı."
    try:
        html = internet._get_http_client().get(
            "https://www.youtube.com/results",
            params={"search_query": q},
            headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "tr-TR,tr;q=0.9"},
            timeout=8.0,
        ).text
        m = re.search(
            r'"videoRenderer":\{"videoId":"([\w-]{11})".{0,1500}?"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"',
            html,
            re.S,
        )
        if m:
            vid, name = m.group(1), m.group(2).encode().decode("unicode_escape", "ignore")
        else:
            ids = re.findall(r'"videoId":"([\w-]{11})"', html)
            vid, name = (ids[0], q) if ids else (None, q)
        if vid:
            webbrowser.open(f"https://www.youtube.com/watch?v={vid}&autoplay=1")
            threading.Thread(target=desktop_agent.click_youtube_player, daemon=True).start()
            return f"YouTube'da başlatılıyor: {name}"
    except Exception as e:  # noqa: BLE001
        logger.warning("YouTube araması başarısız: %s", e)
    webbrowser.open(f"https://www.youtube.com/results?search_query={urllib.parse.quote(q)}")
    _focus_browser()
    return f"YouTube'da '{q}' arama sonuçları açıldı."


def _find_windows_app(name: str) -> str | None:
    """Windows'ta standart yollar ve Başlat Menüsü kısayollarından uygulama yolunu bulur."""
    if not _is_windows():
        return None
    from pathlib import Path

    key = name.strip().lower()
    if key in ("antigravity", "anti gravity", "google antigravity", "agy"):
        for cmd in ("antigravity", "agy"):
            found = shutil.which(cmd)
            if found:
                return found
        candidates = [
            Path(os.path.expandvars(r"%LOCALAPPDATA%\Programs\Antigravity\Antigravity.exe")),
            Path(os.path.expandvars(r"%LOCALAPPDATA%\Programs\Google\Antigravity\Antigravity.exe")),
            Path(os.path.expandvars(r"%LOCALAPPDATA%\Antigravity\Antigravity.exe")),
            Path(os.path.expandvars(r"%ProgramFiles%\Antigravity\Antigravity.exe")),
            Path(os.path.expandvars(r"%ProgramFiles%\Google\Antigravity\Antigravity.exe")),
        ]
        for cand in candidates:
            if cand.is_file():
                return str(cand)
        shortcut_roots = [
            Path(os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs")),
            Path(os.path.expandvars(r"%ProgramData%\Microsoft\Windows\Start Menu\Programs")),
            Path(os.path.expandvars(r"%USERPROFILE%\Desktop")),
        ]
        for root in shortcut_roots:
            if not root.is_dir():
                continue
            try:
                for p in root.rglob("*.lnk"):
                    low = p.name.lower()
                    if "antigravity" in low and "uninstall" not in low:
                        return str(p)
            except OSError:
                continue
        return None

    if key == "firefox":
        found = shutil.which("firefox")
        if found:
            return found
        for raw_p in (
            r"%ProgramFiles%\Mozilla Firefox\firefox.exe",
            r"%ProgramFiles(x86)%\Mozilla Firefox\firefox.exe",
        ):
            cand = Path(os.path.expandvars(raw_p))
            if cand.is_file():
                return str(cand)
        return None

    if key == "spotify":
        for raw_p in (
            r"%APPDATA%\Spotify\Spotify.exe",
            r"%LOCALAPPDATA%\Microsoft\WindowsApps\Spotify.exe",
        ):
            cand = Path(os.path.expandvars(raw_p))
            if cand.is_file():
                return str(cand)
        return None

    return None


def open_app_or_url(target: str, query: str = "") -> str:
    raw = target.strip()
    key = raw.lower()
    if key in _LOCAL_APP_DOTCOM_ALIASES:
        key = _LOCAL_APP_DOTCOM_ALIASES[key]
        raw = key
    q = query.strip()

    if "youtube" in key:
        if not q and "search_query=" in key:
            q = urllib.parse.unquote_plus(key.split("search_query=", 1)[1])
        if q:
            return youtube_play(q)

    resolved = _APP_SHORTCUTS.get(key, raw)
    if key in ("antigravity", "anti gravity", "google antigravity", "agy") or resolved == "antigravity":
        found_agy = _find_windows_app("antigravity")
        if found_agy:
            resolved = found_agy

    looks_like_domain = (
        " " not in resolved
        and "." in resolved
        and not os.path.exists(resolved)
        and not resolved.lower().endswith((".exe", ".bat", ".cmd", ".lnk", ".msc"))
    )
    if resolved.startswith(("http://", "https://", "www.")) or looks_like_domain:
        url = resolved if resolved.startswith("http") else f"https://{resolved}"
        webbrowser.open(url)
        return f"Tarayıcıda açıldı: {url}"

    if _is_windows():
        try:
            os.startfile(resolved)  # type: ignore[attr-defined]
            return f"Açıldı: {raw}"
        except Exception:  # noqa: BLE001
            fallback = _find_windows_app(key)
            if fallback and fallback != resolved:
                try:
                    os.startfile(fallback)  # type: ignore[attr-defined]
                    return f"Açıldı: {raw}"
                except Exception:  # noqa: BLE001
                    resolved = fallback
            if key == "spotify":
                webbrowser.open("https://open.spotify.com")
                return "Spotify web açıldı."
    try:
        subprocess.Popen(resolved, shell=True)
        return f"Başlatıldı: {raw}"
    except Exception as e:  # noqa: BLE001
        return f"'{raw}' açılamadı: {e}"


def keyboard_shortcut(keys: str) -> str:
    return desktop_agent.keyboard_shortcut(keys)


def get_system_info() -> str:
    parts: list[str] = []
    if _is_windows():
        try:
            class _MEM(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            mem = _MEM()
            mem.dwLength = ctypes.sizeof(_MEM)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
                parts.append(f"RAM %{mem.dwMemoryLoad} ({mem.ullAvailPhys / 1024**3:.1f} / {mem.ullTotalPhys / 1024**3:.1f} GB boş)")
        except Exception:  # noqa: BLE001
            pass

        try:
            class _PWR(ctypes.Structure):
                _fields_ = [
                    ("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong),
                ]
            pwr = _PWR()
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(pwr)) and 0 <= pwr.BatteryLifePercent <= 100:
                ac = "şarjda" if pwr.ACLineStatus == 1 else "pilde"
                parts.append(f"Pil %{pwr.BatteryLifePercent} ({ac})")
        except Exception:  # noqa: BLE001
            pass

    try:
        root_drive = "C:\\" if _is_windows() else "/"
        total, _used, free = shutil.disk_usage(root_drive)
        parts.append(f"Disk {free / 1024**3:.1f} GB boş (toplam {total / 1024**3:.0f} GB)")
    except Exception:  # noqa: BLE001
        pass

    return "; ".join(parts) if parts else "Sistem bilgisi alınamadı."


def system_power(action: str) -> str:
    if not _is_windows():
        return "Güç komutları yalnızca Windows'ta desteklenir."
    act = action.strip().lower()
    if act == "lock":
        ctypes.windll.user32.LockWorkStation()
        return "Bilgisayar ekranı kilitlendi."
    if act == "sleep":
        subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], creationflags=_NO_WINDOW)
        return "Bilgisayar uyku moduna alınıyor."
    if act == "shutdown":
        subprocess.Popen(["shutdown", "/s", "/t", "15"], creationflags=_NO_WINDOW)
        return "Bilgisayar 15 saniye içinde kapanacak. İptal etmek için iptal et diyebilirsin."
    if act == "restart":
        subprocess.Popen(["shutdown", "/r", "/t", "15"], creationflags=_NO_WINDOW)
        return "Bilgisayar 15 saniye içinde yeniden başlayacak."
    if act == "cancel_shutdown":
        subprocess.Popen(["shutdown", "/a"], creationflags=_NO_WINDOW)
        return "Kapatma iptal edildi."
    return f"Geçersiz güç komutu: {action}"


def run_pc_command(command: str, timeout_s: int = 15) -> str:
    cmd = command.strip()
    if not cmd:
        return "Komut boş."
    logger.warning("💻 [PC KOMUTU]: %s", cmd)
    shell_cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd] if _is_windows() else ["sh", "-c", cmd]
    try:
        proc = subprocess.run(
            shell_cmd,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            encoding="utf-8",
            errors="replace",
            creationflags=_NO_WINDOW,
        )
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()
        if proc.returncode == 0:
            return out[:800] if out else "Komut başarıyla çalıştırıldı."
        return f"Hata kodu {proc.returncode}: {(err or out)[:500]}"
    except subprocess.TimeoutExpired:
        return f"Komut {timeout_s} saniyede tamamlanamadı."
    except Exception as e:  # noqa: BLE001
        return f"Komut çalıştırılamadı: {e}"


def list_directory(path: str) -> str:
    from pathlib import Path

    p = Path(os.path.expandvars(path.strip() or ".")).expanduser()
    if not p.exists():
        return f"Klasör bulunamadı: {p}"
    if not p.is_dir():
        return f"Bu bir klasör değil: {p}"
    entries = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:40]
    names = [f"[KLASÖR] {e.name}" if e.is_dir() else e.name for e in entries]
    return f"{p} ({len(entries)} öğe): " + ", ".join(names) if names else f"{p} boş."


def read_text_file(path: str, max_chars: int = 2000) -> str:
    from pathlib import Path

    p = Path(os.path.expandvars(path.strip())).expanduser()
    if not p.exists() or not p.is_file():
        return f"Dosya bulunamadı: {p}"
    try:
        content = p.read_text(encoding="utf-8", errors="replace")
        if len(content) > max_chars:
            return content[:max_chars] + f"\n... (toplam {len(content)} karakter)"
        return content or "(dosya boş)"
    except Exception as e:  # noqa: BLE001
        return f"Dosya okunamadı: {e}"


def write_text_file(path: str, content: str, append: bool = False) -> str:
    from pathlib import Path

    p = Path(os.path.expandvars(path.strip())).expanduser()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        mode = "a" if append else "w"
        with p.open(mode, encoding="utf-8") as f:
            f.write(content)
        action = "eklendi" if append else "yazıldı"
        return f"Dosya {action}: {p}"
    except Exception as e:  # noqa: BLE001
        return f"Dosya yazılamadı: {e}"
