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


def _resample_pcm16(
    pcm: bytes, src_rate: int, dst_rate: int, prev_sample: int | None = None
) -> tuple[bytes, int | None]:
    """Saf NumPy doğrusal örnekleme (ör. 24 kHz -> 48 kHz WASAPI çıkışı, tıkırtısız)."""
    if not pcm or src_rate <= 0 or dst_rate <= 0 or src_rate == dst_rate:
        if pcm and len(pcm) >= 2:
            last = int(np.frombuffer(pcm[-2:], dtype=np.int16)[0])
            return pcm, last
        return pcm, prev_sample

    usable = (len(pcm) // 2) * 2
    if usable <= 0:
        return b"", prev_sample
    src = np.frombuffer(pcm[:usable], dtype=np.int16).astype(np.float32)
    n_in = len(src)
    n_out = max(1, int(round(n_in * (float(dst_rate) / float(src_rate)))))
    last_val = int(src[-1])

    if prev_sample is not None:
        ext = np.empty(n_in + 1, dtype=np.float32)
        ext[0] = float(prev_sample)
        ext[1:] = src
        x_in = np.arange(n_in + 1, dtype=np.float32)
        x_out = np.linspace(1.0 / max(1, n_out) * n_in, float(n_in), n_out, dtype=np.float32)
        out_f = np.interp(x_out, x_in, ext)
    else:
        x_in = np.arange(n_in, dtype=np.float32)
        x_out = np.linspace(0.0, float(max(0, n_in - 1)), n_out, dtype=np.float32)
        out_f = np.interp(x_out, x_in, src)

    out_i16 = np.clip(np.rint(out_f), -32768, 32767).astype(np.int16)
    return out_i16.tobytes(), last_val


def _describe_output_device(dev_id: int | None) -> tuple[str, str, int]:
    try:
        info = sd.query_devices(dev_id, "output") if dev_id is None else sd.query_devices(dev_id)
        name = str(info.get("name") or "varsayılan")
        sr = int(round(float(info.get("default_samplerate") or OUT_RATE)))
        api_name = ""
        try:
            apis = sd.query_hostapis()
            h_idx = int(info.get("hostapi", -1))
            if 0 <= h_idx < len(apis):
                api_name = str(apis[h_idx].get("name") or "")
        except Exception:  # noqa: BLE001
            pass
        return name, api_name, sr
    except Exception:  # noqa: BLE001
        return str(dev_id or "varsayılan"), "", OUT_RATE


class Speaker:
    def __init__(self, device: int | str | None = None, sample_rate: int = OUT_RATE) -> None:
        self.sample_rate = int(sample_rate)
        self._stream_rate = int(sample_rate)
        self._channels = 1
        self._prev_sample: int | None = None
        self._buf: collections.deque[bytes] = collections.deque()
        self._rem = bytearray()
        self._lock = threading.Lock()
        self._last_audio = 0.0
        dev_id = resolve_audio_device(device, "output")

        def _try_open(target_dev: int | None) -> sd.RawOutputStream:
            dev_name, api_name, native_sr = _describe_output_device(target_dev)
            rates: list[int] = [self.sample_rate]
            if native_sr > 0 and native_sr not in rates:
                rates.append(native_sr)
            if 48000 not in rates:
                rates.append(48000)

            last_err: Exception | None = None
            for sr in rates:
                blk = max(256, int(round(sr * 0.04)))  # 40 ms
                for ch in (1, 2):
                    try:
                        self._stream_rate = sr
                        self._channels = ch
                        st = sd.RawOutputStream(
                            samplerate=sr,
                            channels=ch,
                            dtype="int16",
                            device=target_dev,
                            blocksize=blk,
                            callback=self._callback,
                        )
                        st.start()
                        api_tag = f"{api_name}, " if api_name else ""
                        logger.info("🔊 Hoparlör açıldı: %s [%s%d Hz, %dch]", dev_name, api_tag, sr, ch)
                        return st
                    except Exception as exc:  # noqa: BLE001
                        last_err = exc
            assert last_err is not None
            raise last_err

        try:
            self._stream = _try_open(dev_id)
        except Exception as e:  # noqa: BLE001
            if dev_id is not None:
                logger.warning("Seçili hoparlör açılamadı (%s), sistem varsayılanına dönülüyor: %s", device, e)
                self._stream = _try_open(None)
            else:
                raise

    def _callback(self, outdata: memoryview, frames: int, time_info, status) -> None:
        need_mono = frames * 2
        out = bytearray()
        with self._lock:
            if self._rem:
                take = min(need_mono, len(self._rem))
                out.extend(self._rem[:take])
                del self._rem[:take]
            while len(out) < need_mono and self._buf:
                chunk = self._buf.popleft()
                missing = need_mono - len(out)
                if len(chunk) <= missing:
                    out.extend(chunk)
                else:
                    out.extend(chunk[:missing])
                    self._rem.extend(chunk[missing:])
            if len(out) > 0:
                self._last_audio = time.monotonic()

        has_audio = len(out) > 0
        if len(out) < need_mono:
            out.extend(b"\x00" * (need_mono - len(out)))
        mono_bytes = bytes(out)
        if self._channels == 2:
            mono_arr = np.frombuffer(mono_bytes, dtype=np.int16)
            stereo = np.repeat(mono_arr[:, None], 2, axis=1).reshape(-1)
            outdata[:] = stereo.tobytes()
        else:
            outdata[:] = mono_bytes
        try:
            levels.update_output(mono_bytes if has_audio else b"")
        except Exception:  # noqa: BLE001
            pass

    def play(self, pcm: bytes) -> None:
        if not pcm:
            return
        with self._lock:
            if self._stream_rate != self.sample_rate:
                pcm, self._prev_sample = _resample_pcm16(
                    pcm, self.sample_rate, self._stream_rate, self._prev_sample
                )
            if pcm:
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
            self._prev_sample = None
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
