"""İnternet araçları: hava durumu, web arama, canlı haberler, web sayfası okuma, döviz & kripto."""
from __future__ import annotations

import html
import re
import threading
import time
from typing import Any

import httpx

_WMO_TR = {
    0: "açık", 1: "çoğunlukla açık", 2: "parçalı bulutlu", 3: "kapalı",
    45: "sisli", 48: "kırağılı sis",
    51: "hafif çiseleme", 53: "çiseleme", 55: "yoğun çiseleme",
    56: "hafif dondurucu çiseleme", 57: "dondurucu çiseleme",
    61: "hafif yağmurlu", 63: "yağmurlu", 65: "şiddetli yağmurlu",
    66: "hafif dondurucu yağmur", 67: "dondurucu yağmur",
    71: "hafif karlı", 73: "karlı", 75: "yoğun karlı", 77: "kar taneli",
    80: "sağanak yağışlı", 81: "kuvvetli sağanak", 82: "şiddetli sağanak",
    85: "hafif kar sağanağı", 86: "yoğun kar sağanağı",
    95: "gök gürültülü fırtına", 96: "dolulu fırtına", 99: "şiddetli dolulu fırtına",
}

_BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.7",
}

_FIAT_ALIASES = {
    "usd": "USD", "dolar": "USD", "amerikan dolari": "USD", "amerikan doları": "USD",
    "eur": "EUR", "euro": "EUR", "avro": "EUR",
    "gbp": "GBP", "sterlin": "GBP", "pound": "GBP",
    "chf": "CHF", "frank": "CHF", "frang": "CHF", "isvicre frangi": "CHF",
    "jpy": "JPY", "yen": "JPY",
    "cad": "CAD", "aud": "AUD", "rub": "RUB", "sar": "SAR",
}

_CRYPTO_ALIASES = {
    "btc": "bitcoin", "bitcoin": "bitcoin",
    "eth": "ethereum", "ethereum": "ethereum",
    "sol": "solana", "solana": "solana",
    "xrp": "ripple", "ripple": "ripple",
    "doge": "dogecoin", "dogecoin": "dogecoin",
    "avax": "avalanche-2", "avalanche": "avalanche-2",
}

_client_lock = threading.Lock()
_http_client: httpx.Client | None = None
_cache_lock = threading.Lock()
_cache: dict[str, tuple[float, Any]] = {}
_CACHE_MAX = 256


def _get_http_client() -> httpx.Client:
    global _http_client
    with _client_lock:
        if _http_client is None:
            _http_client = httpx.Client(headers=_BROWSER_HEADERS, follow_redirects=True, timeout=8.0)
        return _http_client


def close_http_client() -> None:
    global _http_client
    with _client_lock:
        if _http_client is not None:
            try:
                _http_client.close()
            except Exception:  # noqa: BLE001
                pass
            _http_client = None


def _cache_get(key: str) -> Any | None:
    now = time.monotonic()
    with _cache_lock:
        entry = _cache.get(key)
        if entry is None:
            return None
        exp, val = entry
        if now >= exp:
            _cache.pop(key, None)
            return None
        return val


def _cache_set(key: str, value: Any, ttl_s: float) -> None:
    if ttl_s <= 0:
        return
    now = time.monotonic()
    with _cache_lock:
        if len(_cache) >= _CACHE_MAX and key not in _cache:
            expired = [k for k, (exp, _) in _cache.items() if exp <= now]
            for k in expired:
                _cache.pop(k, None)
            if len(_cache) >= _CACHE_MAX:
                oldest = min(_cache.items(), key=lambda item: item[1][0])[0]
                _cache.pop(oldest, None)
        _cache[key] = (now + float(ttl_s), value)


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def _norm_key(text: str) -> str:
    return text.replace("İ", "i").lower().replace("\u0307", "").strip()


