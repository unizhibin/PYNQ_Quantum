"""Bounded, signal-verified FID frequency alignment before shim scoring.

The acquire callback alone programs/acquires a sequence. Frequencies in reports
are commanded values, not hardware readback. Real ADC samples require the
receiver's anti-alias filtering and prior knowledge that Larmor is above LO.
"""
from copy import deepcopy
import math
import threading

import numpy as np
from scipy.optimize import least_squares

from . import fpga_mri
from .runtime_resources import ensure_memory_budget, MIB
from .shim_strategy import ShimStopped
from .fid_metrics import (fid_spectrum, estimate_fwhm, MIN_SPECTRAL_SNR,
                          LowSnrError, validate_noise_range)

MAX_FID_SAMPLES = 1048576
SEARCH_HALF_WIDTH_HZ = 20000.0


class FrequencyCalibrationError(RuntimeError):
    """Scoring must not continue after an unverified frequency calibration."""
    def __init__(self, message, report=None):
        super().__init__(message)
        self.report = deepcopy(report or {})


class LowSnrCalibrationError(FrequencyCalibrationError, LowSnrError):
    """A calibration scan failed the configurable SNR gate, not a hardware error."""


def _check_stop(stop_event):
    if stop_event is not None and stop_event.is_set():
        raise ShimStopped()


def _number(value, name, low, high, *, lower_open=False):
    if (isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, float, np.integer, np.floating))
            or not math.isfinite(value) or value > high or (value <= low if lower_open else value < low)):
        raise ValueError(f'{name} must be finite and {">" if lower_open else ">="} {low:g}, at most {high:g}.')
    return float(value)


def _fid_sequence(sequence):
    seq = fpga_mri.normalize_sequence(sequence)
    exp = seq['ExpConfig']
    if exp['cycle_repetition_number'] != 1 or exp['experiment_repetition_number'] != 1:
        raise ValueError('Frequency calibration requires one explicit single-pass FID, without hardware repetitions.')
    sections = list(seq['SectionConfig'].values())
    rf = [s for s in sections if s['section_type'] == 0]
    rx = [s for s in sections if s['section_type'] == 1]
    if len(rf) != 1 or len(rx) != 1 or rf[0]['section_id'] >= rx[0]['section_id']:
        raise ValueError('Frequency calibration requires one RF excitation followed by exactly one FID RX window; echo trains are unsupported.')
    tx = rf[0]['frequency_ch0']
    active = [s for s in sections if rf[0]['section_id'] <= s['section_id'] <= rx[0]['section_id']]
    if any(not math.isclose(s['frequency_ch0'], tx, rel_tol=0, abs_tol=1e-12) for s in active):
        raise ValueError('Active FID TX frequency must be constant across RF, delays and RX.')
    if any(any(s[f'{a}_gradient'] != s[f'{a}_ref'] for a in 'xyz') for s in active):
        raise ValueError('FID frequency calibration does not support nonzero encoding gradients.')
    if any(not s['rstn'] or s['trigger_mode'] != 0 for s in active):
        raise ValueError('Active FID sections need continuous DDS operation and internally timed triggering.')
    return seq, float(tx)


def _set_fields(sequence, tx, rx):
    proposed = deepcopy(sequence)
    for section in proposed['SectionConfig'].values():
        section['frequency_ch0'], section['frequency_ch1'] = tx, rx
    # The existing compiler checks the real DDS word and section constraints.
    return fpga_mri.normalize_sequence(proposed)


