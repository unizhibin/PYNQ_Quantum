"""Build the independent main + magnet measurement notebook from current main."""
from copy import deepcopy
from pathlib import Path
import nbformat

ROOT = Path(__file__).resolve().parents[1]
notebook = nbformat.read(ROOT / 'LAUNCH_V3_9_MainGUI.ipynb', as_version=4)
notebook = deepcopy(notebook)


def markdown(identifier, source):
    notebook.cells.append(nbformat.v4.new_markdown_cell(source.strip(), id=identifier))


def code(identifier, source):
    notebook.cells.append(nbformat.v4.new_code_cell(source.strip(), id=identifier))


markdown('measurement-guide', '''
## Magnet measurement API tools

The complete main GUI is above. The tools below provide FID inspection/search, Larmor calibration, FID/echo frequency sweeps, nutation and TOCSY t1 acquisition. See `MAG_MEASUREMENT_README.md` for the operating guide.

Run the launch cell, initialize the FPGA in the GUI, configure sampling and load a sequence. Then run shared settings and the required experiment cells. **Do not Run All**: FID, echo and TOCSY require different sequences. Use Jupyter Interrupt to stop. Sessions restore the original sequence RAM on exit without changing shim DACs. Only one notebook/kernel should control the board.

Generate an unencoded FID in Sequence / Quick Config, or use Auto-Shim / **Load gradient-free FID**. The historical `src_v3_9/Sequences/FID.txt` contains encoding gradients and cannot be used directly for calibration. Echo sequences must match PulseGen 4.1. The TOCSY section identifies its template.

All RF sweep values are in **actual MHz**: `TX = frequency_ch0 × pll_multi`, `LO = frequency_ch1 × pll_multi`, `TX − LO = 100 kHz`. ADC 0/1 are independent real signals, not I/Q. Inferring Larmor as `LO + IF` requires a known positive IF and no aliasing.
''')

code('measurement-settings', '''
from copy import deepcopy
from pathlib import Path
from datetime import datetime
import json
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from IPython.display import display
from src_v3_9 import core_api, mag_measurement_tools as mag
from src_v3_9.shim_frequency import calibrate_fid
from src_v3_9.runtime_resources import ensure_memory_budget, MIB

pll_multi = 1.0          # Actual common TX/RX multiplier, not PLL_div
target_if_khz = 100.0
channel = 0              # 0 or 1; automatic Larmor calibration uses ADC 0
start_us = 100.0          # Time from RX start; exclude switching transients
recovery_ms = 5000.0      # Recovery after acquisition and between averages
averages = 1             # Exact scan count at each setting, 1–128
fid_converge_retry_number = 3  # Total calibration passes, including the first, 1–100
calibrate_by_avg = False  # Use the median of averages single-scan frequency estimates
output_root = Path('Data') / 'MagMeasurement'

def show_table(rows):
    display(pd.DataFrame(rows))

def progress_display(label):
    handle = display(label, display_id=True)
    def update(row, total):
        handle.update(f"{label}: {row['step']}/{total}, "
                      f"TX {row['actual_tx_mhz']:.6f} MHz, SNR {row['snr']:.1f}")
    return update
''')

markdown('inspect-guide', '''
### Inspect the FID and current frequency
Acquire the current sequence and display the time trace, magnitude FFT, peak and linewidth. This FWHM uses the **magnitude spectrum**, unlike Auto-Shim absorption-spectrum acceptance metrics. FFT interpolation does not improve true resolution. Shared SNR processing crops the FID, removes DC and uses no Hann window: `(peak - background median) / background standard deviation`. The default background is above 150 kHz, with an out-of-search-band fallback if needed. Calibration additionally checks peak prominence/decay to reject filtered noise.
''')
code('inspect-fid', '''
with mag.measurement_session(gui, recovery_ms) as (sequence, stop):
    mag.require_fid(sequence)
    scan, ch0, ch1 = mag.acquire_one(gui, sequence, averages=averages,
                                   recovery_ms=recovery_ms, stop=stop)
    fid, fs_hz = mag.select_rx_window(scan, ch0, ch1, sequence, channel=channel)
    frequency, spectrum = mag.fid_spectrum(fid, fs_hz, start_us=start_us)
    fid_metrics = mag.estimate_fwhm(frequency, spectrum, target_peak_khz=target_if_khz)
    rx_section = core_api.find_section(sequence, core_api.rx_windows_from_sequence(sequence)[0]['section_id'])
    commanded_tx_mhz = mag.first_tx(sequence)['frequency_ch0'] * pll_multi
    actual_lo_mhz = rx_section['frequency_ch1'] * pll_multi
    inferred_larmor_mhz = actual_lo_mhz + fid_metrics['peak_khz'] / 1000
    show_table([dict(commanded_tx_mhz=commanded_tx_mhz, actual_lo_mhz=actual_lo_mhz,
                    inferred_larmor_mhz=inferred_larmor_mhz if fid_metrics['usable'] else None,
                    **fid_metrics)])
    mag.plot_signal(fid, fs_hz, start_us=start_us, target_if_khz=target_if_khz)
del scan, ch0, ch1, fid, frequency, spectrum
''')

