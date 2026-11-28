"""Windows Sistem Tepsisi (System Tray) desteği — sıfır harici bağımlılık, saf Win32 ctypes."""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Callable

from vince.config import get_logger

logger = get_logger(__name__)

_WM_NULL = 0x0000
_WM_DESTROY = 0x0002
_WM_CLOSE = 0x0010
_WM_CONTEXTMENU = 0x007B
_WM_LBUTTONUP = 0x0202
_WM_LBUTTONDBLCLK = 0x0203
_WM_RBUTTONUP = 0x0205
_WM_HOTKEY = 0x0312
_WM_TRAY = 0x0400 + 20  # WM_APP/WM_USER güvenli aralığı
_WM_SHOW_EXISTING = 0x0400 + 21
_WM_UPDATE_HOTKEY = 0x0400 + 22

_HOTKEY_ID = 1
_MOD_ALT = 0x0001
_MOD_CONTROL = 0x0002
_MOD_SHIFT = 0x0004
_MOD_WIN = 0x0008
_MOD_NOREPEAT = 0x4000

_TRAY_CLASS_NAME = "VinceTrayWindow_SingleInstance"
_SINGLE_INSTANCE_MUTEX = "Local\\VinceDesktopAssistantSingleInstance"
_ERROR_ALREADY_EXISTS = 183

_NIM_ADD = 0x00000000
_NIM_MODIFY = 0x00000001
_NIM_DELETE = 0x00000002

_NIF_MESSAGE = 0x00000001
_NIF_ICON = 0x00000002
_NIF_TIP = 0x00000004
_NIF_INFO = 0x00000010
_NIIF_INFO = 0x00000001

_IMAGE_ICON = 1
_LR_LOADFROMFILE = 0x0010
_LR_DEFAULTSIZE = 0x0040
_IDI_APPLICATION = 32512

_MF_STRING = 0x00000000
_MF_GRAYED = 0x00000001
_MF_SEPARATOR = 0x00000800

_TPM_LEFTALIGN = 0x0000
_TPM_BOTTOMALIGN = 0x0020
_TPM_RIGHTBUTTON = 0x0002
_TPM_RETURNCMD = 0x0100
_TPM_NONOTIFY = 0x0080

_CMD_SHOW = 1001
_CMD_TOGGLE_RUN = 1002
_CMD_WAKE_SLEEP = 1003
_CMD_MUTE = 1004
_CMD_EXIT = 1005


def acquire_single_instance(name: str = _SINGLE_INSTANCE_MUTEX) -> tuple[bool, int | None]:
    """Aynı anda yalnızca tek bir VINCE örneği çalışmasını garantiler."""
    if os.name != "nt":
        return True, None
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    handle = kernel32.CreateMutexW(None, False, name)
    err = ctypes.get_last_error()
    if not handle:
        return True, None
    if err == _ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return False, None
    return True, int(handle)


def release_single_instance(handle: int | None) -> None:
    if not handle or os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CloseHandle(handle)
    except Exception:  # noqa: BLE001
        pass