def _estimate_if(data, start_us, target, tolerance, stop_event, *,
                 snr_threshold=MIN_SPECTRAL_SNR, noise_range_hz=None):
    if not isinstance(data, (tuple, list)) or len(data) != 3:
        raise FrequencyCalibrationError('Acquisition must return (real ch0, ch1, sample_rate_hz).')
    ch0, ch1, fs = data
    fs = _number(fs, 'sample_rate_hz', 0, 1e12, lower_open=True)
    snr_threshold = _number(snr_threshold, 'snr_threshold', 0, 1e12, lower_open=True)
    if noise_range_hz is not None:
        validate_noise_range(noise_range_hz, fs/2)
    if fs/2 <= target+SEARCH_HALF_WIDTH_HZ:
        raise FrequencyCalibrationError('ADC Nyquist frequency must exceed the entire IF search window; aliased IF cannot be calibrated.')
    try:
        n = len(ch0)
        if n != len(ch1) or not 256 <= n <= MAX_FID_SAMPLES:
            raise FrequencyCalibrationError(f'FID channels must have matching lengths, 256..{MAX_FID_SAMPLES} samples.')
    except TypeError as exc:
        raise FrequencyCalibrationError('FID channels must be one-dimensional real sample arrays.') from exc
    start = int(math.ceil(start_us*1e-6*fs))
    count = n-start
    if count < 256 or fs/count > min(1000.0, tolerance*20):
        raise FrequencyCalibrationError('Too little FID remains after start_us for the requested frequency tolerance; lengthen acquisition or reduce crop.')
    nfft = 1 << int(math.ceil(math.log2(count*4)))
    estimate = 32*MIB + n*160 + nfft*32
    ensure_memory_budget(estimate, label='FID frequency calibration FFT')
    a, b = np.asarray(ch0), np.asarray(ch1)
    if (a.ndim != 1 or b.ndim != 1 or a.dtype.kind not in 'fiu' or b.dtype.kind not in 'fiu'
            or not np.isfinite(a).all() or not np.isfinite(b).all()):
        raise FrequencyCalibrationError('FID channels must contain finite real samples; arbitrary channels are not assumed I/Q.')
    _check_stop(stop_event)
    # Exactly the toolbox path: crop, median DC removal, rectangular FFT,
    # (peak - background median) / background standard deviation. Compute SNR
    # on the native FFT bins so padding cannot change the displayed definition.
    frequency_khz, native_spectrum = fid_spectrum(a, fs, start_us=start_us)
    try:
        metrics = estimate_fwhm(frequency_khz, native_spectrum, target_peak_khz=target/1000,
                               noise_range_hz=noise_range_hz, snr_threshold=snr_threshold)
    except LowSnrError as exc:
        raise LowSnrCalibrationError(str(exc), {'snr': 0.0, 'snr_threshold': snr_threshold}) from exc
    except ValueError as exc:
        raise FrequencyCalibrationError(str(exc)) from exc
    snr = metrics['snr']
    if not math.isfinite(snr) or snr < snr_threshold:
        raise LowSnrCalibrationError(f'No reliable FID IF peak: spectral SNR {snr:.3g} < {snr_threshold:g}.',
                                     {**metrics, 'snr_threshold': snr_threshold})
    if metrics['peak_at_boundary'] or abs(metrics['peak_khz']*1000-target) >= SEARCH_HALF_WIDTH_HZ:
        raise FrequencyCalibrationError('IF peak reaches or exceeds the calibration search window.')

    # Receiver filtering can suppress the toolbox's >=150 kHz noise band.
    # An independent LOCAL prominence check prevents filtered broadband noise
    # from passing on the strength of an artificially quiet out-of-band floor.
    # This does not redefine the shared SNR above or alter the acquired data.
    native_bin = fs/count
    peak_distance = np.abs(frequency_khz-metrics['peak_khz'])*1000
    local = ((np.abs(frequency_khz*1000-target) <= SEARCH_HALF_WIDTH_HZ) &
             (peak_distance > max(6*native_bin, 2000)) & (peak_distance <= 10000))
    if np.count_nonzero(local) < 16:
        raise FrequencyCalibrationError('Insufficient local IF background to verify peak prominence.')
    local_values = native_spectrum[local]
    peak_height = float(native_spectrum[np.argmin(np.abs(frequency_khz-metrics['peak_khz']))])
    local_snr = (peak_height-float(np.median(local_values))) / max(float(np.std(local_values)), np.finfo(float).eps)
    width = metrics['fwhm_hz']
    fills_background = width is not None and width > 2*max(6*native_bin, 2000)
    # A very broad real FID can itself occupy the local background. In that
    # case require strong early-to-late decay instead of treating its wings as
    # noise. Stationary filtered noise has approximately equal segment powers.
    segment = count//4
    early = a[start:start+segment].astype(float)
    late = a[-segment:].astype(float)
    early -= np.median(early)
    late -= np.median(late)
    decay_power_ratio = float(np.mean(early**2))/max(float(np.mean(late**2)), np.finfo(float).tiny)
    del early, late
    if local_snr < MIN_SPECTRAL_SNR and (not fills_background or decay_power_ratio < 9):
        raise FrequencyCalibrationError(f'No reliable FID IF peak: local IF prominence {local_snr:.3g} < {MIN_SPECTRAL_SNR:g} (toolbox SNR {snr:.3g}).')

    broad_peak_center = None
    broad_peak_residual = None
    if width is not None and width > 4*native_bin:
        # Short exponential FIDs have broad magnitude-Lorentzian peaks. A
        # three-bin maximum can follow a noise ripple from the long RX tail.
        # Fit independent native bins across the central lobe instead. Neither
        # the SNR FFT nor the acquired time signal is windowed or modified.
        selected = peak_distance <= width/2
        if np.count_nonzero(selected) >= 7:
            x = (frequency_khz[selected]*1000-metrics['peak_khz']*1000)/width
            y = native_spectrum[selected]/peak_height
            def residual(parameters):
                amplitude, center, gamma, baseline = parameters
                return amplitude/np.sqrt(1+((x-center)/gamma)**2)+baseline-y
            fit = least_squares(residual, [1, 0, 1/(2*np.sqrt(3)), 0],
                bounds=([0, -.5, .02, 0], [2, .5, 2, 1]),
                loss='soft_l1', f_scale=max(float(np.std(local_values))/peak_height, .001),
                max_nfev=100)
            if not fit.success or abs(fit.x[1]) >= .49:
                raise FrequencyCalibrationError('Unstable broad FID peak fit; frequency correction refused.')
            broad_peak_center = float(metrics['peak_khz']*1000 + fit.x[1]*width)
            broad_peak_residual = float(np.sqrt(np.mean(residual(fit.x)**2)))
    if local_snr < MIN_SPECTRAL_SNR and (broad_peak_residual is None or broad_peak_residual > .08):
        raise FrequencyCalibrationError('Broad signal lacks a smooth resolved FID peak; refusing noise/transient calibration.')
    del frequency_khz, native_spectrum, local_values, local
    signal = a[start:].astype(np.float64)
    signal -= np.median(signal)
    if not np.any(signal):
        raise FrequencyCalibrationError('No usable FID signal after transient exclusion.')
    spectrum = np.abs(np.fft.rfft(signal, n=nfft))
    frequencies = np.fft.rfftfreq(nfft, 1/fs)
    indices = np.flatnonzero((frequencies >= target-SEARCH_HALF_WIDTH_HZ) &
                             (frequencies <= target+SEARCH_HALF_WIDTH_HZ))
    peak = int(indices[np.argmax(spectrum[indices])])
    if peak <= indices[0]+1 or peak >= indices[-1]-1:
        raise FrequencyCalibrationError('IF peak reaches the search-window boundary; refusing an ambiguous frequency correction.')
    # Fourfold zero padding + log-parabolic interpolation avoids integer-bin
    # snapping while leaving all original time-domain data untouched for scoring.
    logs = np.log(np.maximum(spectrum[peak-1:peak+2], np.finfo(float).tiny))
    curvature = logs[0]-2*logs[1]+logs[2]
    if not curvature < 0:
        raise FrequencyCalibrationError('FID IF peak is not a resolved local spectral maximum.')
    shift = float(.5*(logs[0]-logs[2])/curvature)
    if abs(shift) > 1:
        raise FrequencyCalibrationError('Unstable IF peak interpolation; frequency correction refused.')
    measured = float((peak+shift)*fs/nfft)
    if broad_peak_center is not None:
        measured = broad_peak_center
    _check_stop(stop_event)
    return measured, dict(snr=snr, snr_threshold=snr_threshold, local_if_prominence=local_snr,
                          early_to_late_power_ratio=decay_power_ratio, window='rectangular',
                          broad_peak_normalized_residual=broad_peak_residual,
                          frequency_estimator=('magnitude_lorentzian' if broad_peak_center is not None else 'log_parabolic'),
                          snr_definition='(peak - median(background)) / std(background)',
                          background_median=metrics['background_median'],
                          background_std=metrics['background_std'],
                          background_min_hz=metrics['background_min_hz'],
                          background_max_hz=metrics['background_max_hz'],
                          fft_bin_hz=fs/nfft, native_fft_bin_hz=native_bin,
                          fitted_samples=count, crop_samples=start, sample_rate_hz=fs,
                          estimated_peak_bytes=estimate)


