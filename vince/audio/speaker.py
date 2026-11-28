"""Bloklamayan (callback tabanlı) 24 kHz 16-bit PCM hoparlör çıkışı."""
from __future__ import annotations

import collections
import threading
import time

import numpy as np
import sounddevice as sd

from vince.audio import levels
from vince.audio.capture import resolve_audio_device
from vince.config import cfg, get_logger

logger = get_logger(__name__)

OUT_RATE = 24000

_CUE_SPECS: dict[str, list[tuple[float, float]]] = {
    "wake": [(523.25, 0.055), (659.25, 0.075)],
    "work": [(440.0, 0.055), (554.37, 0.055), (880.0, 0.090)],
    "snap": [(880.0, 0.025), (1174.66, 0.035)],
    "sleep": [(587.33, 0.055), (440.0, 0.075)],
    "alarm": [(880.0, 0.080), (0.0, 0.040), (1174.66, 0.080), (0.0, 0.040), (1318.5, 0.110)],
}
_CUE_AMPS: dict[str, float] = {
    "wake": 0.16,
    "work": 0.18,
    "snap": 0.15,
    "sleep": 0.14,
    "alarm": 0.22,
}
_CUE_CACHE: dict[tuple[str, int], bytes] = {}


def synthesize_cue(kind: str, sample_rate: int = OUT_RATE) -> bytes:
    """NumPy ile zarif, kısa 16-bit PCM geri bildirim sesi üretir."""
    key = (str(kind), int(sample_rate))
    cached = _CUE_CACHE.get(key)
    if cached is not None:
        return cached
    notes = _CUE_SPECS.get(key[0])
    if not notes:
        return b""

    amp = _CUE_AMPS.get(key[0], 0.16)
    parts: list[np.ndarray] = []
    fade_target = int(sample_rate * 0.008)
    for freq, dur_s in notes:
        n = max(1, int(sample_rate * dur_s))
        if freq <= 0.0:
            parts.append(np.zeros(n, dtype=np.float32))
            continue
        t = np.arange(n, dtype=np.float32) / float(sample_rate)
        wave = np.sin(2.0 * np.pi * freq * t) + 0.18 * np.sin(2.0 * np.pi * (2.0 * freq) * t)
        fade_n = min(n // 4, fade_target)
        if fade_n > 0:
            ramp = 0.5 * (1.0 - np.cos(np.pi * np.arange(fade_n, dtype=np.float32) / float(fade_n)))
            wave[:fade_n] *= ramp
            wave[-fade_n:] *= ramp[::-1]
        parts.append((wave * (amp / 1.18)).astype(np.float32))

    pcm_f = np.clip(np.concatenate(parts), -1.0, 1.0)
    raw = (pcm_f * 32767.0).astype(np.int16).tobytes()
    _CUE_CACHE[key] = raw
    return raw


class Speaker:
    def __init__(self, device: int | str | None = None, sample_rate: int = OUT_RATE) -> None:
        self.sample_rate = int(sample_rate)
        self._buf: collections.deque[bytes] = collections.deque()
        self._rem = bytearray()
        self._lock = threading.Lock()
        self._last_audio = 0.0
        dev_id = resolve_audio_device(device, "output")
        try:
            self._stream = sd.RawOutputStream(
                samplerate=sample_rate,
                channels=1,
                dtype="int16",
                device=dev_id,
                blocksize=960,  # 40 ms @ 24 kHz
                callback=self._callback,
            )
            self._stream.start()
        except Exception as e:  # noqa: BLE001
            if dev_id is not None:
                logger.warning("Seçili hoparlör açılamadı (%s), sistem varsayılanına dönülüyor: %s", device, e)
                self._stream = sd.RawOutputStream(
                    samplerate=sample_rate,
                    channels=1,
                    dtype="int16",
                    device=None,
                    blocksize=960,  # 40 ms @ 24 kHz
                    callback=self._callback,
                )
                self._stream.start()
            else:
                raise

    def _callback(self, outdata: memoryview, frames: int, time_info, status) -> None:
        need = frames * 2
        out = bytearray()
        with self._lock:
            if self._rem:
                take = min(need, len(self._rem))
                out.extend(self._rem[:take])
                del self._rem[:take]
            while len(out) < need and self._buf:
                chunk = self._buf.popleft()
                missing = need - len(out)
                if len(chunk) <= missing:
                    out.extend(chunk)
                else:
                    out.extend(chunk[:missing])
                    self._rem.extend(chunk[missing:])
            if len(out) > 0:
                self._last_audio = time.monotonic()

        has_audio = len(out) > 0
        if len(out) < need:
            out.extend(b"\x00" * (need - len(out)))
        outdata[:] = out
        try:
            levels.update_output(bytes(out) if has_audio else b"")
        except Exception:  # noqa: BLE001
            pass

    def play(self, pcm: bytes) -> None:
        if not pcm:
            return
        with self._lock:
            self._buf.append(pcm)
            self._last_audio = time.monotonic()

    def play_cue(self, kind: str) -> None:
        if not bool(cfg("audio", "sfx_enabled", default=True)):
            return
        pcm = synthesize_cue(kind, self.sample_rate)
        if pcm:
            self.play(pcm)

    def interrupt(self) -> None:
        with self._lock:
            self._buf.clear()
            self._rem.clear()
            self._last_audio = 0.0

    def is_speaking(self, tail_s: float = 0.0) -> bool:
        with self._lock:
            if self._buf or self._rem:
                return True
            last = self._last_audio
        return last > 0.0 and (time.monotonic() - last) < tail_s

    def close(self) -> None:
        self.interrupt()
        try:
            self._stream.stop()
            self._stream.close()
        finally:
            try:
                levels.reset_output()
            except Exception:  # noqa: BLE001
                pass
