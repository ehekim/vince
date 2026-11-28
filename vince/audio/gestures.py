"""Saf NumPy tabanlı akustik jest algılayıcı (çift alkış + parmak şıklatma)."""
from __future__ import annotations

import numpy as np


class GestureDetector:
    """
    Sıfır ek bağımlılıklı (yalnızca NumPy) gerçek zamanlı akustik olay algılayıcı.
    - Alkış (double_clap): 850+ Hz merkez frekanslı, kısa (<130 ms) çift darbe.
    - Parmak şıklatma (snap): 1500+ Hz merkez frekanslı, yüksek tepe/RMS'li tekil (<96 ms) darbe.
    Konuşma ve düşük frekanslı masa vuruşlarını spektral merkez, HF oranı ve süre kısıtıyla eler.
    """

    def __init__(
        self,
        sample_rate: int = 16000,
        sensitivity: float = 0.60,
        clap_min_gap_s: float = 0.14,
        clap_max_gap_s: float = 0.75,
        snap_cooldown_s: float = 0.65,
    ) -> None:
        self.sample_rate = max(8000, int(sample_rate))
        self.clap_min_gap_s = max(0.05, float(clap_min_gap_s))
        self.clap_max_gap_s = max(self.clap_min_gap_s + 0.05, float(clap_max_gap_s))
        self.snap_cooldown_s = max(0.10, float(snap_cooldown_s))

        self._fft_cache: dict[int, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = {}

        # Alkış durumu (ayrı izole durum ve örnek-tabanlı saat)
        self._clap_clock_s: float = 0.0
        self._clap_noise_rms: float = 0.005
        self._clap_prev_rms: float = 0.0
        self._clap_prev_peak: float = 0.0
        self._clap_in_burst: bool = False
        self._clap_onset_s: float = 0.0
        self._clap_chunks: int = 0
        self._clap_quiet_chunks: int = 0
        self._clap_peak_rms: float = 0.0
        self._clap_rejected: bool = False
        self._last_clap_s: float = 0.0
        self._clap_cooldown_until: float = 0.0

        # Parmak şıklatma durumu (ayrı izole durum ve örnek-tabanlı saat)
        self._snap_clock_s: float = 0.0
        self._snap_noise_rms: float = 0.004
        self._snap_prev_rms: float = 0.0
        self._snap_prev_peak: float = 0.0
        self._snap_in_burst: bool = False
        self._snap_chunks: int = 0
        self._snap_quiet_chunks: int = 0
        self._snap_peak_rms: float = 0.0
        self._snap_rejected: bool = False
        self._snap_cooldown_until: float = 0.0

        self.set_sensitivity(sensitivity)

    def set_sensitivity(self, sensitivity: float) -> None:
        s = min(0.95, max(0.20, float(sensitivity)))
        self.sensitivity = s
        self.clap_min_peak = 0.24 - 0.17 * s
        self.clap_min_rms = 0.036 - 0.025 * s
        self.snap_min_peak = 0.19 - 0.14 * s
        self.snap_min_rms = 0.026 - 0.018 * s
        self.jump_mult = 4.2 - 1.6 * s

    def reset_transient(self) -> None:
        """Aktif patlama ve ön-örnek tamponlarını sıfırlar (hoparlör çalarken yalancı tetiği önler)."""
        self._clap_in_burst = False
        self._clap_chunks = 0
        self._clap_quiet_chunks = 0
        self._clap_peak_rms = 0.0
        self._clap_rejected = False
        self._clap_prev_rms = 0.0
        self._clap_prev_peak = 0.0

        self._snap_in_burst = False
        self._snap_chunks = 0
        self._snap_quiet_chunks = 0
        self._snap_peak_rms = 0.0
        self._snap_rejected = False
        self._snap_prev_rms = 0.0
        self._snap_prev_peak = 0.0

    @staticmethod
    def _to_float(chunk: np.ndarray) -> np.ndarray:
        arr = np.asarray(chunk)
        if arr.ndim > 1:
            arr = arr[:, 0]
        if np.issubdtype(arr.dtype, np.integer):
            return arr.astype(np.float32) / 32768.0
        return arr.astype(np.float32, copy=False)

    def _fft_params(self, n: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        cached = self._fft_cache.get(n)
        if cached is not None:
            return cached
        win = np.hanning(n).astype(np.float32)
        freqs = np.fft.rfftfreq(n, d=1.0 / self.sample_rate)
        all_mask = (freqs >= 80.0) & (freqs <= 7500.0)
        clap_hf_mask = (freqs >= 900.0) & (freqs <= 7500.0)
        snap_hf_mask = (freqs >= 1800.0) & (freqs <= 7500.0)
        cached = (win, freqs, all_mask, clap_hf_mask, snap_hf_mask)
        self._fft_cache[n] = cached
        return cached

    @staticmethod
    def _energy(x: np.ndarray) -> tuple[float, float]:
        rms = float(np.sqrt(np.mean(x * x)))
        peak = float(np.max(np.abs(x)))
        return rms, peak

    def _spectral(self, x: np.ndarray, rms: float, peak: float) -> tuple[float, float, float, float, float]:
        n = len(x)
        crest = peak / (rms + 1e-6)
        q = n // 4
        if q >= 4:
            blocks = x[: q * 4].reshape(4, q)
            sub_rms = np.sqrt(np.mean(blocks * blocks, axis=1))
            sub_ratio = float(np.max(sub_rms) / (float(np.min(sub_rms)) + 1e-4))
        else:
            sub_ratio = 1.0

        win, freqs, all_mask, clap_hf_mask, snap_hf_mask = self._fft_params(n)
        power = np.abs(np.fft.rfft(x * win)) ** 2
        e_all = float(np.sum(power[all_mask])) + 1e-12
        centroid_hz = float(np.sum(freqs[all_mask] * power[all_mask]) / e_all)
        clap_hf_ratio = float(np.sum(power[clap_hf_mask]) / e_all)
        snap_hf_ratio = float(np.sum(power[snap_hf_mask]) / e_all)
        return crest, sub_ratio, centroid_hz, clap_hf_ratio, snap_hf_ratio

    def _analyze(self, x: np.ndarray) -> tuple[float, float, float, float, float, float, float]:
        n = len(x)
        if n < 16:
            return 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0
        rms, peak = self._energy(x)
        crest, sub_ratio, centroid_hz, clap_hf_ratio, snap_hf_ratio = self._spectral(x, rms, peak)
        return rms, peak, crest, sub_ratio, centroid_hz, clap_hf_ratio, snap_hf_ratio

    def detect_clap(self, chunk: np.ndarray) -> str | None:
        """Tek alkışta 'clap', aralıktaki ikinci alkışta 'double_clap', aksi halde None döner."""
        x = self._to_float(chunk)
        n = len(x)
        if n < 16:
            return None

        chunk_dur = n / self.sample_rate
        self._clap_clock_s += chunk_dur
        now = self._clap_clock_s

        rms, peak = self._energy(x)
        gate_rms = max(self.clap_min_rms, self._clap_noise_rms * self.jump_mult)
        result: str | None = None

        if not self._clap_in_burst:
            if rms < gate_rms:
                self._clap_noise_rms = max(0.002, self._clap_noise_rms * 0.95 + rms * 0.05)

            if (
                now >= self._clap_cooldown_until
                and peak >= self.clap_min_peak
                and rms >= gate_rms
                and (rms > self._clap_prev_rms * 1.6 or peak > self._clap_prev_peak * 1.8)
            ):
                crest, sub_ratio, centroid_hz, clap_hf_ratio, _ = self._spectral(x, rms, peak)
                if clap_hf_ratio >= 0.35 and centroid_hz >= 850.0 and (crest >= 2.1 or sub_ratio >= 2.6):
                    self._clap_in_burst = True
                    self._clap_onset_s = now
                    self._clap_chunks = 1
                    self._clap_quiet_chunks = 0
                    self._clap_peak_rms = rms
                    self._clap_rejected = False
        else:
            self._clap_chunks += 1
            if rms > self._clap_peak_rms:
                self._clap_peak_rms = rms

            decayed = (rms < self._clap_peak_rms * 0.45) or (rms < self.clap_min_rms)
            if decayed:
                self._clap_quiet_chunks += 1
            else:
                self._clap_quiet_chunks = 0

            active_chunks = self._clap_chunks - self._clap_quiet_chunks
            if active_chunks > 4:
                self._clap_rejected = True

            if self._clap_quiet_chunks >= 2:
                rejected = self._clap_rejected
                onset_s = self._clap_onset_s
                self._clap_in_burst = False
                self._clap_chunks = 0
                self._clap_quiet_chunks = 0
                self._clap_peak_rms = 0.0
                self._clap_rejected = False

                if not rejected:
                    if (
                        self._last_clap_s > 0.0
                        and self.clap_min_gap_s <= (onset_s - self._last_clap_s) <= self.clap_max_gap_s
                    ):
                        self._last_clap_s = 0.0
                        self._clap_cooldown_until = now + 1.2
                        result = "double_clap"
                    else:
                        self._last_clap_s = onset_s
                        result = "clap"

        self._clap_prev_rms = rms
        self._clap_prev_peak = peak
        return result

    def feed_clap(self, chunk: np.ndarray) -> bool:
        """Çift alkış algılandığında True döner."""
        return self.detect_clap(chunk) == "double_clap"

    def feed_snap(self, chunk: np.ndarray) -> bool:
        """Keskin, yüksek frekanslı tek parmak şıklatması algılandığında True döner."""
        x = self._to_float(chunk)
        n = len(x)
        if n < 16:
            return False

        chunk_dur = n / self.sample_rate
        self._snap_clock_s += chunk_dur
        now = self._snap_clock_s

        rms, peak = self._energy(x)
        gate_rms = max(self.snap_min_rms, self._snap_noise_rms * self.jump_mult)
        detected = False

        if not self._snap_in_burst:
            if rms < gate_rms:
                self._snap_noise_rms = max(0.002, self._snap_noise_rms * 0.95 + rms * 0.05)

            if (
                now >= self._snap_cooldown_until
                and peak >= self.snap_min_peak
                and rms >= gate_rms
                and (peak > self._snap_prev_peak * 1.9 or rms > self._snap_prev_rms * 1.8)
            ):
                crest, sub_ratio, centroid_hz, _, snap_hf_ratio = self._spectral(x, rms, peak)
                if snap_hf_ratio >= 0.38 and centroid_hz >= 1500.0 and (crest >= 2.4 or sub_ratio >= 3.0):
                    self._snap_in_burst = True
                    self._snap_chunks = 1
                    self._snap_quiet_chunks = 0
                    self._snap_peak_rms = rms
                    self._snap_rejected = False
        else:
            self._snap_chunks += 1
            if rms > self._snap_peak_rms:
                self._snap_peak_rms = rms

            decayed = (rms < self._snap_peak_rms * 0.40) or (rms < self.snap_min_rms)
            if decayed:
                self._snap_quiet_chunks += 1
            else:
                self._snap_quiet_chunks = 0
                _, _, centroid_hz, _, _ = self._spectral(x, rms, peak)
                if centroid_hz < 1100.0:
                    self._snap_rejected = True

            active_chunks = self._snap_chunks - self._snap_quiet_chunks
            if active_chunks > 3:
                self._snap_rejected = True

            if self._snap_quiet_chunks >= 2:
                rejected = self._snap_rejected
                self._snap_in_burst = False
                self._snap_chunks = 0
                self._snap_quiet_chunks = 0
                self._snap_peak_rms = 0.0
                self._snap_rejected = False

                if not rejected:
                    self._snap_cooldown_until = now + self.snap_cooldown_s
                    detected = True

        self._snap_prev_rms = rms
        self._snap_prev_peak = peak
        return detected
