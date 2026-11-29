"""Read-only IF/SNR diagnosis and reproducible synthetic audit; never triggers I/O.

From an already-running main notebook, after Auto-Shim has stopped:
    from verification.audit_shim_if_snr import inspect_latest_gui
    report = inspect_latest_gui(gui, start_us=100)

Running this file directly writes the synthetic audit JSON beside this file.
"""
from copy import deepcopy
import json
import math
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from src_v3_9 import shim_frequency, mag_measurement_tools
from src_v3_9.runtime_resources import MIB, ensure_memory_budget, exclusive_task


def spectrum_diagnostics(samples, fs_hz, start_us=100, *, hann=True):
    """Reproduce the historical peak/median definition for before/after diagnosis."""
    source = np.asarray(samples)
    if (source.ndim != 1 or source.dtype.kind not in 'fiu'
            or not np.isfinite(source).all() or not 256 <= source.size <= 1048576):
        raise ValueError('Expected 256..1048576 finite real ADC samples.')
    if not math.isfinite(fs_hz) or fs_hz <= 240000:
        raise ValueError('Sample rate must exceed 240 kHz for the full 80–120 kHz band.')
    if not math.isfinite(start_us) or start_us < 0:
        raise ValueError('start_us must be finite and nonnegative.')
    start = int(math.ceil(start_us * 1e-6 * fs_hz))
    count = len(source) - start
    if count < 256:
        raise ValueError('Too few samples remain after cropping.')
    nfft = 1 << int(math.ceil(math.log2(count * 4)))
    ensure_memory_budget(32*MIB + len(source)*160 + nfft*32, label='Read-only IF diagnosis')
    signal = source[start:].astype(float)
    signal -= np.median(signal)
    if hann:
        signal *= np.hanning(count)
    amplitude = np.abs(np.fft.rfft(signal, n=nfft))
    frequency = np.fft.rfftfreq(nfft, 1/fs_hz)
    indices = np.flatnonzero((frequency >= 80000) & (frequency <= 120000))
    peak = int(indices[np.argmax(amplitude[indices])])
    guard = max(6 * fs_hz / count, 2000)
    background = indices[np.abs(frequency[indices] - frequency[peak]) > guard]
    if len(background) < 16:
        raise ValueError('Too few background bins.')
    noise = amplitude[background]
    floor = float(np.median(noise))
    height = float(amplitude[peak])
    denominator = max(floor, np.finfo(float).eps * height)
    ratio = height / denominator if denominator else None
    ranges = []
    for group in np.split(background, np.flatnonzero(np.diff(background) > 1) + 1):
        if len(group):
            ranges.append([float(frequency[group[0]]), float(frequency[group[-1]])])
    # These alternate metrics are diagnostic definitions, not substitutes for
    # the production acceptance criterion or justification to lower its gate.
    std = float(np.std(noise))
    return dict(window='Hann' if hann else 'rectangular', start_us=start_us,
        sample_rate_hz=float(fs_hz), samples=len(source), retained_samples=count,
        retained_duration_ms=count/fs_hz*1000, native_bin_hz=fs_hz/count,
        fft_bin_hz=fs_hz/nfft, nfft=nfft, peak_hz=float(frequency[peak]),
        peak_height=height, background_median=floor, background_std=std,
        peak_over_median=ratio,
        baseline_subtracted_peak_over_magnitude_std=(height-floor)/std if std else None,
        guard_hz=guard, background_ranges_hz=ranges,
        interpolated_background_bins=len(background),
        note='Zero-padded bins are correlated, not independent noise observations.')