def notify_existing_instance(class_name: str = _TRAY_CLASS_NAME) -> bool:
    """Çalışmakta olan mevcut VINCE penceresini öne getirmesi için uyandırır."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        user32.FindWindowW.restype = wintypes.HWND
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
        user32.PostMessageW.restype = wintypes.BOOL

        hwnd = user32.FindWindowW(class_name, None)
        if not hwnd:
            return False
        return bool(user32.PostMessageW(hwnd, _WM_SHOW_EXISTING, 0, 0))
    except Exception:  # noqa: BLE001
        return False


def parse_hotkey(spec: str | None) -> tuple[int, int] | None:
    """'Ctrl+Shift+V' benzeri kısayol metnini Win32 (modifiers, vk) çiftine dönüştürür."""
    clean = str(spec or "").strip()
    if not clean or clean.lower() in ("none", "off", "kapali", "kapalı"):
        return None
    parts = [p.strip().upper() for p in clean.split("+") if p.strip()]
    if not parts:
        return None

    mods = 0
    key_tok: str | None = None
    mod_map = {
        "CTRL": _MOD_CONTROL,
        "CONTROL": _MOD_CONTROL,
        "SHIFT": _MOD_SHIFT,
        "ALT": _MOD_ALT,
        "WIN": _MOD_WIN,
        "SUPER": _MOD_WIN,
    }
    for i, tok in enumerate(parts):
        if i < len(parts) - 1 or tok in mod_map:
            if tok in mod_map:
                mods |= mod_map[tok]
            elif i == len(parts) - 1:
                key_tok = tok
            else:
                return None
        else:
            key_tok = tok

    if not key_tok:
        return None

    vk: int | None = None
    if len(key_tok) == 1 and (("A" <= key_tok <= "Z") or ("0" <= key_tok <= "9")):
        vk = ord(key_tok)
    elif key_tok == "SPACE":
        vk = 0x20
    elif key_tok.startswith("F") and key_tok[1:].isdigit():
        fn_num = int(key_tok[1:])
        if 1 <= fn_num <= 12:
            vk = 0x70 + fn_num - 1

    if vk is None:
        return None
    if not (0x70 <= vk <= 0x7B) and mods == 0:
        return None
    return mods | _MOD_NOREPEAT, vk


_RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_REG_VALUE = "VinceAssistant"


def build_autostart_command(
    *,
    minimized: bool = False,
    frozen: bool | None = None,
    executable: str | Path | None = None,
    root_dir: Path | None = None,
) -> str:
    """Windows açılışında Vince'i başlatacak komut satırını oluşturur."""
    import sys
    from vince.config import ROOT_DIR

    is_frozen = getattr(sys, "frozen", False) if frozen is None else bool(frozen)
    exe = Path(sys.executable if executable is None else executable)
    base_dir = ROOT_DIR if root_dir is None else Path(root_dir)
    if is_frozen:
        cmd = f'"{exe}"'
    else:
        pyw = exe.with_name("pythonw.exe")
        runner = pyw if pyw.exists() else exe
        cmd = f'"{runner}" "{base_dir / "run_app.py"}"'
    if minimized:
        cmd += " --minimized"
    return cmd


def get_windows_autostart(
    *,
    reg_path: str = _RUN_REG_PATH,
    value_name: str = _RUN_REG_VALUE,
) -> tuple[bool, bool]:
    """Windows Run anahtarından (autostart_enabled, start_minimized) durumunu okur."""
    if os.name != "nt":
        return (False, False)
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, value_name)
        text = str(val or "")
        return (bool(text.strip()), "--minimized" in text or "--mini" in text)
    except FileNotFoundError:
        return (False, False)
    except OSError:
        return (False, False)


def set_windows_autostart(
    enabled: bool,
    *,
    minimized: bool = False,
    reg_path: str = _RUN_REG_PATH,
    value_name: str = _RUN_REG_VALUE,
    command: str | None = None,
) -> tuple[bool, str]:
    """Windows oturum açılışında otomatik başlatma kaydını ekler veya kaldırır."""
    if os.name != "nt":
        return (False, "Otomatik başlatma yalnızca Windows'ta desteklenir.")
    try:
        import winreg

        if enabled:
            cmd = command or build_autostart_command(minimized=minimized)
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, value_name, 0, winreg.REG_SZ, cmd)
            return (True, cmd)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_SET_VALUE) as key:
            try:
                winreg.DeleteValue(key, value_name)
            except FileNotFoundError:
                pass
        return (True, "")
    except Exception as exc:  # noqa: BLE001
        logger.warning("Autostart Registry hatası: %s", exc)
        return (False, str(exc))


