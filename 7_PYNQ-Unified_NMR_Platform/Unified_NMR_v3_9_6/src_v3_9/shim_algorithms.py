# ----------------------------------------------------------------------------------
# Authors: Yitian Chen, Zhibin Zhao, Yichao Peng
# Affiliation: Institut für Intelligente Sensorik und Theoretische Elektrotechnik (IIS), University of Stuttgart, Germany
# Release date: 2026.07.01
# Software release: Unified NMR / MRI Control Software v3.6
# ----------------------------------------------------------------------------------

"""Time-domain shim feedback and bounded search over integer DAC settings."""

from __future__ import annotations

import numpy as np
from scipy.fft import next_fast_len, rfft, rfftfreq
from scipy.optimize import least_squares, minimize
from scipy.signal import hilbert
from .runtime_resources import ensure_memory_budget, MIB
from .fid_metrics import LowSnrError


DAC_MIN = 0
DAC_MAX = 4095
SHIM_CHANNEL_NAMES = {0: 'Y', 1: 'X', 2: '2XY', 3: 'X²Y²',
                      4: 'Z²', 5: 'Z', 6: 'YZ', 7: 'XZ'}


class DacSpace:
    """Convert between optimizer coordinates and integer DAC candidates."""

    def __init__(self, bounds):
        self.low, self.high = np.array(bounds, dtype=int).T
        self.span = self.high - self.low

    def encode(self, dacs):
        dacs = np.clip(dacs, self.low, self.high)
        return (dacs - self.low) / np.maximum(self.span, 1)

    def decode(self, coordinates):
        return np.rint(self.low + np.clip(coordinates, 0, 1) * self.span).astype(int)


def _fid_window(samples, fs_hz, start_us):
    if not np.isfinite(fs_hz) or fs_hz <= 0:
        raise ValueError('Invalid FID sample rate.')
    if not np.isfinite(start_us) or start_us < 0:
        raise ValueError('T2* start must be finite and nonnegative.')

    # Crop before any processing so the switching transient cannot bleed into the fit.
    start = int(np.ceil(start_us * 1e-6 * fs_hz))
    fid = np.asarray(samples, dtype=float)
    if fid.ndim != 1 or fid.size - start < 128:
        raise ValueError('Too few FID samples after T2* start. Reduce the start delay or extend RX.')
    fid = fid[start:]
    if not np.all(np.isfinite(fid)):
        raise ValueError('FID contains non-finite samples in the fit window.')
    return fid


