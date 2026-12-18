"""Rutin / Makro motoru — günaydın brifingi, odak modu, sunum modu, iyi geceler ve özel makrolar."""
from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from vince.config import cfg, get_logger
from vince.tools import desktop_agent, embodiment, internet, pc
from vince.tools.productivity import scheduler, store

logger = get_logger(__name__)

_TR_MAP = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")

_BUILTIN_ROUTINES: list[dict[str, str]] = [
    {
        "id": "gunaydin",
        "label": "GÜNAYDIN",
        "description": "Hava durumu, döviz kurları, yapılacaklar ve hatırlatıcı brifingi",
    },
    {
        "id": "odak",
        "label": "ODAK MODU",
        "description": "Spotify + Antigravity + Firefox aç, 25 dk Pomodoro ve 65/35 pencere dizilimi",
    },
    {
        "id": "sunum",
        "label": "SUNUM MODU",
        "description": "Spotify duraklat, ekran parlaklığı %85, robot uyanış mimiği ve sistem kontrolü",
    },
    {
        "id": "sov",
        "label": "ŞOV MODU",
        "description": "Fiziksel dans/şov koreografisi + canlı gövde ve kamera öz-farkındalık raporu",
    },
    {
        "id": "iyi_geceler",
        "label": "İYİ GECELER",
        "description": "Spotify duraklat, ekran parlaklığı %25, robot dinlenme duruşu ve pencere özeti",
    },
]

_ALIASES: dict[str, str] = {
    "gunaydin": "gunaydin",
    "sabah": "gunaydin",
    "sabah brifingi": "gunaydin",
    "morning": "gunaydin",
    "odak": "odak",
    "odak modu": "odak",
    "calisma": "odak",
    "calisma modu": "odak",
    "kodlama": "odak",
    "work": "odak",
    "focus": "odak",
    "sunum": "sunum",
    "sunum modu": "sunum",
    "demo": "sunum",
    "presentation": "sunum",
    "sov": "sov",
    "sov modu": "sov",
    "show": "sov",
    "dans": "sov",
    "tanitim": "sov",
    "iyi geceler": "iyi_geceler",
    "iyi_geceler": "iyi_geceler",
    "gece": "iyi_geceler",
    "kapanis": "iyi_geceler",
    "goodnight": "iyi_geceler",
}


def _norm(text: str) -> str:
    return text.translate(_TR_MAP).lower().strip()


def _resolve_routine(name: str) -> str:
    key = _norm(name)
    return _ALIASES.get(key, key)


def list_routines() -> list[dict[str, str]]:
    out = [dict(r) for r in _BUILTIN_ROUTINES]
    custom = cfg("routines", "custom", default={})
    if isinstance(custom, dict):
        for k, steps in custom.items():
            name = str(k).strip()
            if not name:
                continue
            n_steps = len(steps) if isinstance(steps, list) else 0
            out.append({
                "id": name,
                "label": name.upper(),
                "description": f"Özel makro ({n_steps} adım)",
            })
    return out


def _safe_step(label: str, fn, *args, **kwargs) -> str:
    try:
        res = fn(*args, **kwargs)
        return str(res) if res is not None else "tamam"
    except Exception as e:  # noqa: BLE001
        logger.warning("Rutin adımı başarısız (%s): %s", label, e)
        return f"{label} alınamadı ({e})"


