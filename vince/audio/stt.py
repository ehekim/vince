"""Uyku modu için hafif ses→metin: EVREN ASR (varsa) veya Gemini Flash (tek anahtarla!)."""
from __future__ import annotations

import io
import os
import threading
import time
import wave
from typing import Any

import httpx

from vince.config import cfg, get_logger

logger = get_logger(__name__)

_HALLUCINATIONS = ("altyazı", "izlediğiniz için", "abone ol", "amara.org", "teşekkürler.")
_EVREN_COOLDOWN_S = 180.0
_evren_cooldown_lock = threading.Lock()
_evren_cooldown_until: float = 0.0
_GEMINI_429_COOLDOWN_S = 65.0
_gemini_model_cooldown_lock = threading.Lock()
_gemini_model_cooldown_until: dict[str, float] = {}


def _pcm_to_wav(pcm_bytes: bytes, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def _is_garbage(text: str) -> bool:
    t = text.replace("\u200b", "").replace("\ufeff", "").strip().lower()
    if len(t) < 2:
        return True
    return any(h in t for h in _HALLUCINATIONS) and len(t) < 40


class EvrenSTT:
    BASE_URL = "https://evren-llmapi.ssyz.org.tr/v1"

    def __init__(self) -> None:
        self.model: str = cfg("stt", "evren_model", default="qwen3-asr-1.7b")
        self.language: str = cfg("stt", "language", default="tr")
        self._lock = threading.Lock()
        self._http: httpx.Client | None = None

    def _get_http(self) -> httpx.Client:
        with self._lock:
            if self._http is None:
                self._http = httpx.Client(
                    timeout=httpx.Timeout(connect=2.0, read=3.5, write=2.5, pool=2.0)
                )
            return self._http

    def close(self) -> None:
        with self._lock:
            if self._http is not None:
                try:
                    self._http.close()
                except Exception:  # noqa: BLE001
                    pass
                self._http = None

    @staticmethod
    def has_key() -> bool:
        k = os.environ.get("EVREN_API_KEY", "").strip()
        return bool(k and k != "your_evren_api_key_here")

    @staticmethod
    def is_available() -> bool:
        if not EvrenSTT.has_key():
            return False
        with _evren_cooldown_lock:
            return time.monotonic() >= _evren_cooldown_until

    @staticmethod
    def mark_failed(cooldown_s: float = _EVREN_COOLDOWN_S) -> None:
        global _evren_cooldown_until
        with _evren_cooldown_lock:
            _evren_cooldown_until = max(_evren_cooldown_until, time.monotonic() + max(1.0, float(cooldown_s)))

    @staticmethod
    def mark_ok() -> None:
        global _evren_cooldown_until
        with _evren_cooldown_lock:
            _evren_cooldown_until = 0.0

    @staticmethod
    def reset_cooldown() -> None:
        EvrenSTT.mark_ok()

    def transcribe(self, pcm_bytes: bytes) -> str:
        key = os.environ.get("EVREN_API_KEY", "").strip()
        wav = _pcm_to_wav(pcm_bytes, int(cfg("audio", "sample_rate", default=16000)))
        t0 = time.perf_counter()
        resp = self._get_http().post(
            f"{self.BASE_URL}/audio/transcriptions",
            headers={"Authorization": f"Bearer {key}"},
            files={"file": ("audio.wav", wav, "audio/wav")},
            data={"model": self.model, "language": self.language},
        )
        resp.raise_for_status()
        text = resp.json().get("text", "").strip()
        logger.info("EVREN STT [%.2f sn]: %r", time.perf_counter() - t0, text)
        return text


class GeminiFlashSTT:
    """Ek kurulum gerektirmez — mevcut GEMINI_API_KEY ile uyandırma kelimesini çözer."""

    MODELS = (
        "gemini-3-flash-preview",
        "gemini-3.1-flash-lite",
        "gemini-3.8-flash",
        "gemini-flash-latest",
    )

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._client = None
        self._preferred_model: str | None = None
        self._no_thinking_models: set[str] = set()

    @staticmethod
    def reset_cooldowns() -> None:
        with _gemini_model_cooldown_lock:
            _gemini_model_cooldown_until.clear()

    @staticmethod
    def _mark_rate_limited(model: str, cooldown_s: float = _GEMINI_429_COOLDOWN_S) -> None:
        until = time.monotonic() + max(1.0, float(cooldown_s))
        with _gemini_model_cooldown_lock:
            _gemini_model_cooldown_until[model] = max(_gemini_model_cooldown_until.get(model, 0.0), until)

    def _select_models(self) -> list[str]:
        pref = self._preferred_model
        ordered = [pref, *(m for m in self.MODELS if m != pref)] if pref else list(self.MODELS)
        now = time.monotonic()
        with _gemini_model_cooldown_lock:
            ready = [m for m in ordered if _gemini_model_cooldown_until.get(m, 0.0) <= now]
            if ready:
                return ready
            return sorted(ordered, key=lambda m: _gemini_model_cooldown_until.get(m, 0.0))

    def _get_client(self):
        with self._lock:
            if self._client is None:
                from google import genai
                key = os.environ.get("GEMINI_API_KEY", "").strip()
                self._client = genai.Client(
                    api_key=key,
                    http_options={"api_version": "v1beta", "timeout": 15000},
                )
            return self._client

    @staticmethod
    def _build_generate_config(types_mod, model: str, include_thinking: bool = True):
        if not hasattr(types_mod, "GenerateContentConfig"):
            return None
        kwargs: dict[str, Any] = {
            "temperature": 0.0,
            "max_output_tokens": 32,
        }
        if include_thinking and hasattr(types_mod, "ThinkingConfig"):
            if model.startswith("gemini-3") and hasattr(types_mod, "ThinkingLevel"):
                kwargs["thinking_config"] = types_mod.ThinkingConfig(
                    thinking_level=types_mod.ThinkingLevel.MINIMAL
                )
            else:
                kwargs["thinking_config"] = types_mod.ThinkingConfig(thinking_budget=0)
        return types_mod.GenerateContentConfig(**kwargs)

    @staticmethod
    def _call_generate(client, model: str, contents: list[Any], gen_cfg):
        if gen_cfg is None:
            return client.models.generate_content(model=model, contents=contents)
        try:
            return client.models.generate_content(model=model, contents=contents, config=gen_cfg)
        except TypeError as te:
            msg = str(te).lower()
            if "config" not in msg and "keyword" not in msg:
                raise
            return client.models.generate_content(model=model, contents=contents)

    def transcribe(self, pcm_bytes: bytes) -> str:
        from google.genai import types

        wav = _pcm_to_wav(pcm_bytes, int(cfg("audio", "sample_rate", default=16000)))
        contents = [
            types.Part.from_bytes(data=wav, mime_type="audio/wav"),
            "Sadece bu kısa ses kaydında söylenen Türkçe kelimeleri aynen yaz (örnek: Vince, Uyan, İşimiz Var). Konuşma yoksa tamamen boş bırak.",
        ]
        t0 = time.perf_counter()
        last_err: Exception | None = None
        client = self._get_client()
        for model in self._select_models():
            include_thinking = model not in self._no_thinking_models
            gen_cfg = self._build_generate_config(types, model, include_thinking=include_thinking)
            try:
                resp = self._call_generate(client, model, contents, gen_cfg)
                text = (resp.text or "").replace("\u200b", "").replace("\ufeff", "").strip()
                self._preferred_model = model
                logger.info("Gemini STT [%s, %.2f sn]: %r", model, time.perf_counter() - t0, text)
                return text
            except Exception as e:  # noqa: BLE001
                err_low = str(e).lower()
                if include_thinking and gen_cfg is not None and "thinking" in err_low:
                    self._no_thinking_models.add(model)
                    try:
                        plain_cfg = self._build_generate_config(types, model, include_thinking=False)
                        resp = self._call_generate(client, model, contents, plain_cfg)
                        text = (resp.text or "").replace("\u200b", "").replace("\ufeff", "").strip()
                        self._preferred_model = model
                        logger.info("Gemini STT [%s, %.2f sn]: %r", model, time.perf_counter() - t0, text)
                        return text
                    except Exception as inner_e:  # noqa: BLE001
                        e = inner_e
                        err_low = str(e).lower()
                if any(k in err_low for k in ("429", "resource_exhausted", "quota")):
                    self._mark_rate_limited(model)
                if model == self._preferred_model:
                    self._preferred_model = None
                last_err = e
                logger.debug("Gemini STT (%s) atlandı: %s", model, e)
        raise RuntimeError(f"Gemini STT başarısız: {last_err}")


class STT:
    def __init__(self) -> None:
        self._evren = EvrenSTT()
        self._gemini = GeminiFlashSTT()
        self._closed = threading.Event()

    def load(self) -> None:
        pass

    def close(self) -> None:
        self._closed.set()
        self._evren.close()

    def _is_cancelled(self, cancel_event: threading.Event | None) -> bool:
        return self._closed.is_set() or (cancel_event is not None and cancel_event.is_set())

    def transcribe(self, pcm_bytes: bytes, cancel_event: threading.Event | None = None) -> str:
        if self._is_cancelled(cancel_event):
            return ""
        backends: list[tuple[str, Any]] = []
        if EvrenSTT.is_available():
            backends.append(("evren", self._evren.transcribe))
        backends.append(("gemini", self._gemini.transcribe))
        last: Exception | None = None
        for name, fn in backends:
            if self._is_cancelled(cancel_event):
                return ""
            try:
                text = fn(pcm_bytes)
                if name == "evren":
                    EvrenSTT.mark_ok()
                return "" if _is_garbage(text) else text
            except Exception as exc:  # noqa: BLE001
                last = exc
                if self._is_cancelled(cancel_event):
                    return ""
                if name == "evren":
                    EvrenSTT.mark_failed()
                    logger.warning("EVREN STT hatası (%.0f sn devre dışı): %s", _EVREN_COOLDOWN_S, exc)
                else:
                    logger.warning("STT hatası: %s", exc)
        raise RuntimeError(f"STT başarısız: {last}")