def _fid_envelope(fid):
    ensure_memory_budget(32 * MIB + 128 * fid.size, label='FID envelope')
    pad = min(fid.size // 2, 1024)
    signal = np.pad(fid - np.median(fid), pad, mode='reflect')
    return np.abs(hilbert(signal)[pad:-pad])


def measure_fid_area(samples, fs_hz: float, start_us: float) -> float:
    """Integrate the DC-corrected FID magnitude envelope in mV·ms."""
    envelope = _fid_envelope(_fid_window(samples, fs_hz, start_us))
    area = float(np.sum(envelope[:-1] + envelope[1:]) * 500 / fs_hz)
    if not np.isfinite(area) or area <= 0:
        raise ValueError('No usable FID area.')
    return area


def _absorption_peak(fid, fs_hz, peak_hz, peak_span_hz):
    nfft = next_fast_len(8 * fid.size)
    ensure_memory_budget(32 * MIB + 64 * nfft + 32 * fid.size, label='FID linewidth FFT')
    spectrum = rfft(fid - np.mean(fid), n=nfft)
    freqs = rfftfreq(nfft, 1 / fs_hz)
    magnitude = np.abs(spectrum)
    lo, hi = 1, len(freqs)
    if peak_hz:
        lo = max(lo, np.searchsorted(freqs, peak_hz - peak_span_hz))
        hi = np.searchsorted(freqs, peak_hz + peak_span_hz, side='right')
    if hi <= lo:
        raise ValueError('FWHM peak search window is outside the measured spectrum.')
    peak = lo + np.argmax(magnitude[lo:hi])
    peak_amp = magnitude[peak]
    if not np.isfinite(peak_amp) or peak_amp <= 8 * np.median(magnitude[1:]):
        raise ValueError('FWHM reference peak does not stand above the spectral background.')
    absorption = (spectrum * np.exp(-1j * np.angle(spectrum[peak]))).real
    return freqs, absorption, peak, peak_amp


def _width_at_height(freqs, absorption, peak, height):
    left = np.flatnonzero(absorption[:peak] <= height)
    right = np.flatnonzero(absorption[peak + 1:] <= height)
    if not len(left) or not len(right):
        raise ValueError('The peak does not have two crossings at this height.')
    a = left[-1]
    b = peak + 1 + right[0]
    f_left = np.interp(height, absorption[a:a + 2], freqs[a:a + 2])
    f_right = np.interp(height, absorption[b - 1:b + 1][::-1], freqs[b - 1:b + 1][::-1])
    width = float(f_right - f_left)
    if not np.isfinite(width) or width <= 0:
        raise ValueError('Linewidth could not be resolved.')
    return width


def measure_fwhm_hz(samples, fs_hz, start_us, peak_hz=0, peak_span_hz=5000):
    """Measure the half-height width of a phased, isolated spectral peak."""
    fid = _fid_window(samples, fs_hz, start_us)
    freqs, absorption, peak, amplitude = _absorption_peak(fid, fs_hz, peak_hz, peak_span_hz)
    return _width_at_height(freqs, absorption, peak, amplitude / 2)


def measure_lineshape(samples, fs_hz, start_us, peak_hz=0, peak_span_hz=5000):
    """Return the reference peak frequency and widths at 50%, 0.55% and 0.11%."""
    fid = _fid_window(samples, fs_hz, start_us)
    freqs, absorption, peak, amplitude = _absorption_peak(fid, fs_hz, peak_hz, peak_span_hz)
    tail = fid[-max(32, fid.size // 10):]
    # A coherent tail raises this conservative estimate as well as white noise.
    sigma = 1.4826 * np.median(np.abs(tail - np.median(tail))) * np.sqrt(fid.size / 2)
    widths = {}
    for percent in (50, 0.55, 0.11):
        height = percent / 100 * amplitude
        if percent < 50 and height <= 5 * sigma:
            widths[percent] = None
            continue
        try:
            widths[percent] = _width_at_height(freqs, absorption, peak, height)
        except ValueError:
            widths[percent] = None
    return float(freqs[peak]), widths


def measure_t2star_ms(samples, fs_hz: float, start_us: float) -> float:
    """Estimate effective T2* from a real, single-window FID on ADC channel 0."""
    fid = _fid_window(samples, fs_hz, start_us)
    envelope = _fid_envelope(fid)
    block_size = max(8, fid.size // 512)
    blocks = envelope[:fid.size // block_size * block_size].reshape(-1, block_size)
    medians = np.median(blocks, axis=1)[1:-1]
    scale = np.percentile(medians, 90)
    if scale <= 0:
        raise ValueError('No usable FID signal after T2* start.')

    y = medians / scale
    # Dimensionless time keeps the decay fit well scaled for different sample rates.
    t = np.linspace(0, 1, y.size)
    duration_ms = (y.size - 1) * block_size / fs_hz * 1000

    def residual(params):
        amplitude, rate, floor = params
        return np.hypot(amplitude * np.exp(-rate * t), floor) - y

    floor_guess = np.median(y[-max(3, y.size // 10):])
    amplitude_guess = max(0.2, np.median(y[:3]) - floor_guess)
    above_half = t[y > floor_guess + amplitude_guess / 2]
    half_time = max(t[1], np.max(above_half, initial=0))
    rate_guess = np.clip(np.log(2) / half_time, 0.2, y.size / 2)
    fit = least_squares(residual, [amplitude_guess, rate_guess, floor_guess],
                        bounds=([0, 0, 0], [np.inf, y.size, np.inf]),
                        loss='soft_l1', f_scale=0.05)
    amplitude, rate, floor = fit.x
    decay = amplitude * -np.expm1(-rate)
    scatter = np.median(np.abs(fit.fun))
    if (not fit.success or rate < 0.2 or rate > y.size / 3
            or amplitude <= max(floor, 0.1)
            or decay <= max(4 * scatter, 0.1)
            or scatter > 0.15 * amplitude):
        raise ValueError('T2* fit is unresolved. Check the FID, start delay and RX duration.')
    return float(duration_ms / rate)


def golden_section_search(measure, low: int, high: int, current: int,
                          max_iter: int, target_ms: float) -> tuple[int, float]:
    """Maximize measured T2* on a single channel, including the starting value."""
    space = DacSpace([(low, high)])
    current = int(np.clip(current, low, high))
    scores = {current: measure(current)}
    best = current
    ratio = (np.sqrt(5) - 1) / 2
    lower, upper = 0.0, 1.0

    def score(coordinate):
        nonlocal best
        value = int(space.decode([coordinate])[0])
        if value not in scores:
            scores[value] = measure(value)
        if scores[value] > scores[best]:
            best = value
        return scores[value]

    for _ in range(max_iter):
        if target_ms and scores[best] >= target_ms:
            break
        lower_dac, upper_dac = space.decode(np.array([[lower], [upper]])).ravel()
        if upper_dac - lower_dac <= 2:
            for value in range(lower_dac, upper_dac + 1):
                score(space.encode([value])[0])
            break
        left = upper - ratio * (upper - lower)
        right = lower + ratio * (upper - lower)
        if score(left) < score(right):
            lower = left
        else:
            upper = right
    if not target_ms or scores[best] < target_ms:
        score(lower)
        if not target_ms or scores[best] < target_ms:
            score(upper)
    return best, scores[best]


def auto_cali_golden(measure, set_dac, order, init_params, search_range,
                     max_iter, target_ms, settle, progress_callback, *,
                     locked_channels=None, on_channel_locked=None):
    """Run a normalized Golden Section search within each channel's DAC bounds."""
    bounds_by_channel = dict(zip(order, search_range))
    locked_channels = {} if locked_channels is None else locked_channels
    t2_ms = None

    for index, (channel, (low, high)) in enumerate(bounds_by_channel.items(), 1):
        if channel in locked_channels:
            continue
        current = init_params[channel]
        last_snr_valid_value = None

        def evaluate(value):
            nonlocal last_snr_valid_value
            set_dac(channel, value)
            settle()
            score = measure((channel,))
            last_snr_valid_value = value
            return score

        # Establish a verified rollback point before clipping an out-of-range
        # starting DAC. Never pre-clamp other channels before their own search.
        if not low <= current <= high:
            evaluate(current)
        try:
            best, t2_ms = golden_section_search(
                evaluate, low, high, current, max_iter, target_ms)
        except LowSnrError as exc:
            if last_snr_valid_value is None:
                raise  # No trustworthy baseline: do not invent a recovery DAC.
            set_dac(channel, last_snr_valid_value)
            locked_channels[channel] = last_snr_valid_value
            if on_channel_locked is not None:
                on_channel_locked(channel, last_snr_valid_value, str(exc))
            settle()
            # Reacquire at the restored setting (including Larmor calibration).
            # If recovery fails, stop rather than advancing to another channel.
            t2_ms = measure((channel,))
        else:
            set_dac(channel, best)
        progress_callback(index, len(order), t2_ms)
        if target_ms and t2_ms >= target_ms:
            break
    return measure(tuple(order)) if t2_ms is None else t2_ms


def nelder_mead_optimize(measure, set_dac, channels, init_params, search_range,
                         max_iter, target_ms, settle, progress_callback):
    """Maximize T2* with a bounded simplex and retain the best measured point."""
    space = DacSpace(search_range)
    free = space.span > 0
    starting_point = space.encode([init_params[ch] for ch in channels])
    initial = starting_point[free]
    spans = space.span[free]
    simplex = np.tile(initial, (len(initial) + 1, 1))
    for i, value in enumerate(initial):
        direction = 1 if value <= 0.5 else -1
        simplex[i + 1, i] = np.clip(value + direction * max(0.25, 1 / spans[i]), 0, 1)

    scores = {}
    best = None

    class TargetReached(Exception):
        pass

    def cost(params):
        nonlocal best
        coordinates = starting_point.copy()
        coordinates[free] = params
        candidate = tuple(map(int, space.decode(coordinates)))
        if candidate not in scores:
            for channel, value in zip(channels, candidate):
                set_dac(channel, value)
            settle()
            scores[candidate] = measure(channels)
        if best is None or scores[candidate] > scores[best]:
            best = candidate
        if target_ms and scores[best] >= target_ms:
            raise TargetReached
        return -scores[candidate]

    iteration = 0

    def progress(_):
        nonlocal iteration
        iteration += 1
        progress_callback(iteration, max_iter, scores[best])

    try:
        if len(initial):
            minimize(cost, initial, method='Nelder-Mead', callback=progress,
                     bounds=[(0, 1)] * len(initial),
                     options={'initial_simplex': simplex, 'maxiter': max_iter,
                              'xatol': 0.5 / max(spans), 'fatol': 0.01})
        else:
            cost(initial)
    except TargetReached:
        pass
    for channel, value in zip(channels, best):
        set_dac(channel, value)
    progress_callback(min(iteration + 1, max_iter), max_iter, scores[best])
    return scores[best]


def measure_fwhm_czt(
    time_data: np.ndarray,
    fs: float,
    anchor_freq: float = 100e3,
    wide_bw: float = 100e3,
    zoom_bw: float = 2e3,
    zoom_pts: int = 1024,
) -> tuple[float, float, float]:
    """
    Estimate FWHM via a two-stage Chirp Z-Transform.

    Returns (fwhm_hz, baseline_width_hz, peak_amplitude).
    Uses scipy.signal.zoom_fft for the zoom stage.
    """
    from scipy.signal import zoom_fft

    n = len(time_data)

    # Stage 1 – wide band FFT to locate peak
    wide_freqs = np.linspace(
        max(0, anchor_freq - wide_bw / 2),
        anchor_freq + wide_bw / 2,
        512,
    )
    spectrum_wide = np.abs(zoom_fft(time_data, [wide_freqs[0], wide_freqs[-1]], m=512, fs=fs))
    peak_idx = np.argmax(spectrum_wide)
    peak_freq = wide_freqs[peak_idx]

    # Stage 2 – zoomed CZT around peak
    f_lo = peak_freq - zoom_bw / 2
    f_hi = peak_freq + zoom_bw / 2
    spectrum = np.abs(zoom_fft(time_data, [f_lo, f_hi], m=zoom_pts, fs=fs))
    freqs = np.linspace(f_lo, f_hi, zoom_pts)

    peak_amp = np.max(spectrum)
    if peak_amp == 0:
        return 9999.0, 9999.0, 0.0

    # Half-max crossing
    norm = spectrum / peak_amp
    pk   = np.argmax(norm)
    left_idxs  = np.where(norm[:pk] <= 0.5)[0]
    right_idxs = np.where(norm[pk:] <= 0.5)[0]

    if len(left_idxs) == 0 or len(right_idxs) == 0:
        fwhm = zoom_bw
    else:
        f_left  = freqs[left_idxs[-1]]
        f_right = freqs[pk + right_idxs[0]]
        fwhm    = f_right - f_left

    # Baseline width at 10 % of peak
    left_base  = np.where(norm[:pk] <= 0.1)[0]
    right_base = np.where(norm[pk:] <= 0.1)[0]
    if len(left_base) == 0 or len(right_base) == 0:
        baseline = zoom_bw * 2
    else:
        baseline = freqs[pk + right_base[0]] - freqs[left_base[-1]]

    return float(fwhm), float(baseline), float(peak_amp)
