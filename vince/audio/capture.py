"""Mikrofon ses yakalama — asyncio tabanlı 16 kHz / 512 frame PCM akışı."""
from __future__ import annotations

import asyncio
import os
import threading
from typing import AsyncIterator

import numpy as np
import sounddevice as sd

from vince.audio import levels

from vince.config import cfg, get_logger

logger = get_logger(__name__)

_PA_REFRESH_LOCK = threading.Lock()

_SKIP_DEVICE_NAMES = frozenset({
    "microsoft sound mapper - input",
    "microsoft sound mapper - output",
    "primary sound capture driver",
    "primary sound driver",
    "birincil ses sürücüsü",
    "birincil ses yakalama sürücüsü",
})


def refresh_audio_devices() -> None:
    """PortAudio cihaz önbelleğini yeniler (USB kulaklık/hoparlör tak-çıkar sonrası güncel liste için)."""
    with _PA_REFRESH_LOCK:
        term = getattr(sd, "_terminate", None)
        init = getattr(sd, "_initialize", None)
        if callable(term) and callable(init):
            try:
                term()
                init()
            except Exception as e:  # noqa: BLE001
                logger.debug("PortAudio yenileme atlandı: %s", e)


def _get_hostapi_names() -> dict[int, str]:
    try:
        apis = sd.query_hostapis()
        return {idx: str(api.get("name") or "") for idx, api in enumerate(apis)}
    except Exception:  # noqa: BLE001
        return {}


def _find_preferred_hostapi(kind: str) -> int:
    """Windows çıkışta gerçek donanım yönlendirmesi için WASAPI'yi, girişte varsayılan API'yi tercih eder."""
    if os.name == "nt" and kind == "output":
        for idx, name in _get_hostapi_names().items():
            if "wasapi" in name.lower():
                return idx
    return _get_default_hostapi()


def _hostapi_rank(hostapi_idx: int, kind: str, api_names: dict[int, str], default_hostapi: int) -> int:
    if os.name == "nt" and kind == "output" and api_names:
        low = api_names.get(hostapi_idx, "").lower()
        if "wasapi" in low:
            return 0
        if "directsound" in low:
            return 1
        if "mme" in low:
            return 2
        if "wdm-ks" in low:
            return 4
        return 3
    return 0 if (default_hostapi >= 0 and hostapi_idx == default_hostapi) else 1


def _get_default_hostapi() -> int:
    try:
        idx = sd.default.hostapi
        return int(idx) if isinstance(idx, int) and idx >= 0 else -1
    except Exception:  # noqa: BLE001
        return -1


def list_audio_devices(refresh: bool = False) -> dict[str, list[str]]:
    """Mevcut mikrofon (inputs) ve hoparlör (outputs) cihaz adlarını döndürür."""
    if refresh:
        refresh_audio_devices()
    try:
        devices = sd.query_devices()
    except Exception as e:  # noqa: BLE001
        logger.warning("Ses cihazları listelenemedi: %s", e)
        return {"inputs": [], "outputs": []}

    in_api = _find_preferred_hostapi("input")
    out_api = _find_preferred_hostapi("output")

    def _collect(chan_key: str, pref_api: int | None) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for dev in devices:
            if dev.get(chan_key, 0) <= 0:
                continue
            if pref_api is not None and pref_api >= 0 and dev.get("hostapi") != pref_api:
                continue
            name = str(dev.get("name") or "").strip()
            if not name:
                continue
            low = name.lower()
            if low in _SKIP_DEVICE_NAMES or low in seen:
                continue
            seen.add(low)
            out.append(name)
        return out

    inputs = _collect("max_input_channels", in_api if in_api >= 0 else None)
    if not inputs:
        inputs = _collect("max_input_channels", None)

    outputs = _collect("max_output_channels", out_api if out_api >= 0 else None)
    if not outputs:
        outputs = _collect("max_output_channels", None)

    return {"inputs": inputs, "outputs": outputs}


def resolve_audio_device_candidates(spec: int | str | None, kind: str) -> list[int]:
    """Cihaz adı veya indeksine uyan tüm aday sounddevice indekslerini öncelik sırasıyla döndürür."""
    if spec is None or (isinstance(spec, str) and not spec.strip()):
        return []
    try:
        devices = sd.query_devices()
    except Exception:  # noqa: BLE001
        return []

    chan_key = "max_input_channels" if kind == "input" else "max_output_channels"
    if isinstance(spec, int) and not isinstance(spec, bool):
        if 0 <= spec < len(devices) and devices[spec].get(chan_key, 0) > 0:
            return [spec]
        logger.warning("Kayıtlı ses cihazı indeksi geçersiz (%s), sistem varsayılanı kullanılacak.", spec)
        return []

    target = str(spec).strip().lower()
    default_hostapi = _get_default_hostapi()
    api_names = _get_hostapi_names()
    candidates = [
        (idx, dev)
        for idx, dev in enumerate(devices)
        if dev.get(chan_key, 0) > 0
    ]
    candidates.sort(
        key=lambda item: (_hostapi_rank(int(item[1].get("hostapi", -1)), kind, api_names, default_hostapi), item[0])
    )

    exact = [idx for idx, dev in candidates if str(dev.get("name") or "").strip().lower() == target]
    if exact:
        return exact
    partial = [
        idx
        for idx, dev in candidates
        if target in str(dev.get("name") or "").strip().lower()
        or (len(str(dev.get("name") or "").strip()) >= 12 and str(dev.get("name") or "").strip().lower() in target)
    ]
    if partial:
        return partial

    logger.warning("Kayıtlı ses cihazı bulunamadı (%s), sistem varsayılanı kullanılacak.", spec)
    return []


