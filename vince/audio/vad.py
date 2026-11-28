"""Hafif, sıfır-bağımlılıklı (NumPy) adaptif konuşma algılayıcı (VAD)."""
from __future__ import annotations

import asyncio
import collections
from typing import AsyncIterator

import numpy as np

from vince.config import cfg, get_logger

logger = get_logger(__name__)


class SileroVAD:
    """
    Adaptif RMS enerji tabanlı VAD (torch/indirme gerektirmez, <1 ms başlar).
    Ortam gürültüsüne otomatik uyum sağlar.
    """

    def __init__(self) -> None:
        self.sample_rate: int = int(cfg("audio", "sample_rate", default=16000))
        self.min_rms: float = float(cfg("vad", "threshold", default=0.015))
        if self.min_rms > 0.2:  # eski Silero 0.5 değeri geldiyse normalize et
            self.min_rms = 0.015
        self.min_speech_ms: int = int(cfg("vad", "min_speech_ms", default=180))
        self.max_silence_ms: int = int(cfg("vad", "max_silence_ms", default=600))
        self.pre_buffer_ms: int = int(cfg("vad", "pre_buffer_ms", default=250))
        self.chunk_ms: int = int(cfg("audio", "chunk_ms", default=32))
        self.max_utterance_s: float = max(1.0, float(cfg("vad", "max_utterance_s", default=3.5)))

    def load(self) -> None:
        logger.info("Adaptif VAD hazır (min_rms=%.3f, max_utt=%.1fs).", self.min_rms, self.max_utterance_s)

    async def iter_utterances(
        self, chunk_stream: AsyncIterator[np.ndarray], max_duration_s: float | None = None
    ) -> AsyncIterator[bytes]:
        min_speech = max(1, int(self.min_speech_ms / self.chunk_ms))
        max_silence = max(1, int(self.max_silence_ms / self.chunk_ms))
        pre_size = max(1, int(self.pre_buffer_ms / self.chunk_ms))
        max_dur = self.max_utterance_s if max_duration_s is None else max(0.5, float(max_duration_s))

        noise_floor = self.min_rms * 0.5
        pre_buf: collections.deque[np.ndarray] = collections.deque(maxlen=pre_size)
        speech_buf: list[np.ndarray] = []
        in_speech = False
        too_long = False
        speech_samples = 0
        speech_cnt = 0
        silence_cnt = 0

        async for chunk in chunk_stream:
            samples = chunk.astype(np.float32) / 32768.0
            rms = float(np.sqrt(np.mean(samples * samples)))
            threshold = max(self.min_rms, noise_floor * 2.6)
            is_speech = rms >= threshold

            if not in_speech:
                # Sessiz ortamda gürültü tabanını yavaşça güncelle
                if rms < threshold:
                    noise_floor = noise_floor * 0.96 + rms * 0.04
                pre_buf.append(chunk)
                if is_speech:
                    speech_cnt += 1
                    if speech_cnt >= min_speech:
                        in_speech = True
                        too_long = False
                        silence_cnt = 0
                        speech_buf = list(pre_buf)
                        speech_samples = sum(len(c) for c in speech_buf)
                else:
                    speech_cnt = 0
            else:
                speech_samples += len(chunk)
                if not too_long:
                    if speech_samples / self.sample_rate > max_dur:
                        too_long = True
                        speech_buf = []
                    else:
                        speech_buf.append(chunk)
                if is_speech:
                    silence_cnt = 0
                else:
                    silence_cnt += 1
                    if silence_cnt >= max_silence:
                        in_speech = False
                        speech_cnt = 0
                        silence_cnt = 0
                        speech_samples = 0
                        pre_buf.clear()
                        chunks = speech_buf
                        speech_buf = []
                        was_too_long = too_long
                        too_long = False
                        if not was_too_long and chunks:
                            combined = np.concatenate(chunks)
                            dur = len(combined) / self.sample_rate
                            if 0.25 <= dur <= max_dur:
                                yield combined.tobytes()
                        await asyncio.sleep(0)
