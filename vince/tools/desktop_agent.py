"""Tam yetkili masaüstü ajanı — ekran görme, fare, klavye, pencere, pano, parlaklık, dosya arama."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import io
import os
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from vince.config import cfg, get_logger

logger = get_logger(__name__)

# Yüksek DPI ekranlarda fare koordinatlarının birebir tutması için
if os.name == "nt":
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:  # noqa: BLE001
        pass

_TR_MAP = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
_live_image_sink: Callable[[bytes], None] | None = None
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
_VISION_MODELS = (
    "gemini-3-flash-preview",
    "gemini-3.1-flash-lite",
    "gemini-3.8-flash",
    "gemini-flash-latest",
)
_vision_lock = threading.Lock()
_vision_client: Any = None
_vision_client_key: str = ""
_preferred_vision_model: str | None = None
_no_thinking_vision_models: set[str] = set()
_vision_model_cooldown_until: dict[str, float] = {}
_VISION_429_COOLDOWN_S = 90.0

_BROWSER_PROCS = {"firefox", "chrome", "msedge", "brave", "opera"}

_APP_EXE_ALIASES = {
    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",
    "firefox": "firefox.exe",
    "edge": "msedge.exe",
    "msedge": "msedge.exe",
    "brave": "brave.exe",
    "spotify": "Spotify.exe",
    "antigravity": "Antigravity.exe",
    "anti gravity": "Antigravity.exe",
    "agy": "Antigravity.exe",
    "not defteri": "notepad.exe",
    "notepad": "notepad.exe",
    "hesap makinesi": "CalculatorApp.exe",
    "calc": "CalculatorApp.exe",
    "vscode": "Code.exe",
    "vs code": "Code.exe",
    "code": "Code.exe",
    "discord": "Discord.exe",
    "whatsapp": "WhatsApp.exe",
    "kamera": "WindowsCamera.exe",
    "camera": "WindowsCamera.exe",
    "paint": "mspaint.exe",
    "word": "WINWORD.EXE",
    "excel": "EXCEL.EXE",
    "powerpoint": "POWERPNT.EXE",
    "steam": "steam.exe",
    "telegram": "Telegram.exe",
}

_VK_SPECIAL = {
    "ctrl": 0x11, "control": 0x11,
    "alt": 0x12,
    "shift": 0x10,
    "win": 0x5B, "windows": 0x5B, "super": 0x5B,
    "space": 0x20, "bosluk": 0x20,
    "enter": 0x0D, "return": 0x0D,
    "esc": 0x1B, "escape": 0x1B,
    "tab": 0x09,
    "backspace": 0x08, "back": 0x08,
    "delete": 0x2E, "del": 0x2E,
    "insert": 0x2D, "ins": 0x2D,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pgup": 0x21,
    "pagedown": 0x22, "pgdn": 0x22,
    "capslock": 0x14,
    "printscreen": 0x2C, "prtsc": 0x2C,
    "play_pause": 0xB3, "next": 0xB0, "prev": 0xB1, "stop": 0xB2,
    "volume_up": 0xAF, "volume_down": 0xAE, "mute": 0xAD,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
}
_EXTENDED_VKS = {0x5B, 0x26, 0x28, 0x25, 0x27, 0x24, 0x23, 0x21, 0x22, 0x2D, 0x2E}


def _norm_tr(text: str) -> str:
    return text.translate(_TR_MAP).lower().strip()


def set_live_image_sink(sink: Callable[[bytes], None] | None) -> None:
    global _live_image_sink
    _live_image_sink = sink


# ── Pencere ve İşlem Yardımcıları (Win32) ────────────────────────────────────

_ENUM_WINDOWS_PROC = (
    ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM) if os.name == "nt" else None
)


def _configure_win32_apis() -> None:
    """64-bit Windows'ta HWND/HANDLE kesilmesini önlemek için Win32 argtypes/restype tanımlar."""
    if os.name != "nt":
        return
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, wintypes.LPDWORD]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    if _ENUM_WINDOWS_PROC is not None:
        user32.EnumWindows.argtypes = [_ENUM_WINDOWS_PROC, wintypes.LPARAM]
        user32.EnumWindows.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.AttachThreadInput.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.MoveWindow.argtypes = [
        wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.BOOL
    ]
    user32.MoveWindow.restype = wintypes.BOOL
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    user32.SetCursorPos.restype = wintypes.BOOL
    user32.mouse_event.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t]
    user32.mouse_event.restype = None
    user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
    user32.keybd_event.restype = None
    user32.VkKeyScanW.argtypes = [wintypes.WORD]
    user32.VkKeyScanW.restype = ctypes.c_short

    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, wintypes.LPDWORD
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD


_configure_win32_apis()


def _enum_visible_windows() -> list[tuple[int, str, str]]:
    """Görünür üst düzey pencereleri [(hwnd, title, proc_stem)] olarak döner."""
    if os.name != "nt" or _ENUM_WINDOWS_PROC is None:
        return []
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    results: list[tuple[int, str, str]] = []

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title or title == "Program Manager":
            return True

        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = ""
        hproc = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if hproc:
            try:
                pbuf = ctypes.create_unicode_buffer(512)
                psize = wintypes.DWORD(512)
                if kernel32.QueryFullProcessImageNameW(hproc, 0, pbuf, ctypes.byref(psize)):
                    proc_name = Path(pbuf.value).stem.lower()
            finally:
                kernel32.CloseHandle(hproc)
        results.append((int(hwnd), title, proc_name))
        return True

    user32.EnumWindows(_ENUM_WINDOWS_PROC(_cb), 0)
    return results


def focus_window_handle(hwnd: int) -> bool:
    if os.name != "nt" or not hwnd:
        return False
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        else:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW

        fg = user32.GetForegroundWindow()
        cur_tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        tgt_tid = user32.GetWindowThreadProcessId(hwnd, None)

        if fg_tid and fg_tid != cur_tid:
            user32.AttachThreadInput(fg_tid, cur_tid, True)
        if tgt_tid and tgt_tid != cur_tid:
            user32.AttachThreadInput(tgt_tid, cur_tid, True)
        try:
            user32.BringWindowToTop(hwnd)
            ok = bool(user32.SetForegroundWindow(hwnd))
        finally:
            if fg_tid and fg_tid != cur_tid:
                user32.AttachThreadInput(fg_tid, cur_tid, False)
            if tgt_tid and tgt_tid != cur_tid:
                user32.AttachThreadInput(tgt_tid, cur_tid, False)
        return ok
    except Exception:  # noqa: BLE001
        return False


def find_browser_hwnd() -> int | None:
    wins = _enum_visible_windows()
    browsers = [(h, t, p) for h, t, p in wins if p in _BROWSER_PROCS]
    for h, t, _p in browsers:
        if "youtube" in t.lower():
            return h
    return browsers[0][0] if browsers else None


def click_youtube_player() -> None:
    """Yeni açılan YouTube sekmesini öne getirip oynatıcı alanına bir kez tıklar."""
    if os.name != "nt":
        return
    time.sleep(2.8)
    hwnd = find_browser_hwnd()
    if not hwnd:
        return
    focus_window_handle(hwnd)
    time.sleep(0.25)
    rect = wintypes.RECT()
    if ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        w = max(100, rect.right - rect.left)
        h = max(100, rect.bottom - rect.top)
        x = rect.left + int(w * 0.38)
        y = rect.top + int(h * 0.42)
        mouse_action("click", x, y)


# ── Fare, Klavye ve Pano ─────────────────────────────────────────────────────