def _calibrate_fid(acquire, sequence, *, pll_multi, start_us=100, target_if_hz=100000,
                   tolerance_hz=50, max_correction_hz=5000, max_passes=3,
                   tr_ms=1000, stop_event=None, progress=None,
                   snr_threshold=MIN_SPECTRAL_SNR, noise_range_hz=None,
                   frequency_samples=1):
    """Align positive IF and return the final calibration FID.

    Actual TX = frequency_ch0 * pll_multi; LO = frequency_ch1 * pll_multi,
    where fields are MHz. The first RX is aligned to TX - target_IF / M.
    Subsequent TX = previous LO + measured_IF, followed by the same LO offset.
    Only between-pass TR is waited here; the caller owns TR after final data.
    Multiple frequency samples also wait TR between scans. Their median controls
    convergence; the returned waveform is the final sample, not an average.
    """
    _check_stop(stop_event)
    multi = _number(pll_multi, 'pll_multi', 0, np.finfo(float).max, lower_open=True)
    target = _number(target_if_hz, 'target_if_hz', SEARCH_HALF_WIDTH_HZ, 1e9, lower_open=True)
    tolerance = _number(tolerance_hz, 'tolerance_hz', 0, 1000, lower_open=True)
    limit = _number(max_correction_hz, 'max_correction_hz', tolerance, SEARCH_HALF_WIDTH_HZ)
    start = _number(start_us, 'start_us', 0, 1e9)
    tr = _number(tr_ms, 'tr_ms', 0, 3600000)
    snr_threshold = _number(snr_threshold, 'snr_threshold', 0, 1e12, lower_open=True)
    if noise_range_hz is not None:
        validate_noise_range(noise_range_hz)
    if isinstance(max_passes, (bool, np.bool_)) or not isinstance(max_passes, (int, np.integer)) or not 1 <= max_passes <= 100:
        raise ValueError('max_passes must be an integer from 1 to 100.')
    if type(frequency_samples) is not int or not 1 <= frequency_samples <= 128:
        raise ValueError('frequency_samples must be an integer from 1 to 128.')
    if not callable(acquire):
        raise ValueError('acquire must be callable.')
    adjusted, initial_tx = _fid_sequence(sequence)
    tx, rx = initial_tx, initial_tx-target/(multi*1e6)
    adjusted = _set_fields(adjusted, tx, rx)
    if not math.isfinite(tx*multi*1e6) or not tx > rx >= 0:
        raise ValueError('PLL multiplier and target IF must produce finite TX > LO >= 0 frequencies.')
    history = []
    report = {}
    last_step = 0.0
    wait_event = stop_event if stop_event is not None else threading.Event()
    try:
        for pass_index in range(1, int(max_passes)+1):
            _check_stop(stop_event)
            report = dict(pll_multi=multi, pass_index=pass_index, passes=pass_index,
                actual_tx_hz=tx*multi*1e6, actual_lo_hz=rx*multi*1e6,
                tx_field_mhz=tx, rx_field_mhz=rx, measured_if_hz=None,
                correction_hz=(tx-initial_tx)*multi*1e6, last_step_correction_hz=last_step,
                converged=False, target_if_hz=target, tolerance_hz=tolerance,
                stage='acquiring', frequency_source='commanded; not hardware readback',
                assumptions='Single externally calibrated excitation; flip angle is not inferred from section type. Real-signal IF sign and anti-aliasing require receiver calibration and near-resonance prior knowledge.')
            if progress:
                progress(deepcopy(report))
            _check_stop(stop_event)
            frequencies = []
            for sample_index in range(frequency_samples):
                if sample_index and wait_event.wait(tr*.001):
                    raise ShimStopped()
                _check_stop(stop_event)
                data = acquire(deepcopy(adjusted))
                _check_stop(stop_event)
                frequency, quality = _estimate_if(data, start, target, tolerance, stop_event,
                    snr_threshold=snr_threshold, noise_range_hz=noise_range_hz)
                # Retain scalar estimates only, never a stack of raw FIDs.
                frequencies.append(float(frequency))
            measured = float(np.median(frequencies))
            quality.update(frequency_samples=frequency_samples, sample_if_hz=frequencies,
                           frequency_aggregation='median' if frequency_samples > 1 else 'single')
            error = measured-target
            report.update(quality, measured_if_hz=measured, if_error_hz=error, stage='measured')
            history.append(deepcopy(report))
            if abs(error) > limit:
                raise FrequencyCalibrationError(f'Measured IF offset {error:.3f} Hz exceeds the {limit:g} Hz correction bound.')
            if abs(error) <= tolerance:
                report.update(converged=True, stage='converged', history=history)
                if progress:
                    progress(deepcopy(report))
                _check_stop(stop_event)
                return tuple(data), adjusted, report
            if progress:
                progress(deepcopy(report))
            if pass_index == max_passes:
                raise FrequencyCalibrationError(f'IF did not converge within {max_passes} acquisition pass(es); last offset {error:.3f} Hz.')
            proposed_tx = rx+measured/(multi*1e6)
            proposed_rx = proposed_tx-target/(multi*1e6)
            cumulative = (proposed_tx-initial_tx)*multi*1e6
            if abs(cumulative) > limit:
                raise FrequencyCalibrationError('Cumulative TX correction exceeds the permitted frequency correction bound.')
            proposed = _set_fields(adjusted, proposed_tx, proposed_rx)
            _check_stop(stop_event)
            if wait_event.wait(tr*.001):
                raise ShimStopped()
            _check_stop(stop_event)
            adjusted, tx, rx = proposed, proposed_tx, proposed_rx
            last_step = error
    except ShimStopped:
        raise
    except Exception as exc:
        _check_stop(stop_event)
        if isinstance(exc, FrequencyCalibrationError):
            report.update(exc.report)
        report.update(stage='failed', converged=False, error=str(exc), history=history)
        if progress:
            progress(deepcopy(report))
        error_type = LowSnrCalibrationError if isinstance(exc, LowSnrError) else FrequencyCalibrationError
        raise error_type(str(exc), report) from exc


