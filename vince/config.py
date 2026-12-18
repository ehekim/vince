"""Merkezi yapılandırma (.env + config.yaml) ve log yönetimi (PyInstaller uyumlu)."""
from __future__ import annotations

import logging
import logging.handlers
import os
import sys
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

# Windows --windowed / cp1254 konsolunda emoji UnicodeEncodeError'ını önle
for _stream in (sys.stdout, sys.stderr):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass

# Frozen (.exe) modda kullanıcı verileri .exe'nin yanındaki klasörde saklanır
if getattr(sys, "frozen", False):
    ROOT_DIR = Path(sys.executable).resolve().parent
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", ROOT_DIR))
else:
    ROOT_DIR = Path(os.environ.get("VINCE_HOME", Path(__file__).resolve().parent.parent))
    BUNDLE_DIR = ROOT_DIR

DATA_DIR = ROOT_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

load_dotenv(ROOT_DIR / ".env")

_config: dict[str, Any] | None = None
_logging_ready = False

DEFAULT_CONFIG: dict[str, Any] = {
    "gemini": {
        "model": "gemini-3.1-flash-live-preview",
        "voice": "Puck",
        "barge_in": False,
        "echo_tail_s": 0.45,
        "google_search": False,
        "sleep_mode": {
            "enabled": True,
            "idle_timeout_s": 90,
            "sleep_phrases": ["uyku modu", "uyu", "uyuyabilirsin", "görüşürüz", "şimdilik bu kadar"],
        },
    },
    "wakeword": {
        "primary": "vince",
        "variants": ["vince", "vins", "wince"],
        "phrases": ["Uyan", "İşimiz Var"],
    },
    "gestures": {
        "enabled": True,
        "sensitivity": 0.60,
        "clap_min_gap_s": 0.14,
        "clap_max_gap_s": 0.75,
        "snap_cooldown_s": 0.65,
        "work_voice": None,
        "snap_apps": ["spotify", "antigravity", "firefox"],
        "auto_tile": True,
        "tile_left_ratio": 0.65,
    },
    "routines": {
        "city": "İstanbul",
        "custom": {},
    },
    "camera": {
        "enabled": False,
        "indices": [0],
        "fps": 1.0,
        "width": 640,
        "stream_url": "http://vince-cam.local:81/stream",
    },
    "audio": {
        "sample_rate": 16000,
        "chunk_ms": 32,
        "channels": 1,
        "input_device": None,
        "output_device": None,
        "sfx_enabled": True,
    },
    "vad": {
        "threshold": 0.015,
        "min_speech_ms": 180,
        "max_silence_ms": 600,
        "pre_buffer_ms": 250,
        "max_utterance_s": 3.5,
    },
    "stt": {"backend": "auto", "language": "tr", "evren_model": "qwen3-asr-1.7b"},
    "robot": {"mode": "mock", "port": "COM3", "baud": 115200, "wifi_host": "vince-robot.local", "wifi_port": 4210},
    "safety": {
        "max_speed": 255,
        "max_duration_ms": 5000,
        "servo_angle_min": 0,
        "servo_angle_max": 180,
        "confirm_critical_tools": True,
        "confirm_timeout_s": 5,
    },
    "logging": {"level": "INFO", "file": "data/vince.log"},
    "ui": {
        "theme": None,
        "minimize_to_tray": True,
        "mini_widget_on_minimize": True,
        "mini_widget_size": 168,
        "hotkey": "Ctrl+Shift+V",
        "autostart": False,
        "start_minimized": False,
    },
    "wellness": {
        "enabled": True,
        "break_interval_min": 50,
        "idle_reset_min": 3,
        "battery_warn_pct": 20,
        "ram_warn_pct": 88,
        "cooldown_min": 25,
    },
    "email": {
        "imap_host": "imap.gmail.com",
        "imap_port": 993,
        "mailbox": "INBOX",
        "timeout_s": 12,
        "max_results": 10,
    },
}


def load_config(path: str | Path | None = None, reload: bool = False) -> dict[str, Any]:
    global _config
    if _config is not None and not reload:
        return _config
    cfg_path = Path(path) if path else ROOT_DIR / "config.yaml"
    if not cfg_path.exists():
        cfg_path.write_text(yaml.safe_dump(DEFAULT_CONFIG, allow_unicode=True, sort_keys=False), encoding="utf-8")
        _config = dict(DEFAULT_CONFIG)
        return _config
    with cfg_path.open("r", encoding="utf-8") as f:
        _config = yaml.safe_load(f) or dict(DEFAULT_CONFIG)
    return _config


def cfg(*keys: str, default: Any = None) -> Any:
    data: Any = load_config()
    for k in keys:
        if not isinstance(data, dict):
            return default
        data = data.get(k, default)
    return data


def setup_logging() -> None:
    global _logging_ready
    if _logging_ready:
        return
    _logging_ready = True

    level_str = str(cfg("logging", "level", default="INFO")).upper()
    level = getattr(logging, level_str, logging.INFO)
    log_file = cfg("logging", "file", default="data/vince.log")
    if log_file and str(log_file).replace("\\", "/").endswith("data/moruk.log"):
        log_file = "data/vince.log"

    fmt = logging.Formatter("%(asctime)s [%(levelname)-8s] %(name)s: %(message)s", datefmt="%H:%M:%S")
    root = logging.getLogger()
    root.setLevel(level)

    if sys.stdout is not None:
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        root.addHandler(sh)

    if log_file:
        path = Path(log_file)
        if not path.is_absolute():
            path = ROOT_DIR / path
        path.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(
            path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        fh.setFormatter(fmt)
        root.addHandler(fh)

    # Üçüncü parti kütüphanelerin gereksiz INFO/DNS gürültüsünü sustur
    for noisy in ("ddgs", "primp", "httpx", "httpcore", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    setup_logging()
    return logging.getLogger(name)