def get_weather(city: str) -> str:
    city = city.strip() or "İstanbul"
    norm = _norm_key(city)
    cache_key = f"weather:{norm}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return str(cached)
    try:
        client = _get_http_client()
        geo_key = f"geo:{norm}"
        loc = _cache_get(geo_key)
        if loc is None:
            geo = client.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": city, "count": 1, "language": "tr"},
                timeout=8.0,
            ).json()
            results = geo.get("results") or []
            if not results:
                return f"'{city}' şehri bulunamadı."
            loc = results[0]
            _cache_set(geo_key, loc, ttl_s=86400.0)

        w = client.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": loc["latitude"],
                "longitude": loc["longitude"],
                "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min",
                "timezone": "auto",
                "forecast_days": 2,
            },
            timeout=8.0,
        ).json()
        cur = w["current"]
        daily = w.get("daily", {})
        cond = _WMO_TR.get(int(cur.get("weather_code", 0)), "değişken")
        maxs = daily.get("temperature_2m_max") or []
        mins = daily.get("temperature_2m_min") or []
        codes = daily.get("weather_code") or []
        hi = maxs[0] if len(maxs) > 0 else None
        lo = mins[0] if len(mins) > 0 else None
        extra = f" Bugün en düşük {lo:.0f}, en yüksek {hi:.0f} derece." if hi is not None and lo is not None else ""
        if len(maxs) > 1 and len(mins) > 1 and maxs[1] is not None and mins[1] is not None:
            t_cond = _WMO_TR.get(int(codes[1]), "değişken") if len(codes) > 1 and codes[1] is not None else ""
            cond_part = f" {t_cond}," if t_cond else ""
            extra += f" Yarın{cond_part} en düşük {mins[1]:.0f}, en yüksek {maxs[1]:.0f} derece."
        res = (
            f"{loc['name']} şu an {cur['temperature_2m']:.1f} derece, hissedilen "
            f"{cur['apparent_temperature']:.1f} derece, hava {cond}, rüzgar {cur['wind_speed_10m']:.0f} km/s.{extra}"
        )
        _cache_set(cache_key, res, ttl_s=180.0)
        return res
    except Exception as e:  # noqa: BLE001
        return f"Hava durumu alınamadı: {e}"


_WEB_SEARCH_ATTEMPTS: tuple[tuple[str, str], ...] = (
    ("yahoo", "tr-tr"),
    ("startpage", "tr-tr"),
    ("duckduckgo", "tr-tr"),
    ("auto", "us-en"),
    ("mojeek", "us-en"),
)


def _format_ddgs_results(results: list[dict[str, Any]]) -> str:
    parts = []
    for r in results[:5]:
        title = (r.get("title") or "").strip()
        href = (r.get("href") or "").strip()
        body = (r.get("body") or "").strip()[:260]
        parts.append(f"{title} ({href}): {body}" if href else f"{title}: {body}")
    return " | ".join(parts)


def web_search(query: str) -> str:
    q = query.strip()
    if not q:
        return "Arama sorgusu boş."
    cache_key = f"search:{_norm_key(q)}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return str(cached)
    try:
        from ddgs import DDGS
    except Exception as e:  # noqa: BLE001
        return f"İnternet araması başlatılamadı: {e}"

    last_err: Exception | None = None
    for backend, region in _WEB_SEARCH_ATTEMPTS:
        try:
            try:
                client = DDGS(timeout=8)
            except TypeError:
                client = DDGS()
            results = client.text(q, region=region, max_results=5, backend=backend)
            if results:
                out = _format_ddgs_results(list(results))
                if out:
                    _cache_set(cache_key, out, ttl_s=120.0)
                    return out
        except Exception as e:  # noqa: BLE001
            last_err = e
            continue
    if last_err is not None and "no results found" not in str(last_err).lower():
        return f"İnternet araması başarısız ({last_err})."
    return f"'{q}' için arama sonucu bulunamadı."