def mouse_action(action: str, x: int = 0, y: int = 0, amount: int = 0) -> str:
    if os.name != "nt":
        return "Fare kontrolü yalnızca Windows'ta desteklenir."
    user32 = ctypes.windll.user32
    act = action.strip().lower()

    if act in ("click", "double_click", "right_click", "move"):
        user32.SetCursorPos(int(x), int(y))
        time.sleep(0.03)
        if act == "move":
            return f"Fare ({x}, {y}) konumuna taşındı."
        if act == "click":
            user32.mouse_event(0x0002, 0, 0, 0, 0)
            user32.mouse_event(0x0004, 0, 0, 0, 0)
            return f"({x}, {y}) noktasına tıklandı."
        if act == "double_click":
            for _ in range(2):
                user32.mouse_event(0x0002, 0, 0, 0, 0)
                user32.mouse_event(0x0004, 0, 0, 0, 0)
                time.sleep(0.06)
            return f"({x}, {y}) noktasına çift tıklandı."
        if act == "right_click":
            user32.mouse_event(0x0008, 0, 0, 0, 0)
            user32.mouse_event(0x0010, 0, 0, 0, 0)
            return f"({x}, {y}) noktasına sağ tıklandı."

    if act == "scroll":
        if x or y:
            user32.SetCursorPos(int(x), int(y))
            time.sleep(0.02)
        delta = int(amount if amount else -3) * 120
        user32.mouse_event(0x0800, 0, 0, ctypes.c_uint32(delta).value, 0)
        direction = "yukarı" if delta > 0 else "aşağı"
        return f"Sayfa {direction} kaydırıldı."

    return f"Bilinmeyen fare komutu: {action}"


def _resolve_vk(token: str) -> int | None:
    t = token.strip().lower()
    if t in _VK_SPECIAL:
        return _VK_SPECIAL[t]
    if len(t) == 1:
        if "a" <= t <= "z" or "0" <= t <= "9":
            return ord(t.upper())
        res = ctypes.windll.user32.VkKeyScanW(ord(t))
        if res != -1:
            return res & 0xFF
    return None


def keyboard_shortcut(keys: str) -> str:
    if os.name != "nt":
        return "Klavye kısayolları yalnızca Windows'ta desteklenir."
    tokens = [p.strip() for p in keys.split("+") if p.strip()]
    if not tokens:
        return "Tuş belirtilmedi."
    vks: list[int] = []
    for tok in tokens:
        vk = _resolve_vk(tok)
        if vk is None:
            return f"Tanınmayan tuş: {tok}"
        vks.append(vk)

    user32 = ctypes.windll.user32
    for vk in vks:
        flags = 0x0001 if vk in _EXTENDED_VKS else 0
        user32.keybd_event(vk, 0, flags, 0)
        time.sleep(0.015)
    for vk in reversed(vks):
        flags = 0x0002 | (0x0001 if vk in _EXTENDED_VKS else 0)
        user32.keybd_event(vk, 0, flags, 0)
    return f"Tuş gönderildi: {keys}"


def _clipboard_get() -> str:
    if os.name != "nt":
        return ""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL

    CF_UNICODETEXT = 13
    for _ in range(4):
        if user32.OpenClipboard(None):
            try:
                if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
                    return ""
                h = user32.GetClipboardData(CF_UNICODETEXT)
                if not h:
                    return ""
                ptr = kernel32.GlobalLock(h)
                if not ptr:
                    return ""
                try:
                    return ctypes.wstring_at(ptr)
                finally:
                    kernel32.GlobalUnlock(h)
            finally:
                user32.CloseClipboard()
        time.sleep(0.05)

    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", "Get-Clipboard"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=4, creationflags=_NO_WINDOW,
    )
    return (proc.stdout or "").rstrip("\r\n")


def _clipboard_set(text: str) -> bool:
    if os.name != "nt":
        return False
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL

    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    data = (text + "\x00").encode("utf-16-le")

    for _ in range(4):
        if user32.OpenClipboard(None):
            h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
            if not h:
                user32.CloseClipboard()
                return False
            ptr = kernel32.GlobalLock(h)
            if not ptr:
                kernel32.GlobalFree(h)
                user32.CloseClipboard()
                return False
            ctypes.memmove(ptr, data, len(data))
            kernel32.GlobalUnlock(h)
            user32.EmptyClipboard()
            ok = bool(user32.SetClipboardData(CF_UNICODETEXT, h))
            if not ok:
                kernel32.GlobalFree(h)
            user32.CloseClipboard()
            return ok
        time.sleep(0.05)

    subprocess.run(
        ["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value $input"],
        input=text, text=True, encoding="utf-8", timeout=4, creationflags=_NO_WINDOW,
    )
    return True