def analyze(ch0, ch1, fs_hz, start_us=100):
    report = dict(source='Provided ADC arrays; no physical acquisition performed',
                  calibration_channel=0, threshold=shim_frequency.MIN_SPECTRAL_SNR)
    for channel, samples in enumerate((ch0, ch1)):
        report[f'adc{channel}'] = dict(
            legacy_hann_reference=spectrum_diagnostics(samples, fs_hz, start_us, hann=True),
            same_crop_rectangular=spectrum_diagnostics(samples, fs_hz, start_us, hann=False),
            uncropped_rectangular=spectrum_diagnostics(samples, fs_hz, 0, hann=False))
        # Execute the exact functions from the user's "inspect-fid" cell.
        frequency_khz, spectrum = mag_measurement_tools.fid_spectrum(samples, fs_hz, start_us=start_us)
        try:
            metrics = mag_measurement_tools.estimate_fwhm(frequency_khz, spectrum, target_peak_khz=100)
            mask = (frequency_khz >= 150) & (np.abs(frequency_khz-100) > 40)
            if np.count_nonzero(mask) < 16:
                mask = (frequency_khz > 0) & (np.abs(frequency_khz-100) > 40)
            metrics.update(background_median=float(np.median(spectrum[mask])),
                           background_std=float(np.std(spectrum[mask])),
                           background_min_hz=float(frequency_khz[mask].min()*1000),
                           background_max_hz=float(frequency_khz[mask].max()*1000),
                           definition='(peak - median(background)) / std(background)',
                           window='rectangular', search_range_hz=[60000, 140000])
            report[f'adc{channel}']['measurement_notebook'] = metrics
        except ValueError as exc:
            report[f'adc{channel}']['measurement_notebook'] = {'error': str(exc)}
    try:
        measured, quality = shim_frequency._estimate_if((ch0, ch1, fs_hz), start_us, 100000, 50, None)
        report['production_verdict'] = dict(accepted=True, measured_if_hz=measured, **quality)
    except shim_frequency.FrequencyCalibrationError as exc:
        report['production_verdict'] = dict(accepted=False, error=str(exc))
    return report


def inspect_latest_gui(gui, start_us=100):
    """Inspect the latest GUI buffers; they may be newer than the failed scan."""
    with exclusive_task('Read-only latest FID diagnosis', 128*MIB):
        state = gui.gui_state_module.state
        if state.ch0_raw is None or state.ch1_raw is None:
            raise ValueError('No acquisition buffers are available.')
        ch0, ch1 = np.array(state.ch0_raw, copy=True), np.array(state.ch1_raw, copy=True)
        report = analyze(ch0, ch1, float(state.sample_rate_hz), start_us)
        report['gui_fft_channel'] = state.fft_channel
        report['requested_averages'] = state.num_averages
        report['recent_calibration_events'] = deepcopy(gui._shim_panel.frequency_history[-6:])
        report['source'] = 'Latest GUI buffers; a later acquisition replaces the failed scan.'
        if state.last_ch0_raw is not None:
            report['last_single_scan_adc0'] = spectrum_diagnostics(
                state.last_ch0_raw, float(state.sample_rate_hz), start_us)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return report