markdown('calibration-guide', '''
### Calibrate and verify Larmor
Use after finding a reliable FID. Corrections are bounded to ±5 kHz, verifying actual IF at 100 kHz ±50 Hz. `fid_converge_retry_number` sets the total pass limit (default 3). `calibrate_by_avg` uses the median of `averages` independent frequency estimates per pass. Every scan must pass quality checks. Invalid signals or excessive corrections fail explicitly. Use the frequency sweep below to find a missing FID first.

Successful calibration fills Quick Config TX/RX with sequence-field frequencies, already divided by `pll_multi`. The complete result is in `calibrated_sequence`. Updating Quick Config does not program or trigger a sequence. Run **Apply calibration** below or regenerate the FID to load the calibrated sequence.
''')
code('calibrate-larmor', '''
calibrated_sequence = None
calibration_report = None
with mag.measurement_session(gui, recovery_ms) as (sequence, stop):
    calibration_source = deepcopy(sequence)
    calibration_multiplier = mag.positive(pll_multi, 'pll_multi')
    mag.require_fid(sequence)
    def calibration_acquire(candidate):
        result, a, b = mag.acquire_one(gui, candidate, averages=1 if calibrate_by_avg else averages,
                                      recovery_ms=recovery_ms, stop=stop)
        window0, sample_rate = mag.select_rx_window(result, a, b, candidate, channel=0)
        window1, _ = mag.select_rx_window(result, a, b, candidate, channel=1)
        return window0, window1, sample_rate
    verified_fid, calibrated_sequence, calibration_report = calibrate_fid(
        calibration_acquire, sequence, pll_multi=calibration_multiplier, start_us=start_us,
        target_if_hz=target_if_khz * 1000, tolerance_hz=50,
        max_correction_hz=5000, max_passes=fid_converge_retry_number,
        frequency_samples=averages if calibrate_by_avg else 1, tr_ms=0, stop_event=stop)
    show_table([dict(before_tx_mhz=mag.first_tx(sequence)['frequency_ch0'] * calibration_multiplier,
                    calibrated_tx_mhz=calibration_report['actual_tx_hz'] / 1e6,
                    actual_lo_mhz=calibration_report['actual_lo_hz'] / 1e6,
                    verified_if_khz=calibration_report['measured_if_hz'] / 1000,
                    passes=calibration_report['passes'],
                    frequency_aggregation=calibration_report['frequency_aggregation'],
                    frequency_samples=calibration_report['frequency_samples'])])
    mag.plot_signal(verified_fid[0], verified_fid[2], start_us=start_us,
                    title='Final calibration FID' if calibrate_by_avg else 'Verified FID',
                    target_if_khz=target_if_khz)
gui.update_quick_config_frequencies(calibrated_sequence)
del verified_fid
''')
markdown('apply-guide', '''
**Apply calibration (optional)**: update the GUI sequence and Auto-Shim multiplier, and save the full sequence. Changes to the source sequence or multiplier after calibration require recalibration.
''')
code('apply-calibration', '''
from src_v3_9.runtime_resources import exclusive_task
with exclusive_task('Apply notebook frequency calibration'):
    if calibrated_sequence is None or not calibration_report['converged']:
        raise RuntimeError('Run Larmor calibration successfully first.')
    if gui.get_current_sequence(copy_sequence=True) != calibration_source or pll_multi != calibration_multiplier:
        raise RuntimeError('Sequence or multiplier changed; recalibrate first.')
    gui.require_initialized_overlay()
    # Reuse the same validated editor/preview/apply path as generated sequences.
    message = gui._seq_panel.load_sequence_dict(calibrated_sequence, source_label='Verified Larmor calibration')
    gui.update_quick_config_frequencies(calibrated_sequence)
    gui._shim_panel.pll_multi.value = calibration_multiplier
    output_root.mkdir(parents=True, exist_ok=True)
    calibrated_path = output_root / f"FID_calibrated_{datetime.now():%Y%m%d_%H%M%S_%f}.txt"
    calibrated_path.write_text(json.dumps(calibrated_sequence, indent=2), encoding='utf-8')
    print(message)
    print(f'Sequence saved: {calibrated_path.resolve()}')
''')