class SystemTray:
    """VINCE penceresini arka planda yaşatan hafif Windows sistem tepsisi ikonu."""

    def __init__(
        self,
        icon_path: Path,
        on_show: Callable[[], None],
        on_toggle_run: Callable[[], None],
        on_wake_sleep: Callable[[], None],
        on_toggle_mute: Callable[[], None],
        on_exit: Callable[[], None],
        get_status: Callable[[], tuple[str, bool]],
        tooltip: str = "VINCE",
        class_name: str = _TRAY_CLASS_NAME,
        on_hotkey: Callable[[], None] | None = None,
        hotkey: str | None = None,
    ) -> None:
        self._icon_path = Path(icon_path)
        self._on_show = on_show
        self._on_toggle_run = on_toggle_run
        self._on_wake_sleep = on_wake_sleep
        self._on_toggle_mute = on_toggle_mute
        self._on_exit = on_exit
        self._get_status = get_status
        self._tooltip = tooltip[:127]
        self._class_name = class_name or _TRAY_CLASS_NAME
        self._on_hotkey = on_hotkey
        self._hotkey = str(hotkey or "").strip()

        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._started = threading.Event()
        self._hwnd: int | None = None
        self._hicon: int | None = None
        self._owns_icon = False
        self._taskbar_msg: int = 0
        self._wndproc_ref = None
        self._nid = None
        self._api: dict[str, object] = {}

    def start(self) -> None:
        if os.name != "nt":
            return
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._started.clear()
            self._thread = threading.Thread(target=self._run, name="vince-tray", daemon=True)
            self._thread.start()
        self._started.wait(timeout=2.0)

    def update_tooltip(self, tip: str) -> None:
        clean = (tip or "VINCE")[:127]
        with self._lock:
            self._tooltip = clean
            if not self._hwnd or not self._nid or "Shell_NotifyIconW" not in self._api:
                return
            try:
                import ctypes

                shell32 = self._api["shell32"]
                self._nid.uFlags = _NIF_TIP
                self._nid.szTip = clean
                shell32.Shell_NotifyIconW(_NIM_MODIFY, ctypes.byref(self._nid))
            except Exception:  # noqa: BLE001
                pass

    def notify(self, title: str, message: str) -> None:
        clean_msg = str(message or "").strip()[:255]
        if not clean_msg:
            return
        clean_title = (str(title or "VINCE").strip() or "VINCE")[:63]
        with self._lock:
            if not self._hwnd or not self._nid or "Shell_NotifyIconW" not in self._api:
                return
            try:
                import ctypes

                shell32 = self._api["shell32"]
                self._nid.uFlags = _NIF_INFO | _NIF_TIP
                self._nid.szInfoTitle = clean_title
                self._nid.szInfo = clean_msg
                self._nid.dwInfoFlags = _NIIF_INFO
                shell32.Shell_NotifyIconW(_NIM_MODIFY, ctypes.byref(self._nid))
            except Exception:  # noqa: BLE001
                pass

    def set_hotkey(self, spec: str | None) -> None:
        clean = str(spec or "").strip()
        with self._lock:
            self._hotkey = clean
            hwnd = self._hwnd
            user32 = self._api.get("user32")
        if hwnd and user32 is not None:
            try:
                user32.PostMessageW(hwnd, _WM_UPDATE_HOTKEY, 0, 0)
            except Exception:  # noqa: BLE001
                pass

    def stop(self) -> None:
        hwnd = None
        user32 = None
        with self._lock:
            hwnd = self._hwnd
            user32 = self._api.get("user32")
            t = self._thread
        if hwnd and user32 is not None:
            try:
                user32.PostMessageW(hwnd, _WM_CLOSE, 0, 0)
            except Exception:  # noqa: BLE001
                pass
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=1.5)

    def _dispatch(self, fn: Callable[[], None]) -> None:
        threading.Thread(target=fn, daemon=True).start()

    def _run(self) -> None:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        lresult_t = ctypes.c_ssize_t
        wparam_t = ctypes.c_size_t
        lparam_t = ctypes.c_ssize_t
        wndproc_t = ctypes.WINFUNCTYPE(lresult_t, wintypes.HWND, wintypes.UINT, wparam_t, lparam_t)

        class GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [
                ("style", wintypes.UINT),
                ("lpfnWndProc", wndproc_t),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
            ]

        class NOTIFYICONDATAW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("hWnd", wintypes.HWND),
                ("uID", wintypes.UINT),
                ("uFlags", wintypes.UINT),
                ("uCallbackMessage", wintypes.UINT),
                ("hIcon", wintypes.HICON),
                ("szTip", wintypes.WCHAR * 128),
                ("dwState", wintypes.DWORD),
                ("dwStateMask", wintypes.DWORD),
                ("szInfo", wintypes.WCHAR * 256),
                ("uVersion", wintypes.UINT),
                ("szInfoTitle", wintypes.WCHAR * 64),
                ("dwInfoFlags", wintypes.DWORD),
                ("guidItem", GUID),
                ("hBalloonIcon", wintypes.HICON),
            ]

        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE

        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wparam_t, lparam_t]
        user32.DefWindowProcW.restype = lresult_t
        user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
        user32.RegisterClassW.restype = wintypes.ATOM
        user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        user32.UnregisterClassW.restype = wintypes.BOOL
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            wintypes.HMENU,
            wintypes.HINSTANCE,
            wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.DestroyWindow.restype = wintypes.BOOL
        user32.LoadImageW.argtypes = [
            wintypes.HINSTANCE,
            wintypes.LPCWSTR,
            wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
        user32.LoadIconW.restype = wintypes.HICON
        user32.DestroyIcon.argtypes = [wintypes.HICON]
        user32.DestroyIcon.restype = wintypes.BOOL
        user32.CreatePopupMenu.argtypes = []
        user32.CreatePopupMenu.restype = wintypes.HMENU
        user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
        user32.AppendMenuW.restype = wintypes.BOOL
        user32.SetMenuDefaultItem.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT]
        user32.SetMenuDefaultItem.restype = wintypes.BOOL
        user32.TrackPopupMenu.argtypes = [
            wintypes.HMENU,
            wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            wintypes.LPVOID,
        ]
        user32.TrackPopupMenu.restype = wintypes.BOOL
        user32.DestroyMenu.argtypes = [wintypes.HMENU]
        user32.DestroyMenu.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        user32.GetCursorPos.restype = wintypes.BOOL
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wparam_t, lparam_t]
        user32.PostMessageW.restype = wintypes.BOOL
        user32.PostQuitMessage.argtypes = [ctypes.c_int]
        user32.PostQuitMessage.restype = None
        user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        user32.GetMessageW.restype = wintypes.BOOL
        user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.TranslateMessage.restype = wintypes.BOOL
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.restype = lresult_t
        user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
        user32.RegisterWindowMessageW.restype = wintypes.UINT
        user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        user32.RegisterHotKey.restype = wintypes.BOOL
        user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.UnregisterHotKey.restype = wintypes.BOOL

        shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
        shell32.Shell_NotifyIconW.restype = wintypes.BOOL

        self._api = {"user32": user32, "shell32": shell32, "Shell_NotifyIconW": True}
        self._taskbar_msg = int(user32.RegisterWindowMessageW("TaskbarCreated") or 0)
        hotkey_active = False

        def _apply_hotkey(hwnd: int) -> None:
            nonlocal hotkey_active
            if hotkey_active:
                user32.UnregisterHotKey(hwnd, _HOTKEY_ID)
                hotkey_active = False
            with self._lock:
                hk_spec = self._hotkey
            parsed = parse_hotkey(hk_spec)
            if parsed is None:
                return
            mods, vk = parsed
            if user32.RegisterHotKey(hwnd, _HOTKEY_ID, mods, vk):
                hotkey_active = True
                logger.info("⌨️ Global kısayol etkin: %s", hk_spec)
            else:
                logger.warning("Global kısayol (%s) başka bir uygulama tarafından kullanılıyor.", hk_spec)

        def _show_menu(hwnd: int) -> None:
            hmenu = user32.CreatePopupMenu()
            if not hmenu:
                return
            try:
                state, muted = self._get_status()
            except Exception:  # noqa: BLE001
                state, muted = "STOPPED", False

            running = state != "STOPPED"
            sleeping = state == "SLEEPING"

            user32.AppendMenuW(hmenu, _MF_STRING, _CMD_SHOW, "Vince'i Göster")
            user32.SetMenuDefaultItem(hmenu, _CMD_SHOW, 0)
            user32.AppendMenuW(hmenu, _MF_SEPARATOR, 0, None)
            user32.AppendMenuW(hmenu, _MF_STRING, _CMD_TOGGLE_RUN, "Durdur" if running else "Başlat")
            wake_flags = _MF_STRING if running else (_MF_STRING | _MF_GRAYED)
            with self._lock:
                hk_hint = f" ({self._hotkey})" if self._hotkey else ""
            wake_lbl = f"Uyandır{hk_hint}" if sleeping else "Uyut"
            user32.AppendMenuW(hmenu, wake_flags, _CMD_WAKE_SLEEP, wake_lbl)
            user32.AppendMenuW(hmenu, _MF_STRING, _CMD_MUTE, "Mikrofonu Aç" if muted else "Mikrofonu Kapat")
            user32.AppendMenuW(hmenu, _MF_SEPARATOR, 0, None)
            user32.AppendMenuW(hmenu, _MF_STRING, _CMD_EXIT, "Çıkış")

            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(hwnd)
            flags = _TPM_LEFTALIGN | _TPM_BOTTOMALIGN | _TPM_RIGHTBUTTON | _TPM_RETURNCMD | _TPM_NONOTIFY
            cmd = int(user32.TrackPopupMenu(hmenu, flags, pt.x, pt.y, 0, hwnd, None) or 0)
            user32.PostMessageW(hwnd, _WM_NULL, 0, 0)
            user32.DestroyMenu(hmenu)

            if cmd == _CMD_SHOW:
                self._dispatch(self._on_show)
            elif cmd == _CMD_TOGGLE_RUN:
                self._dispatch(self._on_toggle_run)
            elif cmd == _CMD_WAKE_SLEEP and running:
                self._dispatch(self._on_wake_sleep)
            elif cmd == _CMD_MUTE:
                self._dispatch(self._on_toggle_mute)
            elif cmd == _CMD_EXIT:
                self._dispatch(self._on_exit)

        def _wndproc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            if msg == _WM_SHOW_EXISTING:
                self._dispatch(self._on_show)
                return 0
            if msg == _WM_HOTKEY:
                if wparam == _HOTKEY_ID and self._on_hotkey is not None:
                    self._dispatch(self._on_hotkey)
                return 0
            if msg == _WM_UPDATE_HOTKEY:
                _apply_hotkey(hwnd)
                return 0
            if msg == _WM_TRAY:
                ev = lparam & 0xFFFF
                if ev in (_WM_LBUTTONUP, _WM_LBUTTONDBLCLK):
                    self._dispatch(self._on_show)
                elif ev in (_WM_RBUTTONUP, _WM_CONTEXTMENU):
                    _show_menu(hwnd)
                return 0
            if self._taskbar_msg and msg == self._taskbar_msg:
                if self._nid is not None:
                    self._nid.uFlags = _NIF_MESSAGE | _NIF_ICON | _NIF_TIP
                    shell32.Shell_NotifyIconW(_NIM_ADD, ctypes.byref(self._nid))
                return 0
            if msg == _WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            if msg == _WM_DESTROY:
                with self._lock:
                    nid = self._nid
                    hicon = self._hicon
                    owns = self._owns_icon
                    self._hwnd = None
                    self._nid = None
                    self._hicon = None
                if nid is not None:
                    shell32.Shell_NotifyIconW(_NIM_DELETE, ctypes.byref(nid))
                if hotkey_active:
                    user32.UnregisterHotKey(hwnd, _HOTKEY_ID)
                if hicon and owns:
                    user32.DestroyIcon(hicon)
                user32.PostQuitMessage(0)
                return 0
            return int(user32.DefWindowProcW(hwnd, msg, wparam, lparam))

        self._wndproc_ref = wndproc_t(_wndproc)
        hinst = kernel32.GetModuleHandleW(None)
        class_name = self._class_name

        wc = WNDCLASSW()
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = class_name
        user32.RegisterClassW(ctypes.byref(wc))

        try:
            hwnd = user32.CreateWindowExW(
                0, class_name, "VinceTray", 0, 0, 0, 0, 0, None, None, hinst, None
            )
            if not hwnd:
                logger.warning("Sistem tepsisi penceresi oluşturulamadı.")
                self._started.set()
                return

            hicon = None
            owns_icon = False
            if self._icon_path.exists():
                hicon = user32.LoadImageW(
                    None, str(self._icon_path), _IMAGE_ICON, 0, 0, _LR_LOADFROMFILE | _LR_DEFAULTSIZE
                )
                if hicon:
                    owns_icon = True
            if not hicon:
                hicon = user32.LoadIconW(None, _IDI_APPLICATION)

            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = hwnd
            nid.uID = 1
            nid.uFlags = _NIF_MESSAGE | _NIF_ICON | _NIF_TIP
            nid.uCallbackMessage = _WM_TRAY
            nid.hIcon = hicon
            nid.szTip = self._tooltip[:127]

            with self._lock:
                self._hwnd = hwnd
                self._hicon = hicon
                self._owns_icon = owns_icon
                self._nid = nid

            shell32.Shell_NotifyIconW(_NIM_ADD, ctypes.byref(nid))
            _apply_hotkey(hwnd)
            self._started.set()

            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            try:
                user32.UnregisterClassW(class_name, hinst)
            except Exception:  # noqa: BLE001
                pass
