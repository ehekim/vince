"""Vince — PyWebView (Edge WebView2) yerel masaüstü uygulaması."""
from __future__ import annotations

import asyncio
import ctypes
import ctypes.wintypes as wintypes
import json
import os
import subprocess
import threading
import time
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any

import webview
import yaml
from dotenv import load_dotenv

from vince.config import BUNDLE_DIR, DATA_DIR, ROOT_DIR, cfg, load_config
from vince.persona import HAFIZA_FILE, KARAKTER_FILE, append_memory, ensure_user_files
from vince.tools import desktop_agent, hardware, internet, pc, routines, wellness
from vince.tools import spotify as spp
from vince.tools.productivity import store
from vince.tools.registry import TOOLS_DEFINITIONS, set_confirm_handler
from vince.ui.tray import (
    SystemTray,
    acquire_single_instance,
    get_windows_autostart,
    notify_existing_instance,
    release_single_instance,
    set_windows_autostart,
)


def _read_env() -> dict[str, str]:
    p = ROOT_DIR / ".env"
    data: dict[str, str] = {}
    if not p.exists():
        return data
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        data[k.strip()] = v.strip()
    return data


def _get_system_scale() -> float:
    if os.name != "nt":
        return 1.0
    try:
        sc = float(ctypes.windll.user32.GetDpiForSystem()) / 96.0
        return sc if sc > 0 else 1.0
    except Exception:  # noqa: BLE001
        return 1.0


def compute_mini_rect(
    work_area: tuple[int, int, int, int],
    logical_size: int = 168,
    scale: float = 1.0,
    margin_logical: int = 18,
) -> tuple[int, int, int, int]:
    """Windows çalışma alanı (left, top, width, height) için sağ-alt mini kare koordinatlarını hesaplar."""
    left, top, width, height = (int(v) for v in work_area)
    sc = float(scale) if scale and float(scale) > 0 else 1.0
    sz = max(120, min(260, int(logical_size or 168)))
    phys_sz = max(120, int(round(sz * sc)))
    margin = max(0, int(round(int(margin_logical) * sc)))
    right = left + width
    bottom = top + height
    phys_x = max(left, right - phys_sz - margin)
    phys_y = max(top, bottom - phys_sz - margin)
    return (phys_x, phys_y, phys_sz, phys_sz)


def _set_window_pos_topmost(hwnd: int, x: int, y: int, w: int, h: int) -> bool:
    if os.name != "nt" or not hwnd:
        return False
    user32 = ctypes.windll.user32
    fn = user32.SetWindowPos
    fn.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    fn.restype = wintypes.BOOL
    # HWND_TOPMOST = -1, SWP_NOACTIVATE = 0x0010, SWP_SHOWWINDOW = 0x0040
    return bool(fn(wintypes.HWND(hwnd), wintypes.HWND(-1), int(x), int(y), int(w), int(h), 0x0010 | 0x0040))