def calibrate_fid(acquire, sequence, *, pll_multi, start_us=100, target_if_hz=100000,
                  tolerance_hz=50, max_correction_hz=5000, max_passes=3,
                  tr_ms=1000, stop_event=None, progress=None,
                  snr_threshold=MIN_SPECTRAL_SNR, noise_range_hz=None,
                  frequency_samples=1):
    """Return (final FID tuple, adjusted sequence, report), or fail explicitly.

    All validation/acquisition/estimation failures are FrequencyCalibrationError
    so an optional baseline-acquisition handler cannot silently skip a failed
    prerequisite and continue shim optimization. Cancellation remains ShimStopped.
    Only inter-pass TR is waited; the caller owns the final post-acquisition TR.
    With frequency_samples > 1, TR also separates single scans and convergence
    verifies their median frequency, not each individual sample's frequency.
    """
    try:
        return _calibrate_fid(acquire, sequence, pll_multi=pll_multi, start_us=start_us,
            target_if_hz=target_if_hz, tolerance_hz=tolerance_hz,
            max_correction_hz=max_correction_hz, max_passes=max_passes,
            tr_ms=tr_ms, stop_event=stop_event, progress=progress,
            snr_threshold=snr_threshold, noise_range_hz=noise_range_hz,
            frequency_samples=frequency_samples)
    except (FrequencyCalibrationError, ShimStopped):
        raise
    except Exception as exc:
        _check_stop(stop_event)
        report = dict(stage='failed', converged=False, passes=0, pass_index=0,
            pll_multi=pll_multi, actual_tx_hz=None, actual_lo_hz=None,
            tx_field_mhz=None, rx_field_mhz=None, measured_if_hz=None,
            correction_hz=0, error=str(exc), frequency_source='Validation failed before acquisition; no frequency programming attempted.')
        if progress:
            progress(deepcopy(report))
        raise FrequencyCalibrationError(str(exc), report) from exc
