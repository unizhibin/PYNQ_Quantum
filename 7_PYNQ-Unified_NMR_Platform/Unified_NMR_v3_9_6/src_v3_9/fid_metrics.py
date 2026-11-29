"""Shared toolbox and Auto-Shim FID spectrum/SNR definitions; no hardware I/O."""
import math
import numpy as np
from .runtime_resources import ensure_memory_budget, MIB

MIN_SPECTRAL_SNR = 8.0


class LowSnrError(ValueError):
    """A measured FID is below the requested SNR, including absent signal."""


def validate_noise_range(value, nyquist_hz=None):
    """Validate an explicit [low_Hz, high_Hz]; None means Nyquist for high."""
    if (not isinstance(value, (list, tuple)) or len(value) != 2
            or isinstance(value[0], bool) or not isinstance(value[0], (int, float))
            or not math.isfinite(value[0]) or value[0] < 0):
        raise ValueError('noise_range_hz must be [low_Hz, high_Hz], with a finite low >= 0.')
    low, high = value
    if high is not None and (isinstance(high, bool) or not isinstance(high, (int, float))
                             or not math.isfinite(high) or high <= low):
        raise ValueError('noise_range_hz upper limit must exceed low, or be null for Nyquist.')
    if nyquist_hz is not None and (low >= nyquist_hz or (high is not None and high > nyquist_hz)):
        raise ValueError(f'noise_range_hz must lie below the actual ADC Nyquist limit ({nyquist_hz:g} Hz).')
    return [float(low), None if high is None else float(high)]


def positive(value, name, *, allow_zero=False):
    value = float(value)
    if not math.isfinite(value) or (value < 0 if allow_zero else value <= 0):
        raise ValueError(f'{name} must be finite and {"nonnegative" if allow_zero else "positive"}.')
    return value


def fid_spectrum(signal, fs_hz, *, start_us=100, padding_factor=1, window=False):
    """One-sided magnitude FFT. Padding interpolates bins, not true resolution."""
    fs_hz = positive(fs_hz, 'fs_hz')
    start_us = positive(start_us, 'start_us', allow_zero=True)
    if type(padding_factor) is not int or not 1 <= padding_factor <= 4:
        raise ValueError('padding_factor must be an integer from 1 to 4.')
    source = np.asarray(signal)
    if source.ndim != 1 or np.iscomplexobj(source) or not np.isfinite(source).all():
        raise ValueError('Provide a finite, real, one-dimensional ADC trace.')
    start = int(math.ceil(start_us * fs_hz / 1e6))
    count = len(source) - start
    if count < 16:
        raise ValueError('Too little signal remains after start_us.')
    nfft = count * padding_factor
    if nfft > 1048576:
        raise MemoryError('FFT exceeds 1,048,576 points; reduce acquisition length or padding.')
    ensure_memory_budget(32 * MIB + nfft * 48 + count * 16, label='Notebook FFT')
    signal = source[start:].astype(float, copy=True)
    signal -= np.median(signal)
    if window:
        signal *= np.hanning(count)
    return np.fft.rfftfreq(nfft, 1 / fs_hz) / 1000, np.abs(np.fft.rfft(signal, n=nfft))


def estimate_fwhm(freq_khz, spectrum, *, target_peak_khz=100, peak_half_width_khz=40,
                  baseline_guard_khz=150, noise_range_hz=None, snr_threshold=MIN_SPECTRAL_SNR):
    """Peak/SNR and magnitude-spectrum half-height width, possibly unresolved.

    This is not the absorption-mode linewidth used by Auto-Shim acceptance.
    """
    frequency, amplitude = np.asarray(freq_khz), np.asarray(spectrum)
    if (frequency.ndim != 1 or amplitude.shape != frequency.shape or len(frequency) < 3
            or not np.isfinite(frequency).all() or not np.isfinite(amplitude).all()
            or not np.all(np.diff(frequency) > 0) or np.any(amplitude < 0)):
        raise ValueError('Invalid frequency/spectrum arrays.')
    half = positive(peak_half_width_khz, 'peak_half_width_khz')
    center = positive(target_peak_khz, 'target_peak_khz')
    threshold = positive(snr_threshold, 'snr_threshold')
    indices = np.flatnonzero(np.abs(frequency - center) <= half)
    if len(indices) < 3:
        raise ValueError('Peak search window has too few FFT bins.')
    peak = int(indices[np.argmax(amplitude[indices])])
    if noise_range_hz is None:
        background = (frequency >= baseline_guard_khz) & (np.abs(frequency - center) > half)
        if np.count_nonzero(background) < 16:
            background = (frequency > 0) & (np.abs(frequency - center) > half)
    else:
        low, high = validate_noise_range(noise_range_hz)
        high = frequency[-1]*1000 if high is None else high
        background = (frequency*1000 >= low) & (frequency*1000 <= high)
        if background[peak]:
            raise ValueError('noise_range_hz contains the selected FID peak; choose a noise-only interval.')
    if np.count_nonzero(background) < 16:
        raise ValueError('Not enough background bins to estimate spectral noise.')
    baseline = float(np.median(amplitude[background]))
    height = float(amplitude[peak]) - baseline
    noise = max(float(np.std(amplitude[background])), np.finfo(float).eps)
    if height <= 0:
        raise LowSnrError('No peak above spectral baseline (SNR <= 0).')
    level = baseline + height / 2
    left = right = peak
    while left > indices[0] and amplitude[left - 1] >= level:
        left -= 1
    while right < indices[-1] and amplitude[right + 1] >= level:
        right += 1
    width = None
    if left > indices[0] and right < indices[-1]:
        def crossing(a, b):
            return frequency[a] + (level - amplitude[a]) * (frequency[b] - frequency[a]) / (amplitude[b] - amplitude[a])
        width = float((crossing(right, right + 1) - crossing(left - 1, left)) * 1000)
    edge = peak in (indices[0], indices[-1])
    return dict(peak_khz=float(frequency[peak]), fwhm_hz=width, snr=height / noise,
                peak_at_boundary=edge, usable=height / noise >= threshold and not edge,
                background_median=baseline, background_std=noise,
                background_min_hz=float(frequency[background][0] * 1000),
                background_max_hz=float(frequency[background][-1] * 1000))


def evaluate_fid_snr(signal, fs_hz, *, start_us=100, snr_threshold=MIN_SPECTRAL_SNR,
                     noise_range_hz=None, target_hz=100000):
    if noise_range_hz is not None:
        validate_noise_range(noise_range_hz, fs_hz/2)
    frequency, spectrum = fid_spectrum(signal, fs_hz, start_us=start_us)
    result = estimate_fwhm(frequency, spectrum, target_peak_khz=target_hz/1000,
                          noise_range_hz=noise_range_hz, snr_threshold=snr_threshold)
    if result['snr'] < snr_threshold:
        raise LowSnrError(f"FID SNR {result['snr']:.3g} < {snr_threshold:g}.")
    return result


