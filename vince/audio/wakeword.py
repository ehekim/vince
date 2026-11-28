"""Çoklu uyandırma ve uyku kelimesi dedektörü."""
from __future__ import annotations

import re
from typing import Iterable

from vince.config import cfg

_TR_MAP = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")


def normalize_tr(text: str) -> str:
    return text.translate(_TR_MAP).lower().strip()


DEFAULT_WAKE_WORD = "vince"
DEFAULT_WAKE_VARIANTS = ["vince", "vins", "wince"]
DEFAULT_EXTRA_PHRASES = ["Uyan", "İşimiz Var"]


def parse_wake_variants(raw: Iterable[str] | str | None, primary: str = DEFAULT_WAKE_WORD) -> list[str]:
    """Varyant listesini (metin veya iterable) temizler ve ana kelimeyi başa ekler."""
    if isinstance(raw, str):
        items = [part.strip() for part in re.split(r"[,;\n]+", raw) if part.strip()]
    elif raw is not None:
        items = [str(part).strip() for part in raw if str(part).strip()]
    else:
        items = []

    head = (primary or DEFAULT_WAKE_WORD).strip() or DEFAULT_WAKE_WORD
    seen: set[str] = set()
    result: list[str] = []
    for item in [head, *items]:
        norm = normalize_tr(item)
        if norm and norm not in seen:
            seen.add(norm)
            result.append(item)
    return result


def get_wakeword_config() -> tuple[str, list[str], list[str]]:
    """Yapılandırmadan (primary, variants, extra_phrases) üçlüsünü okur."""
    primary = str(cfg("wakeword", "primary", default=DEFAULT_WAKE_WORD) or DEFAULT_WAKE_WORD).strip()
    raw_variants = cfg("wakeword", "variants", default=None)
    if raw_variants is None:
        base_variants = list(DEFAULT_WAKE_VARIANTS) if normalize_tr(primary) == DEFAULT_WAKE_WORD else []
        variants = parse_wake_variants(base_variants, primary=primary)
    else:
        variants = parse_wake_variants(raw_variants, primary=primary)

    extra_raw = cfg("wakeword", "phrases", default=DEFAULT_EXTRA_PHRASES) or []
    var_norms = {normalize_tr(v) for v in variants}
    extras: list[str] = []
    seen_extra: set[str] = set()
    for phrase in extra_raw:
        text = str(phrase).strip()
        norm = normalize_tr(text)
        if text and norm and norm not in var_norms and norm not in seen_extra:
            seen_extra.add(norm)
            extras.append(text)
    return primary, variants, extras


def get_wakeword_phrases() -> list[str]:
    """Uyandırma detektörü için tüm aktif ifadeleri (ana + varyantlar + ekler) döndürür."""
    _, variants, extras = get_wakeword_config()
    return [*variants, *extras]


class WakeWordDetector:
    def __init__(self, phrases: Iterable[str] | None = None) -> None:
        if phrases is not None:
            raw = list(phrases)
        else:
            raw = get_wakeword_phrases()
        self.phrases: list[str] = [p.strip() for p in raw if p and p.strip()]
        self._patterns = [re.compile(rf"\b{re.escape(normalize_tr(p))}\b") for p in self.phrases]

    def check(self, text: str) -> tuple[bool, str]:
        raw = str(text or "").strip()
        normed = normalize_tr(raw)
        for pattern in self._patterns:
            m = pattern.search(normed)
            if m:
                start, end = m.span()
                rest = (raw[:start] + " " + raw[end:]).strip()
                rest = re.sub(r"^[,.:;!\s]+|[,.:;!\s]+$", "", rest)
                return True, rest
        return False, text


_SLEEP_NEGATION_RE = re.compile(
    r"\b(uyuma\w*|uyumadan|uyu\s+demeden|uyku\w*\s+(?:moduna\s+)?gecme\w*|uykuya\s+gecme\w*|kapatma\w*)\b"
)


def is_sleep_phrase(text: str, phrases: Iterable[str]) -> bool:
    normed = normalize_tr(text)
    if not normed or _SLEEP_NEGATION_RE.search(normed):
        return False
    for p in phrases:
        np = normalize_tr(str(p or ""))
        if not np:
            continue
        # Çok kelimeli ifadelerde Türkçe ekleri (ör. "uyku moduna") kabul et, tek kelimede tam kelime sınırı uygula
        suffix = r"(?:na|nda|ndan|nu|yla)?" if " " in np else ""
        if re.search(rf"\b{re.escape(np)}{suffix}\b", normed):
            return True
    return False