markdown('fid-sweep-guide', '''
### Find the FID with a frequency sweep
Sweep actual RF around current TX: default ±20 kHz, 21 points. TX and LO move together with a 100 kHz difference. Automatic Larmor feedback is disabled during sweeps so it cannot alter the scanned variable. Retain the metrics and best candidate trace, then rank candidates by SNR.

After selecting a candidate, set GUI TX to actual TX / `pll_multi` and RX to (actual TX - 0.1 MHz) / `pll_multi`, then calibrate Larmor. If no reliable candidate exists, check excitation, receiver bandwidth and the search range; noise peaks are not applied automatically.
''')
code('sweep-fid', '''
fid_half_span_mhz = 0.020
fid_frequency_points = 21
with mag.measurement_session(gui, recovery_ms) as (sequence, stop):
    center_mhz = mag.first_tx(sequence)['frequency_ch0'] * pll_multi
    frequencies_mhz = np.linspace(center_mhz - fid_half_span_mhz,
                                 center_mhz + fid_half_span_mhz, fid_frequency_points)
    fid_sweep_rows, best_fid = mag.frequency_sweep(gui, sequence, frequencies_mhz,
        pll_multi=pll_multi, target_if_khz=target_if_khz, averages=averages,
        recovery_ms=recovery_ms, channel=channel, start_us=start_us, stop=stop,
        progress=progress_display('FID search'))
show_table(sorted(fid_sweep_rows, key=lambda row: row['snr'], reverse=True))
if best_fid is not None:
    mag.plot_signal(best_fid['signal'], best_fid['fs_hz'], start_us=start_us,
        title=f"Best candidate TX {best_fid['metrics']['actual_tx_mhz']:.6f} MHz",
        target_if_khz=target_if_khz)
else:
    print('No credible FID candidate in this range.')
''')

markdown('echo-guide', '''
### Echo frequency sweep
Load a verified echo sequence first. `echo_rx_index` is the zero-based RX window in execution order; separate echoes are not concatenated for FFT. Preserve pulse widths and phases while scanning the shared TX/LO frequencies.
''')
code('sweep-echo', '''
echo_rx_index = 0
echo_start_us = 0.0
echo_half_span_mhz = 0.020
echo_frequency_points = 21
with mag.measurement_session(gui, recovery_ms) as (sequence, stop):
    if sum(s['section_type'] == 0 for s in sequence['SectionConfig'].values()) < 2:
        raise ValueError('Load an echo sequence with excitation and refocusing pulses first.')
    center_mhz = mag.first_tx(sequence)['frequency_ch0'] * pll_multi
    frequencies_mhz = np.linspace(center_mhz - echo_half_span_mhz,
                                 center_mhz + echo_half_span_mhz, echo_frequency_points)
    echo_sweep_rows, best_echo = mag.frequency_sweep(gui, sequence, frequencies_mhz,
        pll_multi=pll_multi, target_if_khz=target_if_khz, averages=averages,
        recovery_ms=recovery_ms, channel=channel, rx_index=echo_rx_index,
        start_us=echo_start_us, stop=stop, fid=False, progress=progress_display('Echo search'))
show_table(sorted(echo_sweep_rows, key=lambda row: row['snr'], reverse=True))
if best_echo is not None:
    mag.plot_signal(best_echo['signal'], best_echo['fs_hz'], start_us=echo_start_us,
                    title='Best echo candidate', target_if_khz=target_if_khz)
else:
    print('No credible echo candidate in this range.')
''')

