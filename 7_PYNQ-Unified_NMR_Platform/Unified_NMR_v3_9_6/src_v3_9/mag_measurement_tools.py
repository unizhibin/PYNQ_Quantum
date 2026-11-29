"""Notebook magnet measurements using the existing v3.9 acquisition API.

Importing this module never initializes or accesses the FPGA. Frequencies exposed
to the notebook are actual RF MHz; sequence fields are divided by pll_multi.
"""
from contextlib import contextmanager
from copy import deepcopy
import math
import threading

import numpy as np

from . import core_api, fpga_mri
from .mri_overlay import AcquisitionCancelled
from .runtime_resources import exclusive_task, MIB
from .fid_metrics import positive, fid_spectrum, estimate_fwhm


def set_tx_rx_frequency(sequence, actual_tx_mhz, pll_multi, target_if_khz=100.0):
    """Return a copy with actual TX above LO by the requested positive IF."""
    multiplier = positive(pll_multi, 'pll_multi')
    tx = positive(actual_tx_mhz, 'actual_tx_mhz')
    offset = positive(target_if_khz, 'target_if_khz') / 1000
    if tx <= offset:
        raise ValueError('Actual TX must exceed the IF offset.')
    changed = deepcopy(sequence)
    for section in changed['SectionConfig'].values():
        section['frequency_ch0'] = tx / multiplier
        section['frequency_ch1'] = (tx - offset) / multiplier
    return fpga_mri.normalize_sequence(changed)


def first_tx(sequence):
    sections = sorted(sequence['SectionConfig'].values(), key=lambda row: row['section_id'])
    for section in sections:
        if section['section_type'] == 0:
            return section
    raise ValueError('The loaded sequence has no TX section.')


def set_first_tx_width(sequence, width_us):
    changed = deepcopy(sequence)
    first_tx(changed)['delay'] = positive(width_us, 'width_us')
    return fpga_mri.normalize_sequence(changed)


def require_fid(sequence):
    if len(core_api.rx_windows_from_sequence(sequence)) != 1:
        raise ValueError('Load a single-window FID sequence for this tool.')
    if sum(section['section_type'] == 0 for section in sequence['SectionConfig'].values()) != 1:
        raise ValueError('FID tools require one excitation pulse; echo/TOCSY sequences use their own blocks.')


def wait_recovery(milliseconds, stop):
    milliseconds = positive(milliseconds, 'recovery_ms', allow_zero=True)
    if stop.wait(milliseconds / 1000):
        raise AcquisitionCancelled('Measurement interrupted.')


@contextmanager
def measurement_session(gui, recovery_ms=5000):
    """Reserve the whole measurement and restore baseline section RAM on exit.

    A transient run or incremental t1 patch changes RAM without changing the GUI
    sequence. Reprogramming the saved baseline avoids stale GUI cache reuse.
    This restores sequence RAM only; it never triggers a scan or writes shim DACs.
    """
    with exclusive_task('Mag measurement notebook', 128 * MIB):
        gui.require_initialized_overlay()
        baseline = gui.get_current_sequence(copy_sequence=True)
        stop = threading.Event()
        wait_recovery(recovery_ms, stop)
        try:
            yield baseline, stop
        except KeyboardInterrupt:
            stop.set()
            raise
        finally:
            gui.program_api_sequence(baseline)


def acquire_one(gui, sequence, *, averages=1, recovery_ms=5000, stop=None):
    """Return the last scan metadata and correctly averaged ADC arrays."""
    if type(averages) is not int or not 1 <= averages <= 128:
        raise ValueError('averages must be an integer from 1 to 128.')
    recovery_ms = positive(recovery_ms, 'recovery_ms', allow_zero=True)
    stop = threading.Event() if stop is None else stop
    if stop.is_set():
        raise AcquisitionCancelled('Measurement interrupted.')
    config = gui.make_experiment_config(num_averages=averages, loop_count=1,
        tr_ms=recovery_ms, python_tr_enabled=True)
    seen = []
    def capture(result):
        seen[:] = [result]
    ch0, ch1 = gui.run_api_sequence(seq_dict=sequence, config=config,
        scan_callback=capture, stop_flag=stop)
    if (stop.is_set() or not seen or seen[0].context.scan_idx + 1 != averages
            or ch0 is None or ch1 is None):
        raise AcquisitionCancelled('Acquisition incomplete; partial averages are not a measurement.')
    # The runner waits between averages, but not after the last average.
    wait_recovery(recovery_ms, stop)
    return seen[0], ch0, ch1