def clipboard_op(action: str, text: str = "") -> str:
    act = action.strip().lower()
    if act == "read":
        val = _clipboard_get()
        return f"Panodaki metin: {val[:1500]}" if val else "Pano şu an boş."
    if act == "write":
        ok = _clipboard_set(text)
        return "Metin panoya kopyalandı." if ok else "Panoya yazılamadı."
    return f"Bilinmeyen pano işlemi: {action}"


def type_text(text: str, press_enter: bool = False) -> str:
    if os.name != "nt":
        return "Yazma komutu yalnızca Windows'ta desteklenir."
    if not text:
        return "Yazılacak metin boş."
    prev = _clipboard_get()
    if not _clipboard_set(text):
        return "Metin yazma hazırlığı başarısız."
    time.sleep(0.03)
    keyboard_shortcut("ctrl+v")
    time.sleep(0.08)
    if press_enter:
        keyboard_shortcut("enter")
        time.sleep(0.05)
    if prev:
        _clipboard_set(prev)
    return f"Yazıldı: {text[:120]}"


# ── Pencere, Uygulama, Parlaklık, Kamera ─────────────────────────────────────

def list_windows() -> str:
    wins = _enum_visible_windows()
    if not wins:
        return "Açık pencere bulunamadı."
    lines = [f"{title} ({proc or 'uygulama'})" for _h, title, proc in wins[:20]]
    return "Açık pencereler: " + " | ".join(lines)


def window_control(action: str, title: str) -> str:
    if os.name != "nt":
        return "Pencere kontrolü yalnızca Windows'ta desteklenir."
    act = action.strip().lower()
    q = _norm_tr(title)
    if not q:
        return "Pencere adı belirtilmedi."

    wins = _enum_visible_windows()
    match = None
    for h, t, p in wins:
        if q in _norm_tr(t) or q in _norm_tr(p):
            match = (h, t, p)
            break
    if not match:
        return f"'{title}' ile eşleşen açık pencere bulunamadı."

    hwnd, win_title, _ = match
    user32 = ctypes.windll.user32
    if act == "focus":
        focus_window_handle(hwnd)
        return f"Öne getirildi: {win_title}"
    if act == "minimize":
        user32.ShowWindow(hwnd, 6)
        return f"Küçültüldü: {win_title}"
    if act == "maximize":
        user32.ShowWindow(hwnd, 3)
        return f"Tam ekran yapıldı: {win_title}"
    if act == "restore":
        user32.ShowWindow(hwnd, 9)
        return f"Eski boyutuna döndürüldü: {win_title}"
    if act == "close":
        user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
        return f"Kapatma sinyali gönderildi: {win_title}"
    return f"Bilinmeyen pencere komutu: {action}"


_WINDOW_ALIASES: dict[str, tuple[str, ...]] = {
    "antigravity": ("antigravity", "agy"),
    "anti gravity": ("antigravity", "agy"),
    "google antigravity": ("antigravity", "agy"),
    "agy": ("antigravity", "agy"),
    "firefox": ("firefox", "mozilla firefox"),
    "spotify": ("spotify",),
    "chrome": ("chrome", "google chrome"),
    "edge": ("msedge", "edge"),
    "vscode": ("code", "visual studio code"),
    "vs code": ("code", "visual studio code"),
    "notepad": ("notepad", "not defteri"),
    "not defteri": ("notepad", "not defteri"),
}


