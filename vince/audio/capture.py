"""Mikrofon ses yakalama — asyncio tabanlı 16 kHz / 512 frame PCM akışı."""
from __future__ import annotations

import asyncio
from typing import AsyncIterator

import numpy as np
import sounddevice as sd

from vince.audio import levels

from vince.config import cfg, get_logger

logger = get_logger(__name__)

_SKIP_DEVICE_NAMES = frozenset({
    "microsoft sound mapper - input",
    "microsoft sound mapper - output",
    "primary sound capture driver",
    "primary sound driver",
})


def _get_default_hostapi() -> int:
    try:
        idx = sd.default.hostapi
        return int(idx) if isinstance(idx, int) and idx >= 0 else -1
    except Exception:  # noqa: BLE001
        return -1


def list_audio_devices() -> dict[str, list[str]]:
    """Mevcut mikrofon (inputs) ve hoparlör (outputs) cihaz adlarını döndürür."""
    try:
        devices = sd.query_devices()
    except Exception as e:  # noqa: BLE001
        logger.warning("Ses cihazları listelenemedi: %s", e)
        return {"inputs": [], "outputs": []}

    default_hostapi = _get_default_hostapi()

    def _collect(chan_key: str, only_default_api: bool) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for dev in devices:
            if dev.get(chan_key, 0) <= 0:
                continue
            if only_default_api and default_hostapi >= 0 and dev.get("hostapi") != default_hostapi:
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

    inputs = _collect("max_input_channels", only_default_api=True)
    if not inputs:
        inputs = _collect("max_input_channels", only_default_api=False)

    outputs = _collect("max_output_channels", only_default_api=True)
    if not outputs:
        outputs = _collect("max_output_channels", only_default_api=False)

    return {"inputs": inputs, "outputs": outputs}


def resolve_audio_device(spec: int | str | None, kind: str) -> int | None:
    """Cihaz adı veya indeksini sounddevice indeksine çözer; bulunamazsa None (varsayılan) döner."""
    if spec is None or (isinstance(spec, str) and not spec.strip()):
        return None
    try:
        devices = sd.query_devices()
    except Exception:  # noqa: BLE001
        return None

    chan_key = "max_input_channels" if kind == "input" else "max_output_channels"
    if isinstance(spec, int) and not isinstance(spec, bool):
        if 0 <= spec < len(devices) and devices[spec].get(chan_key, 0) > 0:
            return spec
        logger.warning("Kayıtlı ses cihazı indeksi geçersiz (%s), sistem varsayılanı kullanılacak.", spec)
        return None

    target = str(spec).strip().lower()
    default_hostapi = _get_default_hostapi()
    candidates = [
        (idx, dev)
        for idx, dev in enumerate(devices)
        if dev.get(chan_key, 0) > 0
    ]
    candidates.sort(
        key=lambda item: (0 if (default_hostapi >= 0 and item[1].get("hostapi") == default_hostapi) else 1, item[0])
    )

    for idx, dev in candidates:
        if str(dev.get("name") or "").strip().lower() == target:
            return idx
    for idx, dev in candidates:
        if target in str(dev.get("name") or "").strip().lower():
            return idx

    logger.warning("Kayıtlı ses cihazı bulunamadı (%s), sistem varsayılanı kullanılacak.", spec)
    return None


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
        dev_id = resolve_audio_device(self.device, "input")
        logger.info("Mikrofon açılıyor: %d Hz, cihaz=%s", self.sample_rate, self.device or "varsayılan")
        try:
            self._stream = sd.InputStream(
                samplerate=self.sample_rate,
                blocksize=self.chunk_frames,
                device=dev_id,
                channels=self.channels,
                dtype="float32",
                callback=self._callback,
            )
            self._stream.start()
        except Exception as e:  # noqa: BLE001
            if dev_id is not None:
                logger.warning("Seçili mikrofon açılamadı (%s), sistem varsayılanına dönülüyor: %s", self.device, e)
                self._stream = sd.InputStream(
                    samplerate=self.sample_rate,
                    blocksize=self.chunk_frames,
                    device=None,
                    channels=self.channels,
                    dtype="float32",
                    callback=self._callback,
                )
                self._stream.start()
            else:
                raise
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
