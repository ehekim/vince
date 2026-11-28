"""Arayüz görselleştirmesi için canlı ses seviyeleri (hoparlör spektrumu + mikrofon RMS).

Speaker ve AudioCapture callback'leri buraya yazar, arayüz köprüsü buradan okur.
Thread-safe: sadece atomik liste/float atamaları yapılır.
"""
from __future__ import annotations

import numpy as np

BANDS = 48

_out_bands: list[float] = [0.0] * BANDS
_out_rms: float = 0.0
_in_rms: float = 0.0
_window_cache: dict[int, np.ndarray] = {}
_band_slices_cache: dict[int, tuple[tuple[int, int], ...]] = {}


def _band_slices(n_bins: int) -> tuple[tuple[int, int], ...]:
    cached = _band_slices_cache.get(n_bins)
    if cached is not None:
        return cached
    # Logaritmik frekans bantları (konuşma bölgesi daha detaylı görünsün)
    edges = np.clip(
        np.logspace(np.log10(2), np.log10(max(3, n_bins - 1)), BANDS + 1).astype(int),
        1,
        n_bins - 1,
    )
    slices = tuple((int(edges[i]), max(int(edges[i]) + 1, int(edges[i + 1]))) for i in range(BANDS))
    _band_slices_cache[n_bins] = slices
    return slices


def reset_output() -> None:
    global _out_bands, _out_rms
    _out_bands = [0.0] * BANDS
    _out_rms = 0.0


def reset_input() -> None:
    global _in_rms
    _in_rms = 0.0


def update_output(pcm: bytes) -> None:
    """Hoparlöre o anda giden PCM (int16) bloğundan spektrum çıkarır."""
    global _out_bands, _out_rms
    if not pcm:
        _out_bands = [b * 0.82 for b in _out_bands]
        _out_rms *= 0.82
        return
    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    n = len(samples)
    if n < 64:
        return
    win = _window_cache.get(n)
    if win is None:
        win = np.hanning(n).astype(np.float32)
        _window_cache[n] = win
    spec = np.abs(np.fft.rfft(samples * win))
    slices = _band_slices(len(spec))
    raw_bands = np.array([spec[lo:hi].mean() for lo, hi in slices], dtype=np.float32)
    bands = np.clip(np.log1p(raw_bands * 6.0) / 2.2, 0.0, 1.0)
    # Yumuşatma: hızlı yükselme, yavaş düşme
    _out_bands = [max(float(b), prev * 0.80) for b, prev in zip(bands, _out_bands)]
    _out_rms = max(float(np.sqrt(np.mean(samples * samples))) * 3.2, _out_rms * 0.80)


def update_input(chunk_i16: np.ndarray) -> None:
    global _in_rms
    s = chunk_i16.astype(np.float32) / 32768.0
    _in_rms = max(float(np.sqrt(np.mean(s * s))) * 6.0, _in_rms * 0.85)


def snapshot() -> dict:
    return {
        "bands": [round(min(1.0, b), 3) for b in _out_bands],
        "out": round(min(1.0, _out_rms), 3),
        "in": round(min(1.0, _in_rms), 3),
    }