class VinceBridge:
    def __init__(self) -> None:
        self._window: webview.Window | None = None
        self._mini_window: webview.Window | None = None
        self._mini_visible = False
        self._mini_lock = threading.Lock()
        self._tray: SystemTray | None = None
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_ev: asyncio.Event | None = None
        self._wake_ev: asyncio.Event | None = None
        self._sleep_ev: asyncio.Event | None = None
        self._mute_flag: list[bool] = [False]
        self._state = "STOPPED"
        self._quitting = False
        self._text_q: asyncio.Queue[str] | None = None
        self._mode_q: asyncio.Queue[str] | None = None
        self._mic_test_lock = threading.Lock()
        self._mic_test_stream: Any = None
        self._mic_test_rms = 0.0
        self._mic_test_peak = 0.0
        self._mic_test_detector: Any = None
        self._mic_test_gesture = ""
        self._mic_test_gesture_until = 0.0
        self._mode = "normal"
        self._snap_info = ""
        self._confirm_lock = threading.Lock()
        self._confirm_seq = 0
        self._pending_confirms: dict[str, dict[str, Any]] = {}
        self._last_hotkey_ts = 0.0

    def bind(self, window: webview.Window) -> None:
        self._window = window

    def bind_mini(self, mini_window: webview.Window) -> None:
        self._mini_window = mini_window

    def bind_tray(self, tray: SystemTray) -> None:
        self._tray = tray

    @staticmethod
    def _tray_tooltip(state: str) -> str:
        return {
            "SLEEPING": "VINCE — Uyku Modu",
            "AWAKE": "VINCE — Dinliyor",
            "SPEAKING": "VINCE — Konuşuyor",
            "STOPPED": "VINCE — Durduruldu",
        }.get(state, "VINCE")

    def _tray_status(self) -> tuple[str, bool]:
        return self._state, bool(self._mute_flag[0])

    def _push(self, kind: str, text: str) -> None:
        if kind == "state":
            self._state = text
            if text in ("SLEEPING", "STOPPED"):
                self._mode = "normal"
                self._snap_info = ""
            if self._tray is not None:
                try:
                    self._tray.update_tooltip(self._tray_tooltip(text))
                except Exception:  # noqa: BLE001
                    pass
        elif kind == "mode":
            self._mode = text or "normal"
            if self._mode != "work":
                self._snap_info = ""
        elif kind == "snap":
            self._snap_info = text
        elif kind == "alarm":
            if self._tray is not None:
                try:
                    self._tray.notify("VINCE — Hatırlatıcı", text)
                except Exception:  # noqa: BLE001
                    pass
            return
        elif kind == "alert":
            if self._tray is not None:
                try:
                    payload = json.loads(text)
                    self._tray.notify(
                        str(payload.get("title") or "VINCE"),
                        str(payload.get("message") or ""),
                    )
                except Exception:  # noqa: BLE001
                    pass
            return
        if kind in ("user", "bot", "tool", "error"):
            try:
                store.add_message(kind, text)
            except Exception:  # noqa: BLE001
                pass
        if kind in ("state", "mode", "mute"):
            self._push_mini(kind, text)
        win = self._window
        if self._quitting or win is None:
            return
        try:
            js = f"window.onVinceEvent({json.dumps(kind)}, {json.dumps(text)})"
            win.evaluate_js(js)
        except Exception:  # noqa: BLE001
            pass

    def _push_mini(self, kind: str, text: str) -> None:
        mini = self._mini_window
        if mini is None or self._quitting:
            return
        if not self._mini_visible and kind != "theme":
            return
        try:
            js = f"window.onVinceEvent({json.dumps(kind)}, {json.dumps(text)})"
            mini.evaluate_js(js)
        except Exception:  # noqa: BLE001
            pass

    def _configure_mini_native(self) -> None:
        if os.name != "nt" or self._mini_window is None:
            return
        native = getattr(self._mini_window, "native", None)
        if native is None:
            return
        try:
            if hasattr(native, "InvokeRequired") and native.InvokeRequired:
                from System import Func, Object

                def _cfg_ui():
                    if getattr(native, "ShowInTaskbar", False):
                        native.ShowInTaskbar = False
                    if not getattr(native, "TopMost", False):
                        native.TopMost = True
                    return None

                native.Invoke(Func[Object](_cfg_ui))
            else:
                if getattr(native, "ShowInTaskbar", False):
                    native.ShowInTaskbar = False
                if not getattr(native, "TopMost", False):
                    native.TopMost = True
        except Exception:  # noqa: BLE001
            pass
        try:
            hwnd = int(native.Handle.ToInt64())
            if hwnd:
                user32 = ctypes.windll.user32
                ex_style = int(user32.GetWindowLongW(wintypes.HWND(hwnd), -20))  # GWL_EXSTYLE
                user32.SetWindowLongW(wintypes.HWND(hwnd), -20, ex_style | 0x00000080)  # WS_EX_TOOLWINDOW
        except Exception:  # noqa: BLE001
            pass

    def _position_mini_bottom_right(self) -> None:
        if os.name != "nt" or self._mini_window is None:
            return
        native = getattr(self._mini_window, "native", None)
        if native is None:
            return
        try:
            hwnd = int(native.Handle.ToInt64())
            if not hwnd:
                return
            user32 = ctypes.windll.user32
            try:
                scale = float(user32.GetDpiForWindow(wintypes.HWND(hwnd))) / 96.0
                if scale <= 0:
                    scale = 1.0
            except Exception:  # noqa: BLE001
                scale = 1.0
            mini_sz = max(120, min(260, int(cfg("ui", "mini_widget_size", default=168) or 168)))
            phys_x, phys_y, phys_sz, _ = compute_mini_rect(
                desktop_agent._get_work_area(), logical_size=mini_sz, scale=scale, margin_logical=18
            )
            _set_window_pos_topmost(hwnd, phys_x, phys_y, phys_sz, phys_sz)
        except Exception:  # noqa: BLE001
            pass

    def _ensure_mini_positioned(self) -> None:
        if self._quitting or not self._mini_visible or self._mini_window is None:
            return
        self._position_mini_bottom_right()

    def enter_mini_mode(self) -> None:
        if self._quitting or self._mini_window is None:
            return
        if not bool(cfg("ui", "mini_widget_on_minimize", default=True)):
            return
        with self._mini_lock:
            self._mini_visible = True
            try:
                self._configure_mini_native()
                self._mini_window.show()
                self._position_mini_bottom_right()
            except Exception:  # noqa: BLE001
                return
        t = threading.Timer(0.12, self._ensure_mini_positioned)
        t.daemon = True
        t.start()
        theme = cfg("ui", "theme", default=None)
        if theme in ("dark", "light"):
            self._push_mini("theme", theme)
        self._push_mini("state", self._state)
        self._push_mini("mode", self._mode)
        self._push_mini("mute", "1" if self._mute_flag[0] else "0")

    def exit_mini_mode(self) -> None:
        with self._mini_lock:
            self._mini_visible = False
            if self._mini_window is None:
                return
            try:
                self._mini_window.hide()
            except Exception:  # noqa: BLE001
                pass

    def restore_from_mini(self) -> dict[str, Any]:
        self.exit_mini_mode()
        self.show_window()
        return {"ok": True}

    def get_mini_snapshot(self) -> dict[str, Any]:
        return {
            "state": self._state,
            "mode": self._mode,
            "muted": bool(self._mute_flag[0]),
            "theme": cfg("ui", "theme", default=None),
        }

    def mini_wake_or_start(self) -> dict[str, Any]:
        if self._state == "STOPPED":
            self.start_vince(force_wake=True)
            return {"ok": True, "action": "start"}
        if self._state == "SLEEPING":
            if self._loop and self._wake_ev:
                try:
                    self._loop.call_soon_threadsafe(self._wake_ev.set)
                    return {"ok": True, "action": "wake"}
                except Exception:  # noqa: BLE001
                    pass
            return {"ok": False, "message": "Uyandırma sinyali gönderilemedi."}
        if self._state in ("AWAKE", "SPEAKING") and self._loop and self._sleep_ev:
            try:
                self._loop.call_soon_threadsafe(self._sleep_ev.set)
                return {"ok": True, "action": "sleep"}
            except Exception:  # noqa: BLE001
                pass
        return {"ok": False, "message": "Oturum hazır değil."}

    def set_work_mode(self, enabled: bool) -> dict[str, Any]:
        target = "work" if bool(enabled) else "normal"
        if self._loop and self._mode_q is not None and self._thread and self._thread.is_alive():
            try:
                self._loop.call_soon_threadsafe(self._mode_q.put_nowait, target)
                return {"ok": True, "mode": target}
            except Exception:  # noqa: BLE001
                pass
        if target == "work":
            env = _read_env()
            gkey = env.get("GEMINI_API_KEY", "").replace("your_gemini_api_key_here", "").strip()
            if gkey:
                self.start_vince(initial_mode="work")
                return {"ok": True, "mode": "work"}
        return {"ok": False, "message": "Canlı oturum aktif değil."}

    def show_window(self) -> None:
        self.exit_mini_mode()
        if self._window is None:
            return
        try:
            self._window.show()
            self._window.restore()
            native = getattr(self._window, "native", None)
            if os.name == "nt" and native is not None:
                try:
                    desktop_agent.focus_window_handle(int(native.Handle.ToInt64()))
                except Exception:  # noqa: BLE001
                    pass
        except Exception:  # noqa: BLE001
            pass

    def toggle_run(self) -> None:
        if self._state == "STOPPED":
            self.start_vince()
        else:
            self.stop_vince()

    def toggle_mute_from_tray(self) -> None:
        self._mute_flag[0] = not self._mute_flag[0]
        self._push("mute", "1" if self._mute_flag[0] else "0")

    def quit_app(self) -> None:
        self._quitting = True
        self._mini_visible = False
        mini = self._mini_window
        win = self._window
        self._mini_window = None
        self._window = None
        self._cancel_all_confirms()
        self.stop_mic_test()
        self.stop_vince(wait=True, timeout=1.5)
        if self._tray is not None:
            try:
                self._tray.stop()
            except Exception:  # noqa: BLE001
                pass
        try:
            hardware.robot.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            internet.close_http_client()
        except Exception:  # noqa: BLE001
            pass
        if mini is not None:
            try:
                mini.destroy()
            except Exception:  # noqa: BLE001
                pass
        if win is not None:
            try:
                win.destroy()
            except Exception:  # noqa: BLE001
                pass

    def send_text_command(self, text: str) -> dict[str, Any]:
        clean = str(text or "").strip()
        if not clean:
            return {"ok": False, "message": "Komut boş."}
        self._push("user", clean)
        if self._loop and self._text_q is not None and self._thread and self._thread.is_alive():
            try:
                self._loop.call_soon_threadsafe(self._text_q.put_nowait, clean)
                return {"ok": True}
            except Exception:  # noqa: BLE001
                pass
        self.start_vince(initial_text=clean)
        return {"ok": True}

    def on_global_hotkey(self) -> None:
        now = time.monotonic()
        if (now - self._last_hotkey_ts) < 0.35:
            return
        self._last_hotkey_ts = now
        hk = str(cfg("ui", "hotkey", default="Ctrl+Shift+V") or "").strip() or "Kısayol"
        if self._state == "STOPPED":
            if self._mute_flag[0]:
                self._mute_flag[0] = False
                self._push("mute", "0")
            self._push("info", f"[KISAYOL] Vince başlatılıyor ({hk})…")
            self.start_vince(force_wake=True)
            return
        if self._state == "SLEEPING":
            if self._mute_flag[0]:
                self._mute_flag[0] = False
                self._push("mute", "0")
            if self._loop and self._wake_ev:
                self._loop.call_soon_threadsafe(self._wake_ev.set)
                self._push("info", f"[KISAYOL] Uyandırıldı ({hk}).")
            return
        if self._mute_flag[0]:
            self._mute_flag[0] = False
            self._push("mute", "0")
            self._push("info", f"[KISAYOL] Mikrofon açıldı ({hk}).")
            return
        if self._loop and self._sleep_ev:
            self._loop.call_soon_threadsafe(self._sleep_ev.set)
            self._push("info", f"[KISAYOL] Uyku moduna geçiliyor ({hk}).")

    def request_tool_confirm(self, tool_name: str, summary: str, args: dict[str, Any], timeout_s: float = 5.0) -> bool:
        if self._quitting or self._window is None:
            return False
        ev = threading.Event()
        with self._confirm_lock:
            self._confirm_seq += 1
            cid = f"c{self._confirm_seq}"
            entry = {"event": ev, "approved": True}
            self._pending_confirms[cid] = entry
        payload = json.dumps({
            "id": cid,
            "tool": tool_name,
            "summary": summary,
            "timeout": max(1.0, float(timeout_s)),
        })
        self._push("confirm_req", payload)
        ev.wait(timeout=max(0.5, float(timeout_s)))
        with self._confirm_lock:
            done = self._pending_confirms.pop(cid, entry)
        self._push("confirm_done", cid)
        return bool(done["approved"]) and not self._quitting

    def resolve_confirm(self, cid: str, approved: bool) -> dict[str, Any]:
        with self._confirm_lock:
            entry = self._pending_confirms.get(str(cid))
            if entry is not None:
                entry["approved"] = bool(approved)
                entry["event"].set()
                return {"ok": True}
        return {"ok": False}

    def _cancel_all_confirms(self) -> None:
        with self._confirm_lock:
            items = list(self._pending_confirms.items())
        for cid, entry in items:
            entry["approved"] = False
            entry["event"].set()
            self._push("confirm_done", cid)

    def open_url(self, url: str) -> None:
        webbrowser.open(url)

    def open_user_file(self, which: str) -> None:
        ensure_user_files()
        target = KARAKTER_FILE if which == "karakter" else HAFIZA_FILE
        if os.name == "nt":
            subprocess.Popen(["notepad.exe", str(target)])
        else:
            webbrowser.open(target.as_uri())

    def get_user_file(self, which: str) -> dict[str, Any]:
        ensure_user_files()
        key = "karakter" if which == "karakter" else "hafiza"
        target = KARAKTER_FILE if key == "karakter" else HAFIZA_FILE
        return {"ok": True, "which": key, "content": target.read_text(encoding="utf-8")}

    def save_user_file(self, which: str, content: str) -> dict[str, Any]:
        ensure_user_files()
        key = "karakter" if which == "karakter" else "hafiza"
        target = KARAKTER_FILE if key == "karakter" else HAFIZA_FILE
        target.write_text(str(content or ""), encoding="utf-8")
        return {"ok": True, "which": key}

    def append_memory_note(self, note: str) -> dict[str, Any]:
        msg = append_memory(str(note or ""))
        return {"ok": True, "message": msg, "content": HAFIZA_FILE.read_text(encoding="utf-8")}

    def get_todos(self) -> dict[str, Any]:
        items = store.list_todos(only_pending=False)
        pending = sum(1 for it in items if not it.get("completed"))
        return {"ok": True, "items": items, "pending": pending}

    def add_todo_item(self, text: str) -> dict[str, Any]:
        clean = str(text or "").strip()
        if not clean:
            return {"ok": False, "message": "Görev metni boş olamaz."}
        tid = store.add_todo(clean)
        return {"id": tid, **self.get_todos()}

    def toggle_todo_item(self, todo_id: int, completed: bool) -> dict[str, Any]:
        store.set_todo_completed(int(todo_id), bool(completed))
        return self.get_todos()

    def delete_todo_item(self, todo_id: int) -> dict[str, Any]:
        store.remove_todo(int(todo_id))
        return self.get_todos()

    def clear_completed_todos(self) -> dict[str, Any]:
        removed = store.clear_completed()
        return {"removed": removed, **self.get_todos()}

    def get_chat_history(self, limit: int = 80, query: str = "") -> dict[str, Any]:
        try:
            items = store.list_messages(limit=int(limit or 80), query=str(query or ""))
            return {"ok": True, "items": items}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "items": [], "message": str(e)}

    def clear_chat_history(self) -> dict[str, Any]:
        try:
            removed = store.clear_messages()
            return {"ok": True, "removed": removed}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "message": str(e)}

    def export_chat_history(self) -> dict[str, Any]:
        try:
            md = store.export_messages_markdown(limit=500)
            desk = Path.home() / "Desktop"
            out_dir = desk if desk.is_dir() else (DATA_DIR / "exports")
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / f"Vince_Sohbet_{datetime.now():%Y%m%d_%H%M%S}.md"
            out_path.write_text(md, encoding="utf-8")
            return {"ok": True, "path": str(out_path), "message": f"Dışa aktarıldı: {out_path.name}"}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "message": f"Dışa aktarılamadı: {e}"}

    def get_routines(self) -> list[dict[str, str]]:
        try:
            return routines.list_routines()
        except Exception:  # noqa: BLE001
            return []

    def run_routine_action(self, name: str) -> dict[str, Any]:
        def _worker() -> None:
            res = routines.run_routine(str(name or ""))
            self._push("tool", f"rutin[{name}]: {res}")

        threading.Thread(target=_worker, daemon=True).start()
        return {"ok": True, "message": f"{name} rutini başlatıldı."}

    def arrange_workspace(self, layout: str = "work") -> dict[str, Any]:
        from vince.tools import desktop_agent

        res = desktop_agent.arrange_windows(layout=str(layout or "work"))
        self._push("tool", f"arrange_windows: {res}")
        return {"ok": True, "message": res}

    def get_stats(self) -> dict[str, Any]:
        todos = 0
        try:
            todos = len(store.list_todos(only_pending=True))
        except Exception:  # noqa: BLE001
            pass
        sys_str = pc.get_system_info()
        from vince.audio.wakeword import get_wakeword_phrases

        return {
            "tools": len(TOOLS_DEFINITIONS),
            "todos": todos,
            "sys": sys_str,
            "state": self._state,
            "muted": self._mute_flag[0],
            "voice": str(cfg("gemini", "voice", default="Puck")),
            "wake_phrases": get_wakeword_phrases(),
            "hotkey": str(cfg("ui", "hotkey", default="Ctrl+Shift+V") or "").strip(),
            "robot": hardware.robot.status(),
            "mode": self._mode,
            "snap_info": self._snap_info,
            "gestures_enabled": bool(cfg("gestures", "enabled", default=True)),
            "snap_apps": [
                str(a).strip().upper()
                for a in (cfg("gestures", "snap_apps", default=["spotify", "antigravity", "firefox"]) or [])
                if str(a).strip()
            ],
            "focus": wellness.monitor.status_dict(),
        }

    def get_levels(self) -> dict[str, Any]:
        from vince.audio import levels
        snap = levels.snapshot()
        snap["state"] = self._state
        return snap

    def get_spotify_status(self, force: bool = False) -> dict[str, Any]:
        try:
            return spp.get_playback_status(force=bool(force))
        except Exception as e:  # noqa: BLE001
            return {"playing": False, "track": "", "artist": "", "source": "none", "configured": False, "error": str(e)}

    def get_audio_devices(self) -> dict[str, list[str]]:
        from vince.audio.capture import list_audio_devices

        return list_audio_devices()

    def list_serial_ports(self) -> list[dict[str, str]]:
        return hardware.list_serial_ports()

    def get_robot_status(self) -> dict[str, Any]:
        return hardware.robot.status()

    def reconnect_robot(self) -> dict[str, Any]:
        return hardware.robot.reconnect()

    def start_mic_test(self, input_device: str | None = None, sensitivity: float | None = None) -> dict[str, Any]:
        self.stop_mic_test()
        try:
            import numpy as np
            import sounddevice as sd

            from vince.audio.capture import resolve_audio_device
            from vince.audio.gestures import GestureDetector

            rate = int(cfg("audio", "sample_rate", default=16000))
            dev_id = resolve_audio_device(input_device, "input")
            try:
                sens = float(sensitivity if sensitivity is not None else cfg("gestures", "sensitivity", default=0.60))
            except (TypeError, ValueError):
                sens = 0.60
            detector = GestureDetector(
                sample_rate=rate,
                sensitivity=sens,
                clap_min_gap_s=float(cfg("gestures", "clap_min_gap_s", default=0.14)),
                clap_max_gap_s=float(cfg("gestures", "clap_max_gap_s", default=0.75)),
                snap_cooldown_s=float(cfg("gestures", "snap_cooldown_s", default=0.65)),
            )

            with self._mic_test_lock:
                self._mic_test_detector = detector
                self._mic_test_gesture = ""
                self._mic_test_gesture_until = 0.0

            def _cb(indata, frames, time_info, status) -> None:
                mono = indata[:, 0]
                rms = float(np.sqrt(np.mean(mono * mono)))
                peak = float(np.max(np.abs(mono))) if len(mono) else 0.0
                self._mic_test_rms = rms
                self._mic_test_peak = max(peak, self._mic_test_peak * 0.88)
                det = self._mic_test_detector
                if det is not None:
                    clap_res = det.detect_clap(mono)
                    snap_res = det.feed_snap(mono)
                    ev = (
                        "double_clap"
                        if clap_res == "double_clap"
                        else ("snap" if snap_res else ("clap" if clap_res == "clap" else ""))
                    )
                    if ev:
                        now_t = time.monotonic()
                        cur = self._mic_test_gesture if now_t < self._mic_test_gesture_until else ""
                        if not (ev == "clap" and cur in ("double_clap", "snap")):
                            self._mic_test_gesture = ev
                            self._mic_test_gesture_until = now_t + 1.6

            try:
                stream = sd.InputStream(
                    samplerate=rate, blocksize=512, device=dev_id, channels=1, dtype="float32", callback=_cb
                )
                stream.start()
            except Exception:
                if dev_id is None:
                    raise
                stream = sd.InputStream(
                    samplerate=rate, blocksize=512, device=None, channels=1, dtype="float32", callback=_cb
                )
                stream.start()

            with self._mic_test_lock:
                self._mic_test_stream = stream
                self._mic_test_rms = 0.0
                self._mic_test_peak = 0.0
            return {"ok": True}
        except Exception as e:  # noqa: BLE001
            self.stop_mic_test()
            return {"ok": False, "message": str(e)}

    def get_mic_test_level(self, sensitivity: float | None = None) -> dict[str, Any]:
        with self._mic_test_lock:
            active = self._mic_test_stream is not None
            det = self._mic_test_detector
        if active and det is not None and sensitivity is not None:
            try:
                det.set_sensitivity(float(sensitivity))
            except (TypeError, ValueError):
                pass
        gesture = self._mic_test_gesture if (active and time.monotonic() < self._mic_test_gesture_until) else ""
        return {
            "active": active,
            "rms": round(float(self._mic_test_rms), 4) if active else 0.0,
            "peak": round(float(self._mic_test_peak), 4) if active else 0.0,
            "gesture": gesture,
        }

    def stop_mic_test(self) -> dict[str, Any]:
        with self._mic_test_lock:
            stream = self._mic_test_stream
            self._mic_test_stream = None
            self._mic_test_rms = 0.0
            self._mic_test_peak = 0.0
            self._mic_test_detector = None
            self._mic_test_gesture = ""
            self._mic_test_gesture_until = 0.0
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True}

    def test_wake_word(
        self,
        input_device: str | None = None,
        primary: str = "vince",
        variants: str = "",
        duration_s: float = 2.8,
    ) -> dict[str, Any]:
        self.stop_mic_test()
        try:
            import numpy as np
            import sounddevice as sd

            from vince.audio.capture import resolve_audio_device
            from vince.audio.stt import STT
            from vince.audio.wakeword import DEFAULT_WAKE_WORD, WakeWordDetector, parse_wake_variants

            rate = int(cfg("audio", "sample_rate", default=16000))
            secs = max(1.5, min(4.0, float(duration_s or 2.8)))
            frames = int(rate * secs)
            dev_id = resolve_audio_device(input_device, "input")
            try:
                rec = sd.rec(frames, samplerate=rate, channels=1, dtype="float32", device=dev_id)
                sd.wait()
            except Exception:
                if dev_id is None:
                    raise
                rec = sd.rec(frames, samplerate=rate, channels=1, dtype="float32", device=None)
                sd.wait()

            samples = rec[:, 0]
            rms = float(np.sqrt(np.mean(samples * samples)))
            if rms < 0.004:
                return {
                    "ok": True,
                    "matched": False,
                    "heard": "",
                    "rms": round(rms, 4),
                    "message": "Ses çok düşük veya algılanamadı — mikrofon seçimi ve ses seviyesini kontrol et.",
                }

            pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16).tobytes()
            heard = STT().transcribe(pcm).strip()
            if not heard:
                return {
                    "ok": True,
                    "matched": False,
                    "heard": "",
                    "rms": round(rms, 4),
                    "message": "Konuşma net çözülemedi, tekrar dene.",
                }

            prim = str(primary or DEFAULT_WAKE_WORD).strip() or DEFAULT_WAKE_WORD
            vars_list = parse_wake_variants(variants, primary=prim)
            matched, rest = WakeWordDetector(vars_list).check(heard)
            return {
                "ok": True,
                "matched": bool(matched),
                "heard": heard,
                "rest": rest,
                "rms": round(rms, 4),
            }
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "matched": False, "heard": "", "rms": 0.0, "message": str(e)}

    def spotify_action(self, action: str, volume: int | None = None) -> dict[str, Any]:
        try:
            res = pc.spotify_control(action, volume=volume)
            spp.invalidate_playback_cache()
            return {"ok": True, "message": res}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "message": str(e)}

    def toggle_mute(self) -> dict[str, Any]:
        self._mute_flag[0] = not self._mute_flag[0]
        self._push_mini("mute", "1" if self._mute_flag[0] else "0")
        return {"muted": self._mute_flag[0]}

    def set_theme(self, theme: str) -> dict[str, Any]:
        val = str(theme or "").strip().lower()
        if val not in ("dark", "light"):
            return {"ok": False}
        cfg_path = ROOT_DIR / "config.yaml"
        conf = load_config(reload=True)
        conf.setdefault("ui", {})["theme"] = val
        cfg_path.write_text(yaml.safe_dump(conf, allow_unicode=True, sort_keys=False), encoding="utf-8")
        load_config(reload=True)
        self._push_mini("theme", val)
        return {"ok": True, "theme": val}

    def get_settings(self) -> dict[str, Any]:
        env = _read_env()
        gkey = env.get("GEMINI_API_KEY", "").replace("your_gemini_api_key_here", "")
        from vince.tools.spotify import is_configured as sp_ok

        from vince.audio.wakeword import get_wakeword_config

        primary, variants, _ = get_wakeword_config()
        vad_thresh = float(cfg("vad", "threshold", default=0.015))
        if vad_thresh > 0.2:
            vad_thresh = 0.015
        reg_auto, reg_min = get_windows_autostart()
        snap_list = cfg("gestures", "snap_apps", default=["spotify", "antigravity", "firefox"]) or []
        snap_apps_str = ", ".join(str(a).strip() for a in snap_list if str(a).strip())
        return {
            "gemini_key": gkey,
            "spotify_id": env.get("SPOTIFY_CLIENT_ID", ""),
            "spotify_connected": sp_ok(),
            "evren_key": env.get("EVREN_API_KEY", "").replace("your_evren_api_key_here", ""),
            "has_gemini": bool(gkey.strip()),
            "voice": str(cfg("gemini", "voice", default="Puck")),
            "work_voice": str(cfg("gestures", "work_voice", default="Fenrir") or "Fenrir").strip(),
            "snap_apps_str": snap_apps_str,
            "wake_primary": primary,
            "wake_variants": ", ".join(variants),
            "sleep_enabled": bool(cfg("gemini", "sleep_mode", "enabled", default=True)),
            "barge_in": bool(cfg("gemini", "barge_in", default=False)),
            "camera_enabled": bool(cfg("camera", "enabled", default=False)),
            "minimize_to_tray": bool(cfg("ui", "minimize_to_tray", default=True)),
            "mini_widget_on_minimize": bool(cfg("ui", "mini_widget_on_minimize", default=True)),
            "autostart": bool(reg_auto or cfg("ui", "autostart", default=False)),
            "start_minimized": bool(reg_min if reg_auto else cfg("ui", "start_minimized", default=False)),
            "confirm_critical_tools": bool(cfg("safety", "confirm_critical_tools", default=True)),
            "hotkey": str(cfg("ui", "hotkey", default="Ctrl+Shift+V") or "").strip(),
            "wellness_enabled": bool(cfg("wellness", "enabled", default=True)),
            "break_interval_min": int(cfg("wellness", "break_interval_min", default=50) or 50),
            "vad_threshold": round(vad_thresh, 3),
            "sfx_enabled": bool(cfg("audio", "sfx_enabled", default=True)),
            "gestures_enabled": bool(cfg("gestures", "enabled", default=True)),
            "gesture_sensitivity": round(float(cfg("gestures", "sensitivity", default=0.60)), 2),
            "input_device": cfg("audio", "input_device", default=None),
            "output_device": cfg("audio", "output_device", default=None),
            "robot_mode": str(cfg("robot", "mode", default="mock")).lower(),
            "robot_port": str(cfg("robot", "port", default="COM3")),
            "robot_baud": int(cfg("robot", "baud", default=115200)),
            "audio_devices": self.get_audio_devices(),
            "serial_ports": self.list_serial_ports(),
            "robot_status": self.get_robot_status(),
            "theme": cfg("ui", "theme", default=None),
        }

    def spotify_login(self, client_id: str) -> dict[str, Any]:
        os.environ["SPOTIFY_CLIENT_ID"] = client_id.strip()
        try:
            from vince.tools.spotify import login_interactive
            login_interactive()
            return {"ok": True, "message": "Spotify bağlantısı tamam."}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "message": f"Spotify hatası: {e}"}

    def save_and_start(self, data: dict[str, Any]) -> dict[str, Any]:
        self.stop_mic_test()
        env = _read_env()
        env["GEMINI_API_KEY"] = str(data.get("gemini_key", "")).strip()
        env["SPOTIFY_CLIENT_ID"] = str(data.get("spotify_id", "")).strip()
        env["EVREN_API_KEY"] = str(data.get("evren_key", "")).strip()

        env_path = ROOT_DIR / ".env"
        env_path.write_text(
            "# Vince API Anahtarları\n" + "\n".join(f"{k}={v}" for k, v in env.items()) + "\n",
            encoding="utf-8",
        )
        load_dotenv(env_path, override=True)

        cfg_path = ROOT_DIR / "config.yaml"
        from vince.audio.wakeword import (
            DEFAULT_EXTRA_PHRASES,
            DEFAULT_WAKE_WORD,
            normalize_tr,
            parse_wake_variants,
        )

        conf = load_config(reload=True)
        conf.setdefault("gemini", {})["voice"] = str(data.get("voice", "Puck"))
        conf["gemini"]["barge_in"] = bool(data.get("barge_in", False))
        conf["gemini"].setdefault("sleep_mode", {})["enabled"] = bool(data.get("sleep_enabled", True))
        conf.setdefault("camera", {})["enabled"] = bool(data.get("camera_enabled", False))
        conf.setdefault("audio", {})["input_device"] = str(data.get("input_device") or "").strip() or None
        conf["audio"]["output_device"] = str(data.get("output_device") or "").strip() or None
        conf["audio"]["sfx_enabled"] = bool(data.get("sfx_enabled", True))

        try:
            vad_val = float(data.get("vad_threshold") or 0.015)
        except (TypeError, ValueError):
            vad_val = 0.015
        conf.setdefault("vad", {})["threshold"] = round(max(0.005, min(0.10, vad_val)), 3)

        try:
            gest_sens = float(data.get("gesture_sensitivity") or 0.60)
        except (TypeError, ValueError):
            gest_sens = 0.60
        conf.setdefault("gestures", {})["enabled"] = bool(data.get("gestures_enabled", True))
        conf["gestures"]["sensitivity"] = round(max(0.20, min(0.95, gest_sens)), 2)
        w_voice = str(data.get("work_voice") or "Fenrir").strip() or "Fenrir"
        conf["gestures"]["work_voice"] = w_voice
        if "snap_apps_str" in data:
            snap_list = [x.strip() for x in str(data.get("snap_apps_str") or "").split(",") if x.strip()]
            conf["gestures"]["snap_apps"] = snap_list

        hk_raw = data.get("hotkey")
        hk = str(hk_raw if hk_raw is not None else "Ctrl+Shift+V").strip()
        mini_on_min = bool(data.get("mini_widget_on_minimize", True))
        autostart_on = bool(data.get("autostart", False))
        start_min = bool(data.get("start_minimized", False))
        conf.setdefault("ui", {})["minimize_to_tray"] = bool(data.get("minimize_to_tray", True))
        conf["ui"]["mini_widget_on_minimize"] = mini_on_min
        conf["ui"]["hotkey"] = hk
        conf["ui"]["autostart"] = autostart_on
        conf["ui"]["start_minimized"] = start_min
        if not mini_on_min:
            self.exit_mini_mode()
        conf.setdefault("safety", {})["confirm_critical_tools"] = bool(data.get("confirm_critical_tools", True))

        wellness_on = bool(data.get("wellness_enabled", True))
        try:
            break_min = int(data.get("break_interval_min") or 50)
        except (TypeError, ValueError):
            break_min = 50
        break_min = max(5, min(180, break_min))
        conf.setdefault("wellness", {})["enabled"] = wellness_on
        conf["wellness"]["break_interval_min"] = break_min

        rmode = "serial" if str(data.get("robot_mode", "mock")).strip().lower() == "serial" else "mock"
        rport = str(data.get("robot_port") or "COM3").strip() or "COM3"
        try:
            rbaud = int(data.get("robot_baud") or 115200)
        except (TypeError, ValueError):
            rbaud = 115200
        conf.setdefault("robot", {})["mode"] = rmode
        conf["robot"]["port"] = rport
        conf["robot"]["baud"] = rbaud

        primary = str(data.get("wake_primary") or DEFAULT_WAKE_WORD).strip() or DEFAULT_WAKE_WORD
        variants = parse_wake_variants(data.get("wake_variants"), primary=primary)
        var_norms = {normalize_tr(v) for v in variants}
        old_phrases = (conf.get("wakeword") or {}).get("phrases")
        base_extras = old_phrases if isinstance(old_phrases, list) else DEFAULT_EXTRA_PHRASES
        extras = [
            str(p).strip()
            for p in base_extras
            if str(p).strip() and normalize_tr(str(p)) not in var_norms
        ]
        conf["wakeword"] = {
            "primary": primary,
            "variants": variants,
            "phrases": extras,
        }

        cfg_path.write_text(yaml.safe_dump(conf, allow_unicode=True, sort_keys=False), encoding="utf-8")
        load_config(reload=True)
        set_windows_autostart(autostart_on, minimized=start_min)
        wellness.monitor.reload_config(enabled=wellness_on, break_interval_min=break_min)
        hardware.robot.reconfigure(mode=rmode, port=rport, baud=rbaud)
        if self._tray is not None:
            self._tray.set_hotkey(hk)

        self.stop_vince(wait=True, timeout=2.5)
        self.start_vince()
        return {"ok": True}

    def start_vince(self, initial_text: str | None = None, force_wake: bool = False, initial_mode: str = "normal") -> None:
        if self._thread and self._thread.is_alive():
            return
        self.stop_mic_test()

        def _worker() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._loop = loop
            self._stop_ev = asyncio.Event()
            self._wake_ev = asyncio.Event()
            self._sleep_ev = asyncio.Event()
            q: asyncio.Queue[str] = asyncio.Queue()
            mq: asyncio.Queue[str] = asyncio.Queue()
            if initial_text:
                q.put_nowait(initial_text)
            if force_wake:
                self._wake_ev.set()
            self._text_q = q
            self._mode_q = mq
            try:
                from vince.live_engine import run_live
                loop.run_until_complete(
                    run_live(
                        on_event=self._push,
                        stop_event=self._stop_ev,
                        wake_event=self._wake_ev,
                        sleep_event=self._sleep_ev,
                        mute_flag=self._mute_flag,
                        text_queue=q,
                        mode_queue=mq,
                        initial_mode=initial_mode,
                    )
                )
            except Exception as e:  # noqa: BLE001
                self._push("error", str(e))
                self._push("state", "STOPPED")
            finally:
                self._text_q = None
                self._mode_q = None
                loop.close()
                self._loop = None

        self._thread = threading.Thread(target=_worker, daemon=True)
        self._thread.start()

    def stop_vince(self, wait: bool = False, timeout: float = 2.5) -> None:
        self._cancel_all_confirms()
        if self._loop and self._stop_ev:
            try:
                self._loop.call_soon_threadsafe(self._stop_ev.set)
            except Exception:  # noqa: BLE001
                pass
        if wait and self._thread and self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=max(0.1, float(timeout)))

    def wake_or_sleep(self) -> None:
        if not self._loop:
            return
        if self._state == "SLEEPING" and self._wake_ev:
            self._loop.call_soon_threadsafe(self._wake_ev.set)
        elif self._state in ("AWAKE", "SPEAKING") and self._sleep_ev:
            self._loop.call_soon_threadsafe(self._sleep_ev.set)