markdown('nutation-guide', '''
### Nutation: excitation pulse-width sweep
Load an FID and apply calibrated frequencies first. Change only the first TX pulse width; preserve frequency and RF amplitude. Default: 10–300 µs, 30 points, with exactly `averages` scans per point. Inspect the magnitude-spectrum peak near target IF and the oscillation pattern to identify the first maximum. The global maximum alone does not establish a 90-degree pulse.
''')
code('nutation', '''
pulse_widths_us = mag.scan_values(np.linspace(10, 300, 30), 'pulse_widths_us')
nutation_rows = []
with mag.measurement_session(gui, recovery_ms) as (sequence, stop):
    mag.require_fid(sequence)
    status = display('Nutation', display_id=True)
    for point, width_us in enumerate(pulse_widths_us):
        candidate = mag.set_first_tx_width(sequence, width_us)
        scan, ch0, ch1 = mag.acquire_one(gui, candidate, averages=averages,
                                       recovery_ms=recovery_ms, stop=stop)
        signal, fs_hz = mag.select_rx_window(scan, ch0, ch1, candidate, channel=channel)
        frequency, spectrum = mag.fid_spectrum(signal, fs_hz, start_us=start_us)
        band = np.abs(frequency - target_if_khz) <= 40
        if not np.any(band):
            raise ValueError('Target IF is outside sampled bandwidth.')
        nutation_rows.append(dict(width_us=float(width_us), peak_magnitude=float(spectrum[band].max())))
        status.update(f'Nutation {point + 1}/{len(pulse_widths_us)}: {width_us:.1f} µs')
show_table(nutation_rows)
fig, ax = plt.subplots(figsize=(8, 3))
ax.plot([r['width_us'] for r in nutation_rows], [r['peak_magnitude'] for r in nutation_rows], '.-')
ax.set(xlabel='TX pulse width (µs)', ylabel='Magnitude FFT peak', title='Nutation')
plt.show()
plt.close(fig)
del scan, ch0, ch1, signal, frequency, spectrum
''')