def get_news(topic: str = "Türkiye") -> str:
    q = topic.strip() or "Türkiye"
    cache_key = f"news:{_norm_key(q)}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return str(cached)
    try:
        from ddgs import DDGS

        for region in ("tr-tr", "us-en"):
            try:
                results = DDGS(timeout=8).news(q, region=region, max_results=5)
            except TypeError:
                results = DDGS().news(q, region=region, max_results=5)
            except Exception:  # noqa: BLE001
                continue
            if results:
                items = []
                for r in results[:5]:
                    title = (r.get("title") or "").strip()
                    source = (r.get("source") or "").strip()
                    date = (r.get("date") or "").strip()[:16]
                    body = (r.get("body") or "").strip()[:200]
                    meta = ", ".join(x for x in (source, date) if x)
                    items.append(f"{title} [{meta}]: {body}" if meta else f"{title}: {body}")
                res = " | ".join(items)
                _cache_set(cache_key, res, ttl_s=180.0)
                return res
    except Exception:  # noqa: BLE001
        pass
    return web_search(f"{q} son dakika haberleri")


def fetch_webpage(url: str, max_chars: int = 3500) -> str:
    u = url.strip()
    if not u:
        return "URL boş."
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    try:
        resp = _get_http_client().get(u, timeout=10.0)
        resp.raise_for_status()
        raw = resp.text
        cleaned = re.sub(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
        cleaned = re.sub(r"<!--.*?-->", " ", cleaned, flags=re.S)
        cleaned = re.sub(r"<[^>]+>", " ", cleaned)
        text = html.unescape(cleaned)
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            return "Sayfada okunabilir metin bulunamadı."
        return text[:max_chars] + (f" ... (kısaltıldı, toplam {len(text)} karakter)" if len(text) > max_chars else "")
    except Exception as e:  # noqa: BLE001
        return f"Sayfa okunamadı: {e}"


def _fetch_try_rates() -> dict[str, float]:
    cached = _cache_get("er_rates:TRY")
    if isinstance(cached, dict):
        return cached
    data = _get_http_client().get("https://open.er-api.com/v6/latest/TRY", timeout=8.0).json()
    rates = data.get("rates") or {}
    if rates:
        _cache_set("er_rates:TRY", rates, ttl_s=120.0)
    return rates


def get_finance(asset: str = "USD") -> str:
    raw = asset.strip() or "USD"
    low = _norm_key(raw)

    if low in ("döviz", "doviz", "kurlar", "tümü", "tumu", "all"):
        try:
            rates = _fetch_try_rates()
            lines = []
            for code in ("USD", "EUR", "GBP"):
                if rates.get(code):
                    lines.append(f"1 {code} = {1.0 / rates[code]:.2f} TL")
            if lines:
                return "Güncel kurlar: " + ", ".join(lines)
        except Exception as e:  # noqa: BLE001
            return f"Kur bilgisi alınamadı: {e}"

    fiat = _FIAT_ALIASES.get(low) or (raw.upper() if raw.upper() in ("USD", "EUR", "GBP", "CHF", "JPY", "CAD", "AUD", "RUB", "SAR") else None)
    if fiat:
        try:
            rates = _fetch_try_rates()
            rate = rates.get(fiat)
            if rate:
                return f"1 {fiat} şu an {1.0 / rate:.2f} Türk Lirası."
        except Exception as e:  # noqa: BLE001
            return f"Kur bilgisi alınamadı: {e}"

    crypto = _CRYPTO_ALIASES.get(low)
    if crypto:
        crypto_key = f"crypto:{crypto}"
        cached = _cache_get(crypto_key)
        if cached is not None:
            return str(cached)
        try:
            data = _get_http_client().get(
                "https://api.coingecko.com/api/v3/simple/price",
                params={"ids": crypto, "vs_currencies": "try,usd", "include_24hr_change": "true"},
                timeout=8.0,
            ).json()
            info = data.get(crypto) or {}
            if info:
                chg = info.get("try_24h_change")
                chg_s = f" (24s değişim %{chg:+.1f})" if chg is not None else ""
                res = f"{crypto.capitalize()}: {info.get('try', 0):,.0f} TL / {info.get('usd', 0):,.0f} USD{chg_s}."
                _cache_set(crypto_key, res, ttl_s=120.0)
                return res
        except Exception as e:  # noqa: BLE001
            return f"Kripto fiyatı alınamadı: {e}"

    return web_search(f"{raw} güncel fiyat kaç TL")