def _find_window_match(
    query: str, wins: list[tuple[int, str, str]]
) -> tuple[int, str, str] | None:
    q = _norm_tr(query)
    if not q:
        return None
    raw_terms = list(_WINDOW_ALIASES.get(q, ()))
    raw_terms.append(q)
    if any(sep in q for sep in ("\\", "/")) or q.endswith(".exe"):
        raw_terms.append(_norm_tr(Path(q).stem))
    terms = [t for t in dict.fromkeys(raw_terms) if t]

    for h, t, p in wins:
        np = _norm_tr(p)
        if np and any(np == term or np.startswith(term) for term in terms):
            return h, t, p
    for h, t, p in wins:
        nt, np = _norm_tr(t), _norm_tr(p)
        if any(term in np or term in nt for term in terms):
            return h, t, p
    return None


def _get_work_area() -> tuple[int, int, int, int]:
    if os.name != "nt":
        return (0, 0, 1920, 1080)
    user32 = ctypes.windll.user32
    rect = wintypes.RECT()
    if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
        return (
            int(rect.left),
            int(rect.top),
            max(100, int(rect.right - rect.left)),
            max(100, int(rect.bottom - rect.top)),
        )
    return (0, 0, max(100, int(user32.GetSystemMetrics(0))), max(100, int(user32.GetSystemMetrics(1))))