def run_synthetic_audit():
    fs = 1e6
    time = np.arange(20000)/fs
    decay = np.exp(-time/.0005) * np.cos(2*np.pi*100000*time + .3)
    noise = np.random.default_rng(20261128).normal(0, .005, len(time))
    low, high = 0.0, 4.0
    for _ in range(35):
        amplitude = (low+high)/2
        ratio = spectrum_diagnostics(amplitude*decay+noise, fs)['peak_over_median']
        if ratio < 7.65:
            low = amplitude
        else:
            high = amplitude
    signal = high*decay+noise
    short_fid = analyze(signal, signal, fs)
    assert short_fid['production_verdict']['accepted']
    assert abs(short_fid['adc0']['legacy_hann_reference']['peak_over_median']-7.65) < .001
    assert short_fid['adc0']['same_crop_rectangular']['peak_over_median'] > 8

    # Construct a transparent counterexample to comparing the displayed numbers:
    # choose T2* and amplitude to reproduce notebook SNR=66 and gate ratio=7.65
    # from the SAME samples. This demonstrates possibility, not the user's data.
    tau_low, tau_high = .0015, .002
    for _ in range(18):
        tau = (tau_low+tau_high)/2
        decay = np.exp(-time/tau)*np.cos(2*np.pi*100000*time+.3)
        amplitude_low, amplitude_high = 0.0, 4.0
        for _ in range(28):
            amplitude = (amplitude_low+amplitude_high)/2
            ratio = spectrum_diagnostics(amplitude*decay+noise, fs)['peak_over_median']
            if ratio < 7.65:
                amplitude_low = amplitude
            else:
                amplitude_high = amplitude
        counterexample_signal = amplitude_high*decay+noise
        frequency_khz, spectrum = mag_measurement_tools.fid_spectrum(counterexample_signal, fs, start_us=100)
        notebook_snr = mag_measurement_tools.estimate_fwhm(frequency_khz, spectrum)['snr']
        if notebook_snr > 66:
            tau_low = tau
        else:
            tau_high = tau
    counterexample = analyze(counterexample_signal, counterexample_signal, fs)
    assert abs(counterexample['adc0']['measurement_notebook']['snr']-66) < .01
    assert abs(counterexample['adc0']['legacy_hann_reference']['peak_over_median']-7.65) < .001
    assert counterexample['production_verdict']['accepted']
    assert counterexample['production_verdict']['snr'] == counterexample['adc0']['measurement_notebook']['snr']
    counterexample['synthetic_parameters'] = dict(t2star_ms=tau*1000,
        amplitude=amplitude_high, noise_std=.005, duration_ms=20,
        explanation='Parameters selected to illustrate the numerical discrepancy; not a fit to measured data.')

    first = np.exp(-time/.004)*np.cos(2*np.pi*100000*time)
    noise0 = np.random.default_rng(1).normal(0, .01, len(time))
    noise1 = np.random.default_rng(2).normal(0, .01, len(time))
    second = np.exp(-time/.004)*np.cos(2*np.pi*100000*time+np.pi)
    cancellation = dict(
        first=spectrum_diagnostics(first+noise0, fs),
        second=spectrum_diagnostics(second+noise1, fs),
        averaged=spectrum_diagnostics((first+noise0+second+noise1)/2, fs))
    assert cancellation['first']['peak_over_median'] > 8
    assert cancellation['second']['peak_over_median'] > 8
    assert cancellation['averaged']['peak_over_median'] < 8

    # Exercise the real feedback loop with M=8 and a physically modeled 1 kHz shift.
    from src_v3_9.gui_sequence_panel import build_fid_json
    sequence = build_fid_json(p90_us=60, t_dead_us=100, t_acq_us=20000,
                             f_tx_mhz=1.25, f_rx_mhz=1.2375)
    for section in sequence['SectionConfig'].values():
        for axis in 'xyz':
            section[f'{axis}_gradient'] = section[f'{axis}_ref']
    def receiver(candidate):
        rx = next(s for s in candidate['SectionConfig'].values() if s['section_type'] == 1)
        lo = rx['frequency_ch1'] * 8 * 1e6
        fid = np.exp(-time/.004) * np.cos(2*np.pi*(10001000-lo)*time) + noise*.1
        return fid, fid, fs
    _, adjusted, pll_report = shim_frequency.calibrate_fid(receiver, sequence, pll_multi=8, tr_ms=0)
    assert pll_report['converged'] and abs(pll_report['measured_if_hz']-100000) < 50
    accepted = analyze(*receiver(adjusted))
    assert accepted['production_verdict']['accepted']
    assert math.isclose(accepted['production_verdict']['snr'],
                        accepted['adc0']['measurement_notebook']['snr'], rel_tol=1e-12)

    results = dict(
        synthetic_only=True, production_algorithm_modified=True,
        short_fid_parameters=dict(t2star_ms=.5, acquisition_ms=20, start_us=100,
                                  true_if_hz=100000, amplitude=high, noise_std=.005),
        short_fid=short_fid, same_samples_66_vs_7_65=counterexample,
        opposite_phase_averages=cancellation, pll8_feedback=pll_report)
    destination = Path(__file__).with_suffix('.json')
    destination.write_text(json.dumps(results, indent=2), encoding='utf-8')
    print(json.dumps(dict(
        report=str(destination),
        legacy_hann_ratio=short_fid['adc0']['legacy_hann_reference']['peak_over_median'],
        rectangular_ratio=short_fid['adc0']['same_crop_rectangular']['peak_over_median'],
        baseline_subtracted_over_std=short_fid['adc0']['legacy_hann_reference']['baseline_subtracted_peak_over_magnitude_std'],
        same_samples_notebook_snr=counterexample['adc0']['measurement_notebook']['snr'],
        same_samples_calibration_snr=counterexample['production_verdict']['snr'],
        phase_cancelled_average_ratio=cancellation['averaged']['peak_over_median'],
        pll8_final_if_hz=pll_report['measured_if_hz']), indent=2))


if __name__ == '__main__':
    run_synthetic_audit()
