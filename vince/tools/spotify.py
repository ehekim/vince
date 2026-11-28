"""Spotify Web API (PKCE) istemcisi — Premium hesapta doğrudan şarkı/liste çalar."""
from __future__ import annotations

import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from vince.config import DATA_DIR, get_logger

logger = get_logger(__name__)

_CACHE = DATA_DIR / "spotify_cache.json"
_REDIRECT = "http://127.0.0.1:8888/callback"
_SCOPE = "user-read-playback-state user-modify-playback-state user-read-currently-playing"
_EXE = Path(os.path.expandvars(r"%APPDATA%\Spotify\Spotify.exe"))
_client_lock = threading.Lock()
_sp = None
_sp_client_id: str = ""

_STATUS_TTL = 4.0
_status_lock = threading.Lock()
_status_cache: dict[str, Any] | None = None
_status_cache_ts: float = 0.0


def invalidate_playback_cache() -> None:
    """Spotify durum önbelleğini geçersiz kılar."""
    global _status_cache, _status_cache_ts
    with _status_lock:
        _status_cache = None
        _status_cache_ts = 0.0


def _resolve_cache() -> Path:
    """Eski .spotify_cache veya iç içe data\\data\\.spotify_cache kalıntısını otomatik taşır."""
    if _CACHE.exists():
        return _CACHE
    for legacy in (DATA_DIR / ".spotify_cache", DATA_DIR / "data" / ".spotify_cache"):
        if legacy.exists():
            try:
                _CACHE.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(legacy, _CACHE)
                logger.info("Spotify oturumu taşındı: %s -> %s", legacy, _CACHE)
                return _CACHE
            except Exception as e:  # noqa: BLE001
                logger.warning("Spotify cache taşınamadı (%s): %s", legacy, e)
                return legacy
    return _CACHE


def is_configured() -> bool:
    return bool(os.environ.get("SPOTIFY_CLIENT_ID", "").strip()) and _resolve_cache().exists()


def _client(interactive: bool = False):
    global _sp, _sp_client_id
    cid = os.environ.get("SPOTIFY_CLIENT_ID", "").strip()
    if not cid:
        raise RuntimeError("SPOTIFY_CLIENT_ID .env dosyasında tanımlı değil.")
    with _client_lock:
        if _sp is not None and not interactive and cid == _sp_client_id:
            return _sp
        import spotipy
        from spotipy.oauth2 import SpotifyPKCE

        cache_path = _resolve_cache()
        auth = SpotifyPKCE(
            client_id=cid,
            redirect_uri=_REDIRECT,
            scope=_SCOPE,
            cache_handler=spotipy.CacheFileHandler(cache_path=str(cache_path)),
            open_browser=interactive,
        )
        if not interactive and not auth.get_cached_token():
            raise RuntimeError(
                "Spotify girişi yapılmamış. Ayarlar'dan Spotify Bağla ile giriş yap veya "
                "`python -m vince --spotify-login` çalıştır."
            )
        _sp = spotipy.Spotify(auth_manager=auth)
        _sp_client_id = cid
        return _sp


def login_interactive() -> None:
    sp = _client(interactive=True)
    me = sp.current_user()
    print(f"✅ Spotify girişi tamam: {me.get('display_name')} ({me.get('product')})")


def _ensure_device(sp) -> str | None:
    def pick():
        devs = sp.devices().get("devices", [])
        if not devs:
            return None
        for d in devs:
            if d.get("is_active"):
                return d["id"]
        for d in devs:
            if d.get("type") == "Computer":
                return d["id"]
        return devs[0]["id"]

    dev = pick()
    if dev:
        return dev
    if os.name == "nt":
        try:
            os.startfile(str(_EXE) if _EXE.exists() else "spotify:")  # type: ignore[attr-defined]
        except Exception as e:  # noqa: BLE001
            logger.warning("Spotify başlatılamadı: %s", e)
        for _ in range(20):
            time.sleep(0.5)
            dev = pick()
            if dev:
                return dev
    return None


def play(query: str) -> str:
    sp = _client()
    q = query.strip()
    dev = _ensure_device(sp)
    if not dev:
        return "Spotify cihazı bulunamadı; Spotify uygulamasının açık olduğundan emin ol."
    if not q:
        sp.start_playback(device_id=dev)
        invalidate_playback_cache()
        return "Spotify çalmaya devam ediyor."

    low = q.lower()
    if "playlist" in low or "çalma listesi" in low:
        clean = low.replace("playlist", "").replace("çalma listesi", "").strip() or q
        res = sp.search(q=clean, type="playlist", limit=1, market="TR")
        items = [i for i in res.get("playlists", {}).get("items", []) if i]
        if items:
            sp.start_playback(device_id=dev, context_uri=items[0]["uri"])
            invalidate_playback_cache()
            return f"Spotify'da '{items[0]['name']}' çalma listesi çalıyor."

    res = sp.search(q=q, type="track,artist", limit=1, market="TR")
    tracks = res.get("tracks", {}).get("items", [])
    artists = res.get("artists", {}).get("items", [])

    if artists and artists[0]["name"].lower() == low:
        sp.start_playback(device_id=dev, context_uri=artists[0]["uri"])
        invalidate_playback_cache()
        return f"Spotify'da {artists[0]['name']} çalıyor."
    if tracks:
        t = tracks[0]
        sp.start_playback(device_id=dev, uris=[t["uri"]])
        artist = ", ".join(x["name"] for x in t["artists"])
        invalidate_playback_cache()
        return f"Spotify'da {artist} - {t['name']} çalıyor."
    if artists:
        sp.start_playback(device_id=dev, context_uri=artists[0]["uri"])
        invalidate_playback_cache()
        return f"Spotify'da {artists[0]['name']} çalıyor."
    return f"Spotify'da '{q}' bulunamadı."