def launch_app(start_minimized: bool | None = None) -> None:
    is_primary, mutex_handle = acquire_single_instance()
    if not is_primary:
        notify_existing_instance()
        return

    try:
        ensure_user_files()
        bridge = VinceBridge()
        html_path = BUNDLE_DIR / "vince" / "ui" / "index.html"
        icon_path = BUNDLE_DIR / "vince" / "ui" / "vince.ico"
        env = _read_env()
        has_gemini = bool(env.get("GEMINI_API_KEY", "").replace("your_gemini_api_key_here", "").strip())
        boot_minimized = bool(
            has_gemini
            and (bool(start_minimized) if start_minimized is not None else bool(cfg("ui", "start_minimized", default=False)))
        )
        bg_hex = "#E5E2DA" if cfg("ui", "theme", default=None) == "light" else "#0A0A0A"
        mini_sz = max(120, min(260, int(cfg("ui", "mini_widget_size", default=168) or 168)))
        sys_scale = _get_system_scale()
        phys_mx, phys_my, _, _ = compute_mini_rect(
            desktop_agent._get_work_area(), logical_size=mini_sz, scale=sys_scale, margin_logical=18
        )
        init_mx = int(round(phys_mx / sys_scale))
        init_my = int(round(phys_my / sys_scale))
        window = webview.create_window(
            title="VINCE",
            url=html_path.as_uri(),
            js_api=bridge,
            width=1180,
            height=780,
            min_size=(980, 660),
            hidden=boot_minimized,
            background_color=bg_hex,
        )
        mini_window = webview.create_window(
            title="VINCE Mini",
            url=html_path.as_uri() + "#mini",
            js_api=bridge,
            width=mini_sz,
            height=mini_sz,
            x=init_mx,
            y=init_my,
            min_size=(120, 120),
            resizable=False,
            frameless=True,
            easy_drag=True,
            shadow=True,
            focus=False,
            on_top=True,
            hidden=True,
            background_color=bg_hex,
        )
        bridge.bind(window)
        bridge.bind_mini(mini_window)

        tray = SystemTray(
            icon_path=icon_path,
            on_show=bridge.show_window,
            on_toggle_run=bridge.toggle_run,
            on_wake_sleep=bridge.wake_or_sleep,
            on_toggle_mute=bridge.toggle_mute_from_tray,
            on_exit=bridge.quit_app,
            get_status=bridge._tray_status,
            tooltip="VINCE — Hazır",
            on_hotkey=bridge.on_global_hotkey,
            hotkey=str(cfg("ui", "hotkey", default="Ctrl+Shift+V") or "").strip(),
        )
        bridge.bind_tray(tray)
        tray.start()
        set_confirm_handler(bridge.request_tool_confirm)

        def _on_minimized() -> None:
            if bridge._quitting:
                return
            if bool(cfg("ui", "mini_widget_on_minimize", default=True)):
                threading.Thread(target=bridge.enter_mini_mode, daemon=True).start()

        def _on_restored() -> None:
            threading.Thread(target=bridge.exit_mini_mode, daemon=True).start()

        def _on_mini_closing() -> bool:
            if not bridge._quitting:
                threading.Thread(target=bridge.restore_from_mini, daemon=True).start()
                return False
            return True

        mini_destroyed = [False]

        def _destroy_mini() -> None:
            bridge._mini_visible = False
            bridge._mini_window = None
            if mini_destroyed[0]:
                return
            mini_destroyed[0] = True
            try:
                mini_window.destroy()
            except Exception:  # noqa: BLE001
                pass

        def _begin_shutdown() -> None:
            bridge._quitting = True
            bridge._mini_visible = False
            bridge._window = None
            bridge._mini_window = None

        def _on_closing() -> bool:
            if not bridge._quitting and bool(cfg("ui", "minimize_to_tray", default=True)):
                bridge.exit_mini_mode()
                t_hide = threading.Timer(0.05, window.hide)
                t_hide.daemon = True
                t_hide.start()
                return False
            _begin_shutdown()
            bridge.stop_mic_test()
            tray.stop()
            bridge.stop_vince(wait=True, timeout=1.5)
            _destroy_mini()
            try:
                hardware.robot.close()
            except Exception:  # noqa: BLE001
                pass
            try:
                internet.close_http_client()
            except Exception:  # noqa: BLE001
                pass
            return True

        def _on_closed() -> None:
            _begin_shutdown()
            bridge.stop_mic_test()
            tray.stop()
            bridge.stop_vince(wait=True, timeout=1.5)
            _destroy_mini()
            try:
                hardware.robot.close()
            except Exception:  # noqa: BLE001
                pass
            try:
                internet.close_http_client()
            except Exception:  # noqa: BLE001
                pass

        window.events.minimized += _on_minimized
        window.events.restored += _on_restored
        window.events.closing += _on_closing
        window.events.closed += _on_closed
        mini_window.events.closing += _on_mini_closing
        try:
            if boot_minimized:
                def _on_boot() -> None:
                    if bool(cfg("ui", "mini_widget_on_minimize", default=True)):
                        bridge.enter_mini_mode()
                    bridge.start_vince()

                webview.start(_on_boot)
            else:
                webview.start()
        finally:
            set_confirm_handler(None)
    finally:
        release_single_instance(mutex_handle)