def _run_gunaydin() -> str:
    _safe_step("selam mimiği", embodiment.perform_emote, "greet")
    city = str(cfg("routines", "city", default="İstanbul") or "İstanbul").strip() or "İstanbul"
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_weather = pool.submit(_safe_step, "hava durumu", internet.get_weather, city)
        f_finance = pool.submit(_safe_step, "döviz kurları", internet.get_finance, "döviz")
        weather = f_weather.result()
        finance = f_finance.result()

    try:
        todos = store.list_todos(only_pending=True)
        todo_txt = (
            f"Bekleyen {len(todos)} görev: " + ", ".join(t["text"] for t in todos[:5])
            if todos
            else "Bekleyen yapılacak görev yok."
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("Rutin adımı başarısız (yapılacaklar): %s", e)
        todo_txt = "Yapılacaklar okunamadı."
    rem_txt = _safe_step("hatırlatıcılar", scheduler.list_reminders)
    return f"Günaydın brifingi — Hava: {weather} | Kurlar: {finance} | {todo_txt} | {rem_txt}"


def _run_odak() -> str:
    raw_apps = cfg("gestures", "snap_apps", default=["spotify", "antigravity", "firefox"]) or []
    apps = [str(a).strip() for a in raw_apps if str(a).strip()]
    launched = [f"{app}: {_safe_step(app, pc.open_app_or_url, app)}" for app in apps]
    pomo = _safe_step("pomodoro", scheduler.pomodoro, "start")

    tile = ""
    if os.name == "nt" and len(apps) >= 2:
        time.sleep(1.2)
        tile = _safe_step(
            "pencere dizilimi",
            desktop_agent.arrange_windows,
            "work",
            left=apps[1],
            right=apps[2] if len(apps) >= 3 else "",
            minimize=apps[0],
        )
    parts = [f"Açılanlar: {'; '.join(launched)}" if launched else "Uygulama listesi boş", pomo]
    if tile:
        parts.append(tile)
    return "Odak modu başlatıldı — " + " | ".join(parts)


def _run_sunum() -> str:
    _safe_step("uyanış mimiği", embodiment.perform_emote, "wake")
    sp = _safe_step("medya", pc.spotify_control, "pause")
    br = _safe_step("parlaklık", desktop_agent.screen_brightness, 85)
    sys_info = _safe_step("sistem bilgisi", pc.get_system_info)
    try:
        todo_cnt = len(store.list_todos(only_pending=True))
    except Exception as e:  # noqa: BLE001
        logger.warning("Rutin adımı başarısız (görev sayısı): %s", e)
        todo_cnt = 0
    return f"Sunum modu hazır — Medya: {sp} | {br} | Sistem: {sys_info} | Bekleyen görev: {todo_cnt}."


def _run_sov() -> str:
    dance_msg = _safe_step("dans koreografisi", embodiment.perform_emote, "dance")
    body_msg = _safe_step("gövde durumu", embodiment.get_body_status)
    return f"Şov modu başlatıldı — {dance_msg} | {body_msg}"


def _run_iyi_geceler() -> str:
    _safe_step("dinlenme duruşu", embodiment.perform_emote, "rest")
    sp = _safe_step("medya", pc.spotify_control, "pause")
    br = _safe_step("parlaklık", desktop_agent.screen_brightness, 25)
    wins = _safe_step("açık pencereler", desktop_agent.list_windows)
    return f"İyi geceler modu — Medya: {sp} | {br} | {wins}"


def _run_custom_routine(name: str, steps: list[Any]) -> str:
    from vince.tools.registry import execute_tool

    outputs: list[str] = []
    for step in steps:
        if not isinstance(step, dict):
            continue
        tool_name = str(step.get("tool", "")).strip()
        if not tool_name or tool_name == "run_routine":
            continue
        args = step.get("args") if isinstance(step.get("args"), dict) else {}
        outputs.append(f"{tool_name}: {execute_tool(tool_name, args)}")
    if not outputs:
        return f"'{name}' özel rutininde çalıştırılabilir adım bulunamadı."
    return f"'{name}' rutini tamamlandı: " + " | ".join(outputs)


def run_routine(name: str) -> str:
    raw = str(name or "").strip()
    if not raw or _norm(raw) in ("list", "liste", "listele"):
        names = ", ".join(f"{r['id']} ({r['description']})" for r in list_routines())
        return f"Mevcut rutinler: {names}"

    canonical = _resolve_routine(raw)
    if canonical == "gunaydin":
        return _run_gunaydin()
    if canonical == "odak":
        return _run_odak()
    if canonical == "sunum":
        return _run_sunum()
    if canonical == "sov":
        return _run_sov()
    if canonical == "iyi_geceler":
        return _run_iyi_geceler()

    custom = cfg("routines", "custom", default={})
    if isinstance(custom, dict):
        for k, steps in custom.items():
            if _norm(str(k)) == _norm(raw) and isinstance(steps, list):
                return _run_custom_routine(str(k), steps)

    avail = ", ".join(r["id"] for r in list_routines())
    return f"Bilinmeyen rutin: '{raw}'. Kullanılabilir rutinler: {avail}."