def select_rx_window(result, ch0, ch1, sequence, *, channel=0, rx_index=0):
    """Separate RX windows instead of Fourier transforming concatenated echoes."""
    if channel not in (0, 1):
        raise ValueError('ADC channel must be 0 or 1; channels are not assumed I/Q.')
    windows = core_api.rx_windows_from_sequence(sequence)
    if type(rx_index) is not int or not 0 <= rx_index < len(windows):
        raise ValueError('rx_index does not select an executed RX window.')
    tracing = result.context.tracing
    data = np.asarray(ch0 if channel == 0 else ch1, dtype=float)
    expected = tracing.nr_samples * tracing.nr_rx
    if data.ndim != 1 or data.size != expected or tracing.nr_rx != len(windows):
        raise ValueError('ADC array shape does not match the sequence RX windows.')
    count = min(tracing.nr_samples, int(math.ceil(windows[rx_index]['duration_us'] * tracing.sample_rate_hz / 1e6)))
    start = rx_index * tracing.nr_samples
    return data[start:start + count], tracing.sample_rate_hz


def plot_signal(signal, fs_hz, *, start_us=100, title='FID', target_if_khz=100):
    import matplotlib.pyplot as plt
    frequency, spectrum = fid_spectrum(signal, fs_hz, start_us=start_us)
    fig, axes = plt.subplots(1, 2, figsize=(11, 3.2))
    stride = max(1, len(signal) // 4000)
    axes[0].plot(np.arange(len(signal))[::stride] / fs_hz * 1e6, signal[::stride])
    axes[0].axvline(start_us, color='grey', linestyle=':')
    axes[0].set(xlabel='Time (µs)', ylabel='ADC signal', title=title)
    stride = max(1, len(frequency) // 4000)
    axes[1].plot(frequency[::stride], spectrum[::stride])
    axes[1].axvline(target_if_khz, color='grey', linestyle=':')
    axes[1].set(xlabel='IF (kHz)', ylabel='Magnitude FFT', xlim=(0, min(fs_hz / 2000, 300)))
    fig.tight_layout()
    plt.show()
    plt.close(fig)


def scan_values(values, name):
    values = np.asarray(values, dtype=float)
    if values.ndim != 1 or not 1 <= len(values) <= 256 or not np.isfinite(values).all() or np.any(values <= 0):
        raise ValueError(f'{name} must contain 1–256 finite positive values.')
    return values


def frequency_sweep(gui, sequence, frequencies_mhz, *, pll_multi, target_if_khz=100,
                    averages=1, recovery_ms=5000, channel=0, rx_index=0,
                    start_us=100, stop=None, progress=None, fid=True):
    """Keep compact metrics and one best trace, not every spectrum/figure.

    Sweep TX and LO together. Recentring Larmor inside this sweep would erase
    the independent variable; calibrate only after choosing a detected FID.
    The caller owns measurement_session so one reservation covers the sweep.
    """
    frequencies = scan_values(frequencies_mhz, 'frequencies_mhz')
    if fid:
        require_fid(sequence)
    # Validate both ends before the first hardware action.
    set_tx_rx_frequency(sequence, float(min(frequencies)), pll_multi, target_if_khz)
    set_tx_rx_frequency(sequence, float(max(frequencies)), pll_multi, target_if_khz)
    rows, best = [], None
    for index, tx_mhz in enumerate(frequencies):
        candidate = set_tx_rx_frequency(sequence, tx_mhz, pll_multi, target_if_khz)
        result, ch0, ch1 = acquire_one(gui, candidate, averages=averages,
            recovery_ms=recovery_ms, stop=stop)
        signal, fs = select_rx_window(result, ch0, ch1, candidate,
                                     channel=channel, rx_index=rx_index)
        frequency, amplitude = fid_spectrum(signal, fs, start_us=start_us)
        row = dict(step=index + 1, actual_tx_mhz=float(tx_mhz), usable=False,
                   peak_khz=None, fwhm_hz=None, snr=0.0)
        try:
            row.update(estimate_fwhm(frequency, amplitude, target_peak_khz=target_if_khz))
        except ValueError as exc:
            row['note'] = str(exc)
        rows.append(row)
        if row['usable'] and (best is None or row['snr'] > best['metrics']['snr']):
            best = dict(metrics=dict(row), signal=signal.copy(), fs_hz=fs)
        if progress:
            progress(dict(row), len(frequencies))
    return rows, best