markdown('tocsy-guide', '''
### TOCSY t1 acquisition and 2D preview
Load `src_v3_9/Sequences/ADVSEQ_04_2D_TOCSY_MLEV17_v2_delay_5us.txt` and verify frequencies, pulse widths/amplitudes and mixing time. The template does not imply calibrated pulses. The code edits t1 by section name; `recycle_delay_us=None` preserves actual d1, regardless of timing text in section names.

Each t1 point uses full sequence programming, verification and averaged acquisition. Write rows directly to `fid.npy` in a new folder; `metadata.json` records completed rows and completion status. Interrupting does not mark unmeasured rows successful. Limits: 256 t1 points and a 16 MiB stored matrix. This tool does not resume partial acquisitions.
''')
code('tocsy-acquisition', '''
tocsy_t1_section = 'TOCSY_t1_evolution_00001.0us_update_per_scan'
tocsy_recycle_section = 'TOCSY_d1_recycle_delay_1s'
t1_start_us = 500.0
t1_step_us = 500.0
t1_points = 20
tocsy_rx_index = 0
recycle_delay_us = None

mag.positive(t1_step_us, 't1_step_us')
if type(t1_points) is not int or not 2 <= t1_points <= 256:
    raise ValueError('t1_points must be an integer from 2 to 256.')
t1_values_us = mag.scan_values(t1_start_us + np.arange(t1_points) * t1_step_us, 't1_values_us')
tocsy_data = None
tocsy_folder = None
with mag.measurement_session(gui, recovery_ms) as (sequence, stop):
    if core_api.find_section(sequence, tocsy_t1_section)['section_type'] != 2:
        raise ValueError('t1 must select a delay section.')
    if recycle_delay_us is not None:
        if core_api.find_section(sequence, tocsy_recycle_section)['section_type'] != 2:
            raise ValueError('Recycle time must select a delay section.')
        core_api.set_section_delay(sequence, tocsy_recycle_section, mag.positive(recycle_delay_us, 'recycle_delay_us'))
    tocsy_metadata = dict(complete=False, completed_rows=0, channel=channel,
        rx_index=tocsy_rx_index, pll_multi=pll_multi, target_if_khz=target_if_khz,
        start_us=start_us, averages=averages, recovery_ms=recovery_ms,
        t1_section=tocsy_t1_section, t1_values_us=t1_values_us.tolist(), base_sequence=sequence)
    status = display('TOCSY', display_id=True)
    try:
        for point, t1_us in enumerate(t1_values_us):
            candidate = core_api.copy_sequence(sequence)
            core_api.set_section_delay(candidate, tocsy_t1_section, t1_us)
            scan, ch0, ch1 = mag.acquire_one(gui, candidate, averages=averages,
                                           recovery_ms=recovery_ms, stop=stop)
            signal, fs_hz = mag.select_rx_window(scan, ch0, ch1, candidate,
                                                channel=channel, rx_index=tocsy_rx_index)
            if tocsy_data is None:
                matrix_bytes = t1_points * len(signal) * np.dtype('float32').itemsize
                if matrix_bytes > 16 * MIB:
                    raise MemoryError('TOCSY matrix exceeds 16 MiB; reduce t1 points or RX sampling.')
                ensure_memory_budget(64 * MIB + matrix_bytes * 12, label='Notebook TOCSY')
                tocsy_folder = output_root / f"TOCSY_{datetime.now():%Y%m%d_%H%M%S_%f}"
                tocsy_folder.mkdir(parents=True, exist_ok=False)
                np.save(tocsy_folder / 't1_us.npy', t1_values_us)
                tocsy_data = np.lib.format.open_memmap(tocsy_folder / 'fid.npy', mode='w+',
                    dtype='float32', shape=(t1_points, len(signal)))
                tocsy_metadata.update(sample_rate_hz=fs_hz, samples_per_row=len(signal))
            if len(signal) != tocsy_data.shape[1] or fs_hz != tocsy_metadata['sample_rate_hz']:
                raise ValueError('RX sampling changed during t1 acquisition.')
            tocsy_data[point] = signal
            tocsy_data.flush()
            tocsy_metadata['completed_rows'] = point + 1
            tocsy_metadata['complete'] = point + 1 == t1_points
            (tocsy_folder / 'metadata.json').write_text(json.dumps(tocsy_metadata, indent=2), encoding='utf-8')
            status.update(f'TOCSY {point + 1}/{t1_points}: t1 = {t1_us:.1f} µs')
    finally:
        if tocsy_data is not None:
            tocsy_data.flush()
        del tocsy_data
if tocsy_folder is not None:
    print(f'Data saved: {tocsy_folder.resolve()}')
del scan, ch0, ch1, signal
''')
markdown('tocsy-preview-guide', '''
The 2D FFT is an acquisition-quality preview of real ADC data. It does not implement States/TPPI indirect quadrature or complete phase cycling, and is not a quantitative, phase-corrected TOCSY absorption spectrum. Only completed acquisitions can be previewed.
''')
code('tocsy-preview', '''
if tocsy_folder is None:
    raise RuntimeError('Complete the TOCSY acquisition first.')
metadata = json.loads((tocsy_folder / 'metadata.json').read_text(encoding='utf-8'))
if not metadata['complete']:
    raise RuntimeError(f"Only {metadata['completed_rows']} rows completed; no full 2D preview.")
matrix = np.load(tocsy_folder / 'fid.npy', mmap_mode='r')
try:
    ensure_memory_budget(64 * MIB + matrix.nbytes * 12, label='TOCSY FFT preview')
    first_sample = int(np.ceil(metadata['start_us'] * metadata['sample_rate_hz'] / 1e6))
    if matrix.shape[1] - first_sample < 16:
        raise ValueError('Too few RX samples after start_us.')
    preview_data = np.array(matrix[:, first_sample:], dtype='float64')
finally:
    del matrix
preview_data -= np.mean(preview_data, axis=1, keepdims=True)
direct_fft = np.fft.rfft(preview_data, axis=1)
f2_khz = np.fft.rfftfreq(preview_data.shape[1], 1 / metadata['sample_rate_hz']) / 1000
band = np.abs(f2_khz - metadata['target_if_khz']) <= 40
if not np.any(band):
    raise ValueError('Target IF is outside sampled bandwidth.')
tocsy_spectrum = np.abs(np.fft.fftshift(np.fft.fft(direct_fft[:, band], axis=0), axes=0))
times = np.load(tocsy_folder / 't1_us.npy')
f1_hz = np.fft.fftshift(np.fft.fftfreq(len(times), (times[1] - times[0]) * 1e-6))
fig, ax = plt.subplots(figsize=(9, 4))
mesh = ax.pcolormesh(f2_khz[band], f1_hz, tocsy_spectrum, shading='auto')
ax.set(xlabel='Direct IF (kHz)', ylabel='Indirect frequency (Hz)', title='TOCSY magnitude preview')
fig.colorbar(mesh, ax=ax, label='Magnitude')
plt.show()
plt.close(fig)
del preview_data, direct_fft, tocsy_spectrum
''')
markdown('cleanup-guide', '''
### Release measurement caches
Sweeps retain only the best trace; figures are closed after display. Run this cell after long experiments to release retained data and idle GUI acquisition resources. Saved TOCSY files remain on disk.
''')
code('release-measurements', '''
import gc
for name in ('best_fid', 'best_echo', 'scan', 'ch0', 'ch1', 'fid', 'signal',
             'spectrum', 'frequency', 'verified_fid', 'preview_data', 'direct_fft',
             'tocsy_spectrum', 'calibration_acquire', 'fig', 'ax', 'mesh'):
    globals().pop(name, None)
gui.release_idle_memory()
gc.collect()
print('Idle measurement buffers released.')
''')

nbformat.validate(notebook)
target = ROOT / 'LAUNCH_V3_9_MainGUI_MagMeasurement.ipynb'
nbformat.write(notebook, target)
print(target)