def resolve_audio_device(spec: int | str | None, kind: str) -> int | None:
    """Cihaz adı veya indeksini sounddevice indeksine çözer; bulunamazsa None (varsayılan) döner."""
    matches = resolve_audio_device_candidates(spec, kind)
    return matches[0] if matches else None


class AudioCapture:
    def __init__(self) -> None:
        self.sample_rate: int = int(cfg("audio", "sample_rate", default=16000))
        self.chunk_ms: int = int(cfg("audio", "chunk_ms", default=32))
        self.channels: int = int(cfg("audio", "channels", default=1))
        self.device = cfg("audio", "input_device")
        self.chunk_frames = 512 if self.sample_rate == 16000 else int(self.sample_rate * self.chunk_ms / 1000)

        self._queue: asyncio.Queue[np.ndarray] = asyncio.Queue(maxsize=200)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stream: sd.InputStream | None = None
        self._running = False
        self.muted = False

    def _enqueue(self, chunk_i16: np.ndarray) -> None:
        if not self._running:
            return
        if self._queue.full():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            self._queue.put_nowait(chunk_i16)
        except asyncio.QueueFull:
            pass

    def _callback(self, indata: np.ndarray, frames: int, time_info, status) -> None:
        if status:
            logger.debug("sounddevice status: %s", status)
        if self.muted:
            chunk_i16 = np.zeros(frames, dtype=np.int16)
        else:
            chunk_i16 = (indata[:, 0].copy() * 32767).astype(np.int16)
        try:
            levels.update_input(chunk_i16)
        except Exception:  # noqa: BLE001
            pass
        loop = self._loop
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(self._enqueue, chunk_i16)
            except RuntimeError:
                pass

    def start(self, loop: asyncio.AbstractEventLoop | None = None) -> None:
        if self._running:
            return
        if loop is not None:
            self._loop = loop
        else:
            try:
                self._loop = asyncio.get_running_loop()
            except RuntimeError:
                self._loop = None
        dev_candidates = resolve_audio_device_candidates(self.device, "input")
        attempt_list: list[int | None] = [*dev_candidates, None] if dev_candidates else [None]
        logger.info("Mikrofon açılıyor: %d Hz, cihaz=%s", self.sample_rate, self.device or "varsayılan")
        last_err: Exception | None = None
        opened_dev: int | None = None
        for dev_id in attempt_list:
            try:
                stream = sd.InputStream(
                    samplerate=self.sample_rate,
                    blocksize=self.chunk_frames,
                    device=dev_id,
                    channels=self.channels,
                    dtype="float32",
                    callback=self._callback,
                )
                stream.start()
                self._stream = stream
                opened_dev = dev_id
                break
            except Exception as e:  # noqa: BLE001
                last_err = e
                if dev_id is not None:
                    logger.warning("Mikrofon adayı açılamadı (dev=%s, %s): %s", dev_id, self.device, e)
        if self._stream is None:
            assert last_err is not None
            raise last_err
        try:
            info = sd.query_devices(opened_dev, "input") if opened_dev is not None else sd.query_devices(kind="input")
            api_name = _get_hostapi_names().get(int(info.get("hostapi", -1)), "") if isinstance(info, dict) else ""
            dev_name = str(info.get("name") or self.device or "varsayılan") if isinstance(info, dict) else str(self.device or "varsayılan")
            logger.info("🎙️ Mikrofon açıldı: %s [%s, %d Hz]", dev_name, api_name or "default", self.sample_rate)
        except Exception:  # noqa: BLE001
            pass
        self._running = True

    def clear_queue(self) -> int:
        drained = 0
        while True:
            try:
                self._queue.get_nowait()
                drained += 1
            except asyncio.QueueEmpty:
                break
        return drained

    def stop(self) -> None:
        if not self._running or self._stream is None:
            return
        self._running = False
        try:
            self._stream.stop()
            self._stream.close()
        finally:
            self._stream = None
            self._loop = None
            self.clear_queue()
            try:
                levels.reset_input()
            except Exception:  # noqa: BLE001
                pass
        logger.info("Mikrofon durduruldu.")

    async def stream_chunks(self) -> AsyncIterator[np.ndarray]:
        self._loop = asyncio.get_running_loop()
        while self._running:
            try:
                chunk = await asyncio.wait_for(self._queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            yield chunk