def control(action: str, value: int | None = None) -> str:
    sp = _client()
    dev = _ensure_device(sp)
    if action == "play_pause":
        cur = sp.current_playback()
        if cur and cur.get("is_playing"):
            sp.pause_playback(device_id=dev)
            invalidate_playback_cache()
            return "Müzik durduruldu."
        sp.start_playback(device_id=dev)
        invalidate_playback_cache()
        return "Müzik devam ediyor."
    if action == "pause":
        sp.pause_playback(device_id=dev)
        invalidate_playback_cache()
        return "Müzik durduruldu."
    if action == "resume":
        sp.start_playback(device_id=dev)
        invalidate_playback_cache()
        return "Müzik devam ediyor."
    if action == "next":
        sp.next_track(device_id=dev)
        invalidate_playback_cache()
        return "Sonraki şarkıya geçildi."
    if action == "prev":
        sp.previous_track(device_id=dev)
        invalidate_playback_cache()
        return "Önceki şarkıya geçildi."
    if action in ("set_volume", "volume_up", "volume_down"):
        cur = sp.current_playback()
        cur_vol = 50
        if cur and cur.get("device") and cur["device"].get("volume_percent") is not None:
            cur_vol = int(cur["device"]["volume_percent"])
        if action == "set_volume":
            target = max(0, min(100, int(value if value is not None else cur_vol)))
        elif action == "volume_up":
            step = int(value) if value is not None else 15
            target = min(100, cur_vol + step)
        else:
            step = int(value) if value is not None else 15
            target = max(0, cur_vol - step)
        sp.volume(target, device_id=dev)
        return f"Spotify sesi %{target} olarak ayarlandı."
    return f"Bilinmeyen Spotify komutu: {action}"


def now_playing() -> str:
    sp = _client()
    cur = sp.current_playback()
    if not cur or not cur.get("item"):
        return "Şu an Spotify'da bir şey çalmıyor."
    t = cur["item"]
    artist = ", ".join(x["name"] for x in t["artists"])
    state = "çalıyor" if cur.get("is_playing") else "duraklatılmış"
    return f"{artist} - {t['name']} ({state})."


def parse_desktop_title(title: str) -> tuple[str, str] | None:
    """Windows Spotify pencere başlığını (sanatçı, parça) ikilisine ayırır."""
    clean = (title or "").strip()
    if not clean:
        return None
    if clean.lower() in ("spotify", "spotify premium", "spotify free", "advertisement", "reklam"):
        return None
    if " - " in clean:
        artist, track = clean.split(" - ", 1)
        return artist.strip(), track.strip()
    return "", clean


def _desktop_title_raw() -> str | None:
    if os.name != "nt":
        return None
    try:
        from vince.tools.desktop_agent import _enum_visible_windows

        for _hwnd, title, proc in _enum_visible_windows():
            if proc.lower() == "spotify" and parse_desktop_title(title) is not None:
                return title.strip()
    except Exception:  # noqa: BLE001
        pass
    return None


def desktop_now_playing() -> str | None:
    """Web API olmadan Windows Spotify pencere başlığından çalan parçayı okur."""
    title = _desktop_title_raw()
    return f"Şu an Spotify'da çalıyor: {title}" if title else None


def get_playback_status(force: bool = False) -> dict[str, Any]:
    """Canlı Spotify oynatma durumunu ve parça/sanatçı bilgisini döndürür (Web API + pencere başlığı yedekli)."""
    global _status_cache, _status_cache_ts
    now = time.monotonic()
    with _status_lock:
        if not force and _status_cache is not None and (now - _status_cache_ts) < _STATUS_TTL:
            return dict(_status_cache)

    configured = is_configured()
    result: dict[str, Any] = {
        "playing": False,
        "track": "",
        "artist": "",
        "source": "none",
        "configured": configured,
    }

    if configured:
        try:
            cur = _client().current_playback()
            if cur is not None:
                item = cur.get("item") or {}
                track = str(item.get("name") or "")
                artists = item.get("artists") or []
                artist = ", ".join(
                    str(x.get("name", "")) for x in artists if isinstance(x, dict) and x.get("name")
                ) or str((item.get("show") or {}).get("name") or "")
                result = {
                    "playing": bool(cur.get("is_playing")),
                    "track": track,
                    "artist": artist,
                    "source": "api",
                    "configured": True,
                }
                with _status_lock:
                    _status_cache = result
                    _status_cache_ts = time.monotonic()
                return dict(result)
        except Exception as e:  # noqa: BLE001
            logger.debug("Spotify oynatma durumu API üzerinden okunamadı: %s", e)

    raw = _desktop_title_raw()
    if raw:
        parsed = parse_desktop_title(raw)
        if parsed:
            artist, track = parsed
            result = {
                "playing": True,
                "track": track,
                "artist": artist,
                "source": "desktop",
                "configured": configured,
            }

    with _status_lock:
        _status_cache = result
        _status_cache_ts = time.monotonic()
    return dict(result)