def compute_tile_rects(
    layout: str,
    work_area: tuple[int, int, int, int],
    left_ratio: float = 0.65,
) -> dict[str, tuple[int, int, int, int]]:
    x, y, w, h = (int(v) for v in work_area)
    act = _norm_tr(layout or "work")
    ratio = min(0.80, max(0.30, float(left_ratio)))
    if act == "split":
        ratio = 0.50
    if act in ("work", "split"):
        lw = int(round(w * ratio))
        rw = w - lw
        return {"left": (x, y, lw, h), "right": (x + lw, y, rw, h)}
    if act == "left":
        return {"target": (x, y, w // 2, h)}
    if act == "right":
        lw = w // 2
        return {"target": (x + lw, y, w - lw, h)}
    if act == "top":
        return {"target": (x, y, w, h // 2)}
    if act == "bottom":
        th = h // 2
        return {"target": (x, y + th, w, h - th)}
    if act == "focus":
        return {"target": (x, y, w, h)}
    return {}


def _place_window(hwnd: int, x: int, y: int, w: int, h: int) -> bool:
    if os.name != "nt" or not hwnd:
        return False
    user32 = ctypes.windll.user32
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    return bool(user32.MoveWindow(hwnd, int(x), int(y), max(100, int(w)), max(100, int(h)), True))


def arrange_windows(
    layout: str = "work",
    left: str = "",
    right: str = "",
    minimize: str = "",
    target: str = "",
    left_ratio: float | None = None,
) -> str:
    if os.name != "nt":
        return "Pencere yerleşimi yalnızca Windows'ta desteklenir."
    act = _norm_tr(layout or "work")
    ratio = float(cfg("gestures", "tile_left_ratio", default=0.65)) if left_ratio is None else float(left_ratio)
    rects = compute_tile_rects(act, _get_work_area(), left_ratio=ratio)
    if not rects:
        return f"Bilinmeyen pencere yerleşimi: {layout}"

    wins = _enum_visible_windows()
    if not wins:
        return "Yerleştirilecek açık pencere bulunamadı."

    user32 = ctypes.windll.user32
    used_hwnds: set[int] = set()
    placed: list[str] = []
    focus_hwnd: int | None = None

    if act in ("work", "split"):
        left_q = left.strip() or "antigravity"
        right_q = right.strip() or "firefox"
        min_q = minimize.strip() or ("spotify" if act == "work" else "")

        if left_q:
            m_left = _find_window_match(left_q, wins)
            if m_left and m_left[0] not in used_hwnds:
                hwnd, _title, proc = m_left
                if _place_window(hwnd, *rects["left"]):
                    used_hwnds.add(hwnd)
                    focus_hwnd = hwnd
                    placed.append(f"sol: {proc or left_q}")

        if right_q:
            m_right = _find_window_match(right_q, [w for w in wins if w[0] not in used_hwnds])
            if m_right:
                hwnd, _title, proc = m_right
                if _place_window(hwnd, *rects["right"]):
                    used_hwnds.add(hwnd)
                    if focus_hwnd is None:
                        focus_hwnd = hwnd
                    placed.append(f"sağ: {proc or right_q}")

        if min_q:
            m_min = _find_window_match(min_q, [w for w in wins if w[0] not in used_hwnds])
            if m_min:
                user32.ShowWindow(m_min[0], 6)  # SW_MINIMIZE
                used_hwnds.add(m_min[0])
                placed.append(f"küçültülen: {m_min[2] or min_q}")
    else:
        tgt_q = target.strip() or left.strip() or right.strip()
        m_tgt = _find_window_match(tgt_q, wins) if tgt_q else None
        if m_tgt:
            hwnd, title, proc = m_tgt
        else:
            fg = int(user32.GetForegroundWindow() or 0)
            m_fg = next((w for w in wins if w[0] == fg), wins[0])
            hwnd, title, proc = m_fg
        if _place_window(hwnd, *rects["target"]):
            focus_hwnd = hwnd
            placed.append(f"{act}: {proc or title[:24]}")

    if focus_hwnd:
        focus_window_handle(focus_hwnd)
    if not placed:
        return "Hedeflenen açık pencereler bulunamadı."
    return "Pencereler yerleştirildi (" + ", ".join(placed) + ")."


def selected_text(action: str = "read", text: str = "") -> str:
    if os.name != "nt":
        return "Seçili metin işlemi yalnızca Windows'ta desteklenir."
    act = _norm_tr(action or "read")
    if act == "replace":
        if not text:
            return "Değiştirilecek metin boş."
        type_text(text, press_enter=False)
        return f"Seçili metin değiştirildi: {text[:120]}"
    if act == "read":
        prev = _clipboard_get()
        _clipboard_set("")
        time.sleep(0.02)
        keyboard_shortcut("ctrl+c")
        captured = ""
        for _ in range(4):
            time.sleep(0.055)
            captured = _clipboard_get()
            if captured:
                break
        if prev:
            _clipboard_set(prev)
        if captured:
            return f"Seçili metin: {captured[:2500]}"
        return "Seçili metin alınamadı (ekranda metin seçili olmayabilir)."
    return f"Bilinmeyen seçili metin komutu: {action}"


def close_app(name: str) -> str:
    if os.name != "nt":
        return "Uygulama kapatma yalnızca Windows'ta desteklenir."
    raw = name.strip()
    key = _norm_tr(raw)
    exe = _APP_EXE_ALIASES.get(key) or _APP_EXE_ALIASES.get(raw.lower())
    if not exe:
        exe = raw if raw.lower().endswith(".exe") else f"{raw}.exe"

    proc = subprocess.run(
        ["taskkill", "/IM", exe, "/T"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=8, creationflags=_NO_WINDOW,
    )
    if proc.returncode == 0:
        return f"Uygulama kapatıldı: {raw}"
    # Nazik kapatma kabul etmezse zorla dene
    proc_f = subprocess.run(
        ["taskkill", "/IM", exe, "/T", "/F"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=8, creationflags=_NO_WINDOW,
    )
    if proc_f.returncode == 0:
        return f"Uygulama kapatıldı: {raw}"
    return f"'{raw}' kapatılamadı (çalışmıyor olabilir)."


def screen_brightness(level: int) -> str:
    if os.name != "nt":
        return "Parlaklık kontrolü yalnızca Windows'ta desteklenir."
    lvl = max(0, min(100, int(level)))
    cmd = f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1, {lvl})"
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=8, creationflags=_NO_WINDOW,
    )
    if proc.returncode == 0:
        return f"Ekran parlaklığı %{lvl} olarak ayarlandı."
    return f"Parlaklık ayarlanamadı (harici monitör olabilir): {(proc.stderr or proc.stdout).strip()[:200]}"


def camera_app(action: str = "open") -> str:
    act = action.strip().lower()
    if os.name != "nt":
        return "Kamera uygulaması kontrolü yalnızca Windows'ta desteklenir."
    if act == "close":
        return close_app("WindowsCamera.exe")
    try:
        os.startfile("microsoft.windows.camera:")  # type: ignore[attr-defined]
        return "Windows Kamera uygulaması açıldı."
    except Exception as e:  # noqa: BLE001
        return f"Kamera uygulaması açılamadı: {e}"


# ── Ekran Görüntüsü & Ekranı Görme ───────────────────────────────────────────

def take_screenshot(filename: str = "") -> str:
    from PIL import ImageGrab

    img = ImageGrab.grab(all_screens=False)
    desk = Path.home() / "Desktop"
    base = desk if desk.exists() else (Path.home() / "Pictures" / "Screenshots")
    base.mkdir(parents=True, exist_ok=True)
    name = filename.strip() or f"vince_ekran_{datetime.now():%Y%m%d_%H%M%S}.png"
    if not name.lower().endswith((".png", ".jpg", ".jpeg")):
        name += ".png"
    out = base / name
    img.save(out)
    return f"Ekran görüntüsü kaydedildi: {out}"


def _get_vision_client(key: str):
    global _vision_client, _vision_client_key
    from google import genai

    with _vision_lock:
        if _vision_client is None or _vision_client_key != key:
            _vision_client = genai.Client(
                api_key=key,
                http_options={"api_version": "v1beta", "timeout": 20000},
            )
            _vision_client_key = key
        return _vision_client


def _build_vision_config(types_mod: Any, model: str, include_thinking: bool = True):
    if not hasattr(types_mod, "GenerateContentConfig"):
        return None
    kwargs: dict[str, Any] = {
        "temperature": 0.2,
        "max_output_tokens": 450,
    }
    if include_thinking and hasattr(types_mod, "ThinkingConfig"):
        if model.startswith("gemini-3") and hasattr(types_mod, "ThinkingLevel"):
            kwargs["thinking_config"] = types_mod.ThinkingConfig(
                thinking_level=types_mod.ThinkingLevel.MINIMAL
            )
        else:
            kwargs["thinking_config"] = types_mod.ThinkingConfig(thinking_budget=0)
    return types_mod.GenerateContentConfig(**kwargs)


def _select_vision_models() -> list[str]:
    pref = _preferred_vision_model
    ordered = [pref, *(m for m in _VISION_MODELS if m != pref)] if pref else list(_VISION_MODELS)
    now = time.monotonic()
    with _vision_lock:
        ready = [m for m in ordered if _vision_model_cooldown_until.get(m, 0.0) <= now]
        if ready:
            return ready
        return sorted(ordered, key=lambda m: _vision_model_cooldown_until.get(m, 0.0))


def see_screen(question: str = "") -> str:
    global _preferred_vision_model
    from PIL import Image, ImageGrab
    from google.genai import types

    key = os.environ.get("GEMINI_API_KEY", "").strip() or os.environ.get("GOOGLE_API_KEY", "").strip()
    if not key:
        return "Ekranı analiz etmek için GEMINI_API_KEY gerekli."

    img = ImageGrab.grab(all_screens=False)
    orig_w, orig_h = img.size
    if orig_w > 1280:
        new_h = max(1, int(orig_h * 1280 / orig_w))
        img = img.resize((1280, new_h), Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=78)
    jpg_bytes = buf.getvalue()

    if _live_image_sink is not None:
        try:
            _live_image_sink(jpg_bytes)
        except Exception:  # noqa: BLE001
            pass

    q = question.strip() or "Ekranda şu an ne açık, kısaca özetle."
    prompt = (
        f"Bu bir Windows ekran görüntüsüdür (orijinal çözünürlük {orig_w}x{orig_h} piksel). "
        f"Kullanıcının sorusu/hedefi: {q}\n"
        "Türkçe, kısa ve net cevap ver. Ekranda tıklanması gerekebilecek önemli buton, bağlantı veya alanlar varsa "
        f"orijinal {orig_w}x{orig_h} koordinat sistemindeki yaklaşık (x, y) koordinatlarını da belirt."
    )

    client = _get_vision_client(key)
    models = _select_vision_models()
    contents = [types.Part.from_bytes(data=jpg_bytes, mime_type="image/jpeg"), prompt]
    last_err: Exception | None = None
    for model in models:
        use_thinking = model not in _no_thinking_vision_models
        try:
            gen_cfg = _build_vision_config(types, model, include_thinking=use_thinking)
            try:
                resp = (
                    client.models.generate_content(model=model, contents=contents, config=gen_cfg)
                    if gen_cfg is not None
                    else client.models.generate_content(model=model, contents=contents)
                )
            except TypeError:
                resp = client.models.generate_content(model=model, contents=contents)
            except Exception as e:  # noqa: BLE001
                err_low = str(e).lower()
                if use_thinking and ("thinking" in err_low or "400" in err_low or "invalid_argument" in err_low):
                    _no_thinking_vision_models.add(model)
                    fallback_cfg = _build_vision_config(types, model, include_thinking=False)
                    resp = (
                        client.models.generate_content(model=model, contents=contents, config=fallback_cfg)
                        if fallback_cfg is not None
                        else client.models.generate_content(model=model, contents=contents)
                    )
                else:
                    raise
            txt = (resp.text or "").strip()
            if txt:
                _preferred_vision_model = model
                return txt
        except Exception as e:  # noqa: BLE001
            if model == _preferred_vision_model:
                _preferred_vision_model = None
            err_low = str(e).lower()
            if "429" in err_low or "resource_exhausted" in err_low or "quota" in err_low:
                with _vision_lock:
                    _vision_model_cooldown_until[model] = time.monotonic() + _VISION_429_COOLDOWN_S
            last_err = e
    return f"Ekran analiz edilemedi: {last_err}"


# ── Dosya Arama ──────────────────────────────────────────────────────────────

def search_files(query: str, folder: str = "desktop") -> str:
    q_norm = _norm_tr(query)
    if not q_norm:
        return "Aranacak dosya adı boş."
    terms = [t for t in q_norm.split() if t]

    f_key = _norm_tr(folder or "desktop")
    folder_map = {
        "desktop": Path.home() / "Desktop",
        "masaustu": Path.home() / "Desktop",
        "documents": Path.home() / "Documents",
        "belgeler": Path.home() / "Documents",
        "downloads": Path.home() / "Downloads",
        "indirilenler": Path.home() / "Downloads",
        "pictures": Path.home() / "Pictures",
        "resimler": Path.home() / "Pictures",
        "user": Path.home(),
        "home": Path.home(),
    }
    root = folder_map.get(f_key, Path(os.path.expandvars(folder.strip())).expanduser())
    if not root.exists():
        return f"Klasör bulunamadı: {root}"

    skip = {".git", "node_modules", "__pycache__", ".venv", "$recycle.bin"}
    matches: list[str] = []
    max_depth = 4

    for dirpath, dirnames, filenames in os.walk(root):
        rel_parts = Path(dirpath).relative_to(root).parts if Path(dirpath) != root else ()
        if len(rel_parts) >= max_depth:
            dirnames[:] = []
        else:
            dirnames[:] = [d for d in dirnames if d.lower() not in skip]

        for name in [*dirnames, *filenames]:
            norm_name = _norm_tr(name)
            if all(t in norm_name for t in terms):
                matches.append(str(Path(dirpath) / name))
                if len(matches) >= 20:
                    return "Bulunan dosyalar: " + " | ".join(matches)

    if not matches:
        return f"'{root}' içinde '{query}' ile eşleşen dosya bulunamadı."
    return "Bulunan dosyalar: " + " | ".join(matches)
