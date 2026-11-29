"""Explicit-section paired-TE GRE B0 mapping and a subvoxel signal-level demo.

This is non-slice-selective Cartesian XY encoding: the object is projected along
Z. It is not FASTMAP, a selected slice, or a volumetric B0 measurement. The demo
uses calibrated gradients and baseband complex samples; two arbitrary ADC inputs
must not be treated as I/Q without a measured receiver calibration.
"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import json
import math

import numpy as np

from . import fpga_mri


def _spec(kind, default, low, high, unit, help):
    return dict(type=kind, default=default, min=low, max=high, unit=unit, help=help)


PARAMETER_SCHEMA = {
    'acquisition_mode': dict(type='str', default='paired_gre', choices=['paired_gre', 'dual_gre'], unit='', help='Paired GRE uses two separate excitations per PE line; dual GRE uses two echoes after one excitation.'),
    'matrix_x': _spec('int', 16, 8, 64, 'pixels', 'Readout samples per echo; even.'),
    'matrix_y': _spec('int', 16, 8, 64, 'lines', 'Phase-encoding lines; paired GRE needs twice this many scans.'),
    'fov_x_mm': _spec('float', 8.0, 5.0, 200.0, 'mm', 'Requested X FOV; actual FOV uses rounded readout DAC.'),
    'fov_y_mm': _spec('float', 8.0, 5.0, 200.0, 'mm', 'Y reconstruction extent; actual quantized ky is used.'),
    'tube_diameter_mm': _spec('float', 5.0, 1.0, 50.0, 'mm', 'Circular tube cross-section; no Z slice selection.'),
    'dwell_us': _spec('float', 64.0, 1.0, 1000.0, 'us', 'ADC sample interval; default 64 us supports 8 mm FOV with the 50 uT/mm XY limit.'),
    'te1_ms': _spec('float', 1.7, 0.1, 100.0, 'ms', 'RF midpoint to first readout kx=0 center.'),
    'te2_ms': _spec('float', 1.9, 0.2, 200.0, 'ms', 'Second paired excitation TE; default 200 us spacing gives a principal interval of +/-2500 Hz. RMS is not a bound on local offsets.'),
    'tr_ms': _spec('float', 100.0, 1.0, 10000.0, 'ms', 'Start-to-start duration of each PE scan, including trailing delay.'),
    'rf_us': _spec('float', 90.0, 0.05, 10000.0, 'us', 'Nonselective excitation duration; calibrated flip angle is external.'),
    'rf_tx_mhz': _spec('float', 10.0, 0.001, 100.0, 'MHz', 'Larmor/TX frequency; used to convert sample field ppm to Hz.'),
    'rf_rx_mhz': _spec('float', 10.0, 0.001, 100.0, 'MHz', 'RX frequency; demo samples are complex baseband with offset from TX.'),
    'pe_us': _spec('float', 500.0, 5.0, 10000.0, 'us', 'Phase-encoding and Y rewind duration.'),
    'gradient_guard_us': _spec('float', 5.0, 5.0, 1000.0, 'us', 'Readout-gradient setup interval before RX; included in prephasing.'),
    'reference_dac': _spec('int', 2048, 1, 4094, 'DAC', 'Equal XYZ reference; neutral gradient signal equals reference.'),
    'xy_max_gradient_ut_per_mm': _spec('float', 50.0, 0.001, 1000.0, 'uT/mm', 'User hardware constraint: each X/Y axis at positive full-scale DAC difference.'),
    'full_scale_delta_dac': _spec('int', 2047, 1, 2047, 'DAC', 'DAC difference at the stated gradient maximum; Z maximum is twice XY and unused here.'),
    'gyromagnetic_mhz_per_t': _spec('float', 42.577478461, 1.0, 100.0, 'MHz/T', 'Proton gamma/(2 pi); Hz/mm/DAC is derived from this and the stated XY gradient limit.'),
    'mask_fraction': _spec('float', 0.2, 0.01, 0.9, 'peak fraction', 'Both reconstructed echo magnitudes must exceed this fraction of their own peaks.'),
    'min_snr': _spec('float', 5.0, 3.0, 100.0, 'amplitude / noise sigma', 'Both echoes must exceed robust complex-image noise estimates; prevents noise-only maps.'),
    'demo_offset_hz': _spec('float', 0.0, -20000.0, 20000.0, 'Hz', 'Simulator mean B0 offset; separate from zero-mean mixed-field RMS.'),
    'demo_mixed_rms_ppm': _spec('float', 10.0, 0.0, 500.0, 'ppm RMS', 'Mixed spatial field centered/scaled inside the tube; default 10 ppm at 10 MHz is 100 Hz RMS. Zero selects the unscaled polynomial test field.'),
    'demo_gx_hz_per_mm': _spec('float', 0.4, -20.0, 20.0, 'Hz/mm', 'Simulator residual linear X field.'),
    'demo_gy_hz_per_mm': _spec('float', -0.3, -20.0, 20.0, 'Hz/mm', 'Simulator residual linear Y field.'),
    'demo_curvature_hz_per_mm2': _spec('float', 0.01, -1.0, 1.0, 'Hz/mm^2', 'Simulator quadratic field coefficient.'),
    'demo_t2star_ms': _spec('float', 30.0, 1.0, 1000.0, 'ms', 'Intrinsic/local transverse decay only; macroscopic field dephasing is explicitly integrated and is not counted again here.'),
    'subvoxel_factor': _spec('int', 64, 1, 64, 'isochromats per pixel axis', 'Power-of-two subvoxel integration, default 64. Memory-bounded blocks preserve all isochromats; normal runs limited to 1048576.'),
    'demo_noise': _spec('float', 0.0001, 0.0, 0.1, 'normalized k-space', 'Independent real/imaginary Gaussian noise standard deviation.'),
    'seed': _spec('int', 42, 0, 2147483647, '', 'Repeatable local simulation seed.'),
}
DEFAULT_PARAMS = {name: spec['default'] for name, spec in PARAMETER_SCHEMA.items()}
_INTEGRATION_FACTORS = (1, 2, 4, 8, 16, 32, 64, 128)
_MAX_BLOCK_CELLS = 32768


class MappingCancelled(Exception):
    """A local mapping run was cancelled; no hardware side effects exist."""


def validate_params(params=None):
    incoming = {} if params is None else dict(params)
    unknown = incoming.keys() - PARAMETER_SCHEMA.keys()
    if unknown:
        raise ValueError(f'Unknown B0 parameters: {sorted(unknown)}')
    p = dict(DEFAULT_PARAMS, **incoming)
    for key, spec in PARAMETER_SCHEMA.items():
        value = p[key]
        if spec['type'] == 'str':
            if value not in spec['choices']:
                raise ValueError(f'{key} must be one of {spec["choices"]}.')
            continue
        if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, float, np.integer, np.floating)):
            raise ValueError(f'{key} must be {spec["type"]}.')
        if not math.isfinite(value) or not spec['min'] <= value <= spec['max']:
            raise ValueError(f'{key} must be within [{spec["min"]}, {spec["max"]}].')
        if spec['type'] == 'int' and float(value) != int(value):
            raise ValueError(f'{key} must be an integer.')
        p[key] = int(value) if spec['type'] == 'int' else float(value)
    if p['matrix_x'] % 2 or p['matrix_y'] % 2:
        raise ValueError('matrix_x and matrix_y must be even.')
    if p['te2_ms'] <= p['te1_ms']:
        raise ValueError('te2_ms must exceed te1_ms.')
    if p['tube_diameter_mm'] >= min(p['fov_x_mm'], p['fov_y_mm']):
        raise ValueError('Tube diameter must fit within both FOV dimensions.')
    if p['subvoxel_factor'] not in _INTEGRATION_FACTORS[:-1]:
        raise ValueError('subvoxel_factor must be one of 1, 2, 4, 8, 16, 32, 64.')
    if p['matrix_x'] * p['matrix_y'] * p['subvoxel_factor']**2 > 1048576:
        raise ValueError('Simulation exceeds 1048576 isochromats; reduce matrix or subvoxel_factor.')
    ticks = p['dwell_us'] * 100
    if not math.isclose(ticks, round(ticks), abs_tol=1e-7, rel_tol=0):
        raise ValueError('dwell_us must be an integer number of 0.01 us ADC clocks.')
    return p


def gradient_calibration(p):
    """Hz/mm per DAC difference, derived once from physical field limits."""
    return p['xy_max_gradient_ut_per_mm'] * p['gyromagnetic_mhz_per_t'] / p['full_scale_delta_dac']


def _integration_shape(p, integration_factor=None):
    factor = p['subvoxel_factor'] if integration_factor is None else integration_factor
    if isinstance(factor, (bool, np.bool_)) or not isinstance(factor, (int, np.integer)) or factor not in _INTEGRATION_FACTORS:
        raise ValueError('Integration factor must be an explicitly supported integer power of two, 1..128.')
    sf = int(factor)
    total = p['matrix_x'] * p['matrix_y'] * sf * sf
    limit = 1048576 if integration_factor is None else 4194304
    if total > limit:
        raise ValueError(f'Integration exceeds {limit} isochromats; reduce matrix or integration factor.')
    xs, ys = p['matrix_x'] * sf, p['matrix_y'] * sf
    # Halo rows reproduce global finite differences at block boundaries.
    rows = max(1, _MAX_BLOCK_CELLS // xs - 2)
    return sf, xs, ys, rows


def estimate_peak_bytes(params=None, integration_factor=None):
    """Conservative incremental peak for the bounded integrator, not process RSS.

    Includes halo/block temporaries, both-echo partial sums, final arrays and
    sequence objects, plus 32 MiB allocator/library margin. Float64/complex128
    accuracy and all requested isochromats are retained.
    """
    p = validate_params(params)
    sf, xs, ys, rows = _integration_shape(p, integration_factor)
    block_cells = min(ys, rows + 2) * xs
    partial = 2 * p['matrix_x'] * ys * np.dtype(np.complex128).itemsize
    coordinates = (xs + ys) * 8
    output_and_plan = 4096 * p['matrix_x'] * p['matrix_y'] + 32768 * p['matrix_y']
    return int(32 * 1024**2 + block_cells * 192 + partial + coordinates + output_and_plan)


def _ticks_us(value):
    # Store exact hundredths with a tiny upward representational guard: the
    # existing hardware encoder int(delay * 100) must reproduce these ticks.
    clocks = int(round(float(value) * 100))
    result = clocks / 100
    if int(result * 100) != clocks:
        result = np.nextafter(result, np.inf).item()
    return result


def _section(index, delay_us, p, *, dx=0, dy=0, dz=0, kind=2, reset=False):
    ref = 0 if reset else p['reference_dac']
    values = [ref + int(v) for v in (dx, dy, dz)]
    if max(abs(int(v)) for v in (dx, dy)) > p['full_scale_delta_dac']:
        raise ValueError('Gradient request exceeds the XY full-scale gradient limit; increase dwell/PE duration or FOV.')
    if any(not 0 <= value <= 4095 for value in values):
        raise ValueError('Gradient request exceeds the calibrated 12-bit DAC range; increase duration/FOV or change calibration.')
    return dict(section_id=index, section_type=kind, delay=_ticks_us(delay_us),
                mux=int(kind == 1), phase_ch0=0.0, phase_ch1=0.0,
                frequency_ch0=p['rf_tx_mhz'], frequency_ch1=p['rf_rx_mhz'],
                rstn=0 if reset else 1,
                x_gradient=values[0], y_gradient=values[1], z_gradient=values[2],
                x_ref=ref, y_ref=ref, z_ref=ref, trigger_mode=0)


def sequence_trajectory(sequence, params):
    """Integrate compiled DAC levels; return sample positions/times, not nominal inputs."""
    p = validate_params(params)
    exp = sequence['ExpConfig']
    if exp['cycle_repetition_number'] != 1 or exp['experiment_repetition_number'] != 1:
        raise ValueError('Mapping trajectory requires explicit single-pass sections; expand repetitions first.')
    seconds, moment = 0.0, np.zeros(3)
    k, t, rf_center = [], [], None
    cal = np.array([gradient_calibration(p), gradient_calibration(p), 0.0])
    for sec in sorted(sequence['SectionConfig'].values(), key=lambda s: s['section_id']):
        if sec['z_gradient'] != sec['z_ref']:
            raise ValueError('This XY projection trajectory does not support Z encoding; supply a calibrated 3D model.')
        duration = int(sec['delay'] * 100) / 1e8
        gradient = np.array([sec[f'{a}_gradient'] - sec[f'{a}_ref'] for a in 'xyz']) * cal
        if sec['section_type'] == 0:
            if rf_center is not None:
                raise ValueError('Dual-GRE plan expects one excitation per PE scan.')
            rf_center = seconds + duration / 2
            # Nonselective excitation occurs at zero gradient in this sequence.
            moment = np.zeros(3)
        if sec['section_type'] == 1:
            sample_t = (np.arange(p['matrix_x']) + 0.5) * p['dwell_us'] * 1e-6
            if sample_t[-1] >= duration:
                raise ValueError('RX duration does not contain every requested sample.')
            k.append(moment[None, :] + sample_t[:, None] * gradient[None, :])
            t.append(seconds + sample_t)
        moment += duration * gradient
        seconds += duration
    expected_echoes = 1 if p['acquisition_mode'] == 'paired_gre' else 2
    if rf_center is None or len(k) != expected_echoes:
        raise ValueError(f'Mapping sequence must contain one RF excitation and {expected_echoes} RX window(s).')
    return dict(k_per_mm=np.asarray(k), sample_times_s=np.asarray(t) - rf_center,
                final_moment_per_mm=moment, duration_s=seconds, rf_center_s=rf_center)


def build_mapping_plan(params=None):
    p = validate_params(params)
    nx, ny = p['matrix_x'], p['matrix_y']
    dwell = p['dwell_us'] * 1e-6
    guard, ro_us, pe_us = map(_ticks_us, [p['gradient_guard_us'], nx*p['dwell_us'], p['pe_us']])
    cal = gradient_calibration(p)
    read_dac = int(round(1 / (p['fov_x_mm'] * dwell * cal)))
    if read_dac < 1:
        raise ValueError('Readout gradient quantizes to zero; adjust dwell/FOV/calibration.')
    pe_indices = np.arange(ny) - ny // 2
    pe_dacs = np.rint(pe_indices / (p['fov_y_mm'] * pe_us * 1e-6 * cal)).astype(int)
    if len(set(pe_dacs)) != ny:
        raise ValueError('Phase-encoding steps collapse onto duplicate DAC codes; revise PE duration/FOV.')
    paired = p['acquisition_mode'] == 'paired_gre'
    sequences, trajectories, schedule = [], [], []
    for line, pe_dac in enumerate(pe_dacs):
        for chosen_echo in (range(2) if paired else range(1)):
            sections = {}
            def add(name, duration, **kwargs):
                minimum = .05 if kwargs.get('kind') == 0 else 5.0
                if duration < minimum - 1e-8:
                    raise ValueError(f'{name} needs at least {minimum:g} us; increase TE/TR or reduce readout/preparation duration.')
                sections[name] = _section(len(sections), duration, p, **kwargs)
            add('StartReset', 20, reset=True)
            add('ReferenceSettle', 20)
            add('Excitation', p['rf_us'], kind=0)
            rf_center = 40 + _ticks_us(p['rf_us']) / 2
            add('PostRFGuard', 5)
            add('PhaseEncode', pe_us, dy=pe_dac)
            add('XPrephase', ro_us / 2 + guard, dx=-read_dac)
            target_echoes = [chosen_echo] if paired else [0, 1]
            for position, echo in enumerate(target_echoes):
                if position:
                    add('XRewindBetweenEchoes', ro_us + guard, dx=-read_dac)
                now = sum(sec['delay'] for sec in sections.values())
                add(f'WaitTE{echo+1}', rf_center + p[f'te{echo+1}_ms'] * 1000 - ro_us/2 - guard - now)
                add(f'Readout{echo+1}Setup', guard, dx=read_dac)
                add(f'Echo{echo+1}', ro_us, dx=read_dac, kind=1)
            add('XRewindFinal', ro_us / 2, dx=-read_dac)
            add('YRewindFinal', pe_us, dy=-pe_dac)
            now = sum(sec['delay'] for sec in sections.values())
            add('TRRecovery', p['tr_ms'] * 1000 - now)
            sequence = dict(ExpConfig=dict(nr_sections=len(sections), start_repeat_pointer=1,
                                end_repeat_pointer=len(sections)-2, cycle_repetition_number=1,
                                experiment_repetition_number=1), SectionConfig=sections)
            sequence = fpga_mri.normalize_sequence(sequence)
            trajectory = sequence_trajectory(sequence, p)
            sequences.append(sequence); trajectories.append(trajectory)
            schedule.append(dict(pe_index=int(line), echo_index=int(chosen_echo) if paired else None,
                                 te_ms=float(np.interp(0, trajectory['k_per_mm'][0,:,0], trajectory['sample_times_s'][0]))*1000))
    if paired:
        k = np.concatenate([tr['k_per_mm'] for tr in trajectories[:2]], axis=0)
        sample_times = np.concatenate([tr['sample_times_s'] for tr in trajectories[:2]], axis=0)
        ky = np.array([trajectories[2*j]['k_per_mm'][0,0,1] for j in range(ny)])
    else:
        k, sample_times = trajectories[0]['k_per_mm'], trajectories[0]['sample_times_s']
        ky = np.array([tr['k_per_mm'][0,0,1] for tr in trajectories])
    tes = [float(np.interp(0, k[e,:,0], sample_times[e])) for e in range(2)]
    if not np.allclose(k[0,:,0], k[1,:,0], atol=1e-10):
        raise ValueError('The paired echoes must sample matching kx coordinates.')
    actual_fov_x = 1 / (read_dac * cal * dwell)
    rms_hz = p['demo_mixed_rms_ppm'] * p['rf_tx_mhz']
    read_hz_mm = read_dac * cal
    displacement_mm = rms_hz / read_hz_mm
    return dict(params=p, sequences=sequences, trajectories=trajectories, scan_schedule=schedule,
        kx_per_mm=k[0,:,0], ky_per_mm=ky, sample_times_s=sample_times,
        metadata=dict(te1_ms=tes[0]*1000, te2_ms=tes[1]*1000, delta_te_ms=(tes[1]-tes[0])*1000,
            unambiguous_hz=1/(2*(tes[1]-tes[0])), fov_x_mm=actual_fov_x,
            requested_fov_x_mm=p['fov_x_mm'], fov_y_mm=p['fov_y_mm'],
            scan_count=len(sequences), rx_samples_per_echo=nx, sample_dwell_us=p['dwell_us'],
            adc_clock_div=int(round(p['dwell_us']*100)), duration_per_scan_ms=trajectories[0]['duration_s']*1000,
            acquisition_mode=p['acquisition_mode'], sample_time_convention='center_of_dwell_interval',
            timing_origin='RF pulse midpoint; programmed timing, not measured ADC latency',
            readout_dac_delta=read_dac, pe_dac_deltas=pe_dacs.tolist(),
            gradient_hz_per_mm_dac=cal, xy_max_gradient_ut_per_mm=p['xy_max_gradient_ut_per_mm'],
            z_max_gradient_ut_per_mm=2*p['xy_max_gradient_ut_per_mm'], z_encoding_used=False,
            readout_gradient_hz_per_mm=read_hz_mm,
            readout_gradient_ut_per_mm=read_hz_mm/p['gyromagnetic_mhz_per_t'],
            sample_field_rms_hz=rms_hz, expected_rms_displacement_mm=displacement_mm,
            geometry_precondition_limited=bool(displacement_mm > p['tube_diameter_mm']*.1),
            adc_nyquist_hz=1/(2*dwell), encoding_tube_halfband_hz=read_hz_mm*p['tube_diameter_mm']/2,
            scope='2D non-slice-selective projection along Z; not a slice or FASTMAP',
            calibration=f'XY maximum {p["xy_max_gradient_ut_per_mm"]:g} uT/mm at +{p["full_scale_delta_dac"]} DAC by user specification; quantitative hardware use still needs calibration'))


def _coordinates(plan):
    p, m = plan['params'], plan['metadata']
    return ((np.arange(p['matrix_x']) - p['matrix_x'] // 2) * m['fov_x_mm'] / p['matrix_x'],
            (np.arange(p['matrix_y']) - p['matrix_y'] // 2) * m['fov_y_mm'] / p['matrix_y'])


def validate_mapping_plan(plan):
    """Recompile every stored sequence and compare encoding/timing to its contract."""
    p = validate_params(plan['params'])
    expected = build_mapping_plan(p)
    if len(plan.get('sequences', [])) != len(expected['sequences']):
        raise ValueError('Mapping plan scan count does not match the acquisition mode.')
    for key in ['kx_per_mm', 'ky_per_mm', 'sample_times_s']:
        if np.shape(plan.get(key)) != np.shape(expected[key]) or not np.all(np.isfinite(plan[key])):
            raise ValueError(f'Encoding coordinates/timing {key} must be finite and match the data matrix.')
        if not np.allclose(plan[key], expected[key], rtol=0, atol=1e-10):
            raise ValueError(f'Stored {key} does not match the explicit sequence trajectory/sample times.')
    for key, val in expected['metadata'].items():
        actual = plan['metadata'].get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            if not isinstance(actual, (int, float)) or not math.isclose(actual, val, rel_tol=1e-10, abs_tol=1e-8):
                raise ValueError(f'Mapping metadata {key} does not match the programmed sequence.')
        elif actual != val:
            raise ValueError(f'Mapping metadata {key} does not match the programmed sequence.')
    for actual, target in zip(plan['sequences'], expected['sequences']):
        if fpga_mri.normalize_sequence(actual) != target:
            raise ValueError('Stored sections do not match the declared explicit acquisition plan.')
    if plan.get('scan_schedule') != expected['scan_schedule']:
        raise ValueError('PE/echo scan schedule does not match the declared acquisition mode.')
    return p


def reconstruct_b0(kspace, plan, *, allow_diagnostics=False):
    """Recover complex echoes using actual encoding, then principal phase difference.

    No ground truth is accepted by this API. No automatic unwrapping is performed:
    absolute offsets differing by 1 / delta_TE are indistinguishable here.
    """
    p = validate_mapping_plan(plan)
    data = np.asarray(kspace)
    if data.shape != (2, p['matrix_y'], p['matrix_x']) or not np.iscomplexobj(data) or not np.all(np.isfinite(data)):
        raise ValueError('Expected finite complex k-space with shape (2, matrix_y, matrix_x).')
    x, y = _coordinates(plan)
    if (np.shape(plan['kx_per_mm']) != (len(x),) or np.shape(plan['ky_per_mm']) != (len(y),)
            or not np.all(np.isfinite(plan['kx_per_mm'])) or not np.all(np.isfinite(plan['ky_per_mm']))):
        raise ValueError('Encoding coordinates must be finite and match the complex data matrix.')
    ex = np.exp(-2j * np.pi * np.outer(plan['kx_per_mm'], x))
    ey = np.exp(-2j * np.pi * np.outer(plan['ky_per_mm'], y))
    condition = max(np.linalg.cond(ex), np.linalg.cond(ey))
    if not np.isfinite(condition) or condition > 100:
        raise ValueError('Quantized spatial encoding is ill-conditioned; revise FOV/PE duration/calibration.')
    images = np.array([np.linalg.solve(ex, np.linalg.solve(ey, echo).T).T * len(x) * len(y) for echo in data])
    magnitudes = np.abs(images)
    peaks = magnitudes.max(axis=(1, 2))
    if np.any(peaks <= np.finfo(float).eps):
        raise ValueError('No usable signal in one or both echoes.')
    # For quadrature noise of SD sigma, a complex nearest-neighbor difference
    # has Rayleigh median 2*sqrt(log(2))*sigma. Smooth signal variation biases
    # this estimate upward, conservatively excluding unreliable phase. It uses
    # neither simulator noise parameters nor a ground-truth support mask.
    noise_sigma = np.array([
        np.median(np.r_[np.abs(np.diff(im, axis=0)).ravel(), np.abs(np.diff(im, axis=1)).ravel()]) / (2 * np.sqrt(np.log(2)))
        for im in images])
    noise_sigma = np.maximum(noise_sigma, peaks * np.finfo(float).eps * 10)
    limits = np.maximum(p['mask_fraction'] * peaks, p['min_snr'] * noise_sigma)
    mask = np.all(magnitudes >= limits[:, None, None], axis=0)
    if np.count_nonzero(mask) < 6:
        if not allow_diagnostics:
            raise ValueError('Too few reliable pixels: both echoes need sufficient signal-to-noise for a B0 map and spatial fit.')
        return dict(plan=plan, kspace=data, images=images, field_hz=np.full(mask.shape, np.nan),
            magnitude=np.sqrt(magnitudes[0]*magnitudes[1]), mask=mask, x_mm=x, y_mm=y,
            metrics=dict(valid_pixels=int(mask.sum()), valid_map=False, quality_status='failed_signal',
                         noise_sigma_echo1=float(noise_sigma[0]), noise_sigma_echo2=float(noise_sigma[1])),
            annotations=[plan['metadata']['scope'], 'DIAGNOSTIC ONLY: too few pixels pass dual-echo signal/noise criteria. No quantitative B0/shim fit is available.',
             'Severe intravoxel dephasing and readout distortion are retained in this signal model; changing delta TE does not restore lost spatial encoding.',
             'Sample timing is programmed, not measured; actual receiver latency and inter-scan phase coherence require calibration.'])
    phase = np.angle(images[1] * np.conj(images[0]))
    dt = plan['metadata']['delta_te_ms'] * .001
    field = np.where(mask, phase / (2 * np.pi * dt), np.nan)
    xx, yy = np.meshgrid(x, y)
    design = np.column_stack([np.ones(mask.sum()), xx[mask], yy[mask]])
    weights = np.sqrt(np.minimum(magnitudes[0], magnitudes[1])[mask])
    coeff, _, rank, _ = np.linalg.lstsq(design * weights[:, None], field[mask] * weights, rcond=None)
    if rank < 3:
        raise ValueError('Signal mask does not span both spatial axes.')
    residual = field[mask] - design @ coeff
    metrics = dict(valid_pixels=int(mask.sum()), mean_hz=float(np.mean(field[mask])),
                   std_hz=float(np.std(field[mask])), peak_to_peak_hz=float(np.ptp(field[mask])),
                   plane_offset_hz=float(coeff[0]), slope_x_hz_per_mm=float(coeff[1]),
                   slope_y_hz_per_mm=float(coeff[2]), residual_std_hz=float(np.std(residual)),
                   encoding_condition=float(condition), near_wrap_fraction=float(np.mean(np.abs(phase[mask]) > .9 * np.pi)))
    metrics['noise_sigma_echo1'], metrics['noise_sigma_echo2'] = map(float, noise_sigma)
    limited = plan['metadata']['geometry_precondition_limited']
    metrics['valid_map'] = not limited
    metrics['quality_status'] = 'geometry_limited' if limited else 'signal_valid_geometry_unverified' 
    annotations = [
        plan['metadata']['scope'],
        f'Phase difference uses programmed TE spacing {dt * 1000:.5g} ms; unaliased principal interval ±{1/(2*dt):.3g} Hz.',
        'Sample times use dwell-interval centers; actual receiver first-sample latency must be calibrated before hardware interpretation.',
        f'Both echoes pass magnitude and SNR ≥ {p["min_snr"]:g} gates. Noise uses robust complex-image differences; sharp phase structure can conservatively reduce the mask.',
        'No absolute phase unwrapping: fields outside that interval can alias even without a visible discontinuity.',
        f'ROI: {metrics["valid_pixels"]} pixels; B0 SD {metrics["std_hz"]:.3g} Hz; peak-to-peak {metrics["peak_to_peak_hz"]:.3g} Hz.',
        f'Plane slope X/Y = {coeff[1]:.3g}/{coeff[2]:.3g} Hz/mm; residual SD {metrics["residual_std_hz"]:.3g} Hz.',
        'Slopes describe the measured field, not shim DAC corrections; a measured shim response matrix is required.',
        'Same-polarity readouts share encoding. Off-resonance during readout can still distort the projected map.',
    ]
    if plan['params']['acquisition_mode'] == 'paired_gre':
        annotations.append(f'Paired independent excitations require phase coherence and field stability: a 1 degree inter-scan phase error biases this map by {1/(360*dt):.3g} Hz.')
    if limited:
        annotations = [note for note in annotations if not note.startswith(('ROI:', 'Plane slope'))]
        annotations.insert(0, f'DIAGNOSTIC ONLY: prior field RMS implies {plan["metadata"]["expected_rms_displacement_mm"]:.3g} mm readout displacement for a {p["tube_diameter_mm"]:g} mm tube. Apparent map is not a quantitative shim target.')
    return dict(plan=plan, kspace=data, images=images, field_hz=field,
                magnitude=np.sqrt(magnitudes[0] * magnitudes[1]), mask=mask,
                x_mm=x, y_mm=y, metrics=metrics, annotations=annotations)


def _check_cancel(cancel):
    if cancel is not None and (cancel.is_set() if hasattr(cancel, 'is_set') else cancel()):
        raise MappingCancelled('B0 mapping cancelled; local simulation only.')


def _shape_block(xs, ys, p):
    """Evaluate only a bounded spatial tile, with broadcasting coordinates."""
    xx, yy = xs[None, :], ys[:, None]
    radius = p['tube_diameter_mm'] / 2
    support = xx**2 + yy**2 <= radius**2
    base = p['demo_gx_hz_per_mm']*xx + p['demo_gy_hz_per_mm']*yy + p['demo_curvature_hz_per_mm2']*(xx**2+yy**2)
    if p['demo_mixed_rms_ppm'] > 0:
        base += .18*np.sin(np.pi*xx/radius)*np.cos(.7*np.pi*yy/radius) + .12*np.cos(2*np.pi*xx/radius) + .16*xx*yy/radius**2
    return base, support


def _merge_moments(count, mean, m2, values):
    """Stable streaming variance, retaining float64 precision under cancellation."""
    n = values.size
    if not n:
        return count, mean, m2
    block_mean = float(np.mean(values))
    centered = values - block_mean
    block_m2 = float(np.dot(centered, centered))
    delta = block_mean - mean
    total = count + n
    return total, mean + delta*n/total, m2 + block_m2 + delta*delta*count*n/total


def _simulate_mapping(params=None, progress=None, cancel=None, *, integration_factor=None):
    """Memory-bounded integration of every requested float64/complex128 spin."""
    _check_cancel(cancel)
    p = validate_params(params)
    sf, nxs, nys, block_rows = _integration_shape(p, integration_factor)
    estimate = estimate_peak_bytes(p, integration_factor)
    from .runtime_resources import ensure_memory_budget
    ensure_memory_budget(estimate, label='B0 subvoxel simulation')
    plan = build_mapping_plan(p)
    x, y = _coordinates(plan)
    dx, dy = plan['metadata']['fov_x_mm']/len(x), p['fov_y_mm']/len(y)
    xs = (x[:,None] + ((np.arange(sf)+.5)/sf-.5)[None,:]*dx).ravel()
    ys = (y[:,None] + ((np.arange(sf)+.5)/sf-.5)[None,:]*dy).ravel()
    blocks = [(start, min(nys,start+block_rows)) for start in range(0,nys,block_rows)]
    shape_count, shape_mean, shape_m2 = 0, 0.0, 0.0
    # First pass normalizes the same complete tube population as the full-array
    # reference. This pass stores no full-size shape, support or truth array.
    for start, stop in blocks:
        _check_cancel(cancel)
        ensure_memory_budget(estimate, label='B0 field normalization')
        base, support = _shape_block(xs,ys[start:stop],p)
        shape_count, shape_mean, shape_m2 = _merge_moments(shape_count,shape_mean,shape_m2,base[support])
    del base, support
    if shape_count == 0:
        raise ValueError('Tube contains no integration samples; revise FOV/matrix.')
    scale = math.sqrt(max(0.0,shape_m2/shape_count))
    if p['demo_mixed_rms_ppm'] > 0 and scale <= 1e-14:
        raise ValueError('Mixed-field spatial shape has zero variance.')
    multiplier = p['demo_mixed_rms_ppm']*p['rf_tx_mhz']/scale if p['demo_mixed_rms_ppm']>0 else 1.0
    shape_center = shape_mean if p['demo_mixed_rms_ppm']>0 else 0.0
    offset = p['demo_offset_hz']+(p['rf_tx_mhz']-p['rf_rx_mhz'])*1e6
    partial = np.empty((2,len(x),nys),complex)
    counts = np.zeros((len(y),len(x)),dtype=np.int64)
    sums = np.zeros_like(counts,dtype=float)
    truth_count, truth_mean, truth_m2 = 0, 0.0, 0.0
    fold_count = frequency_alias_count = phase_alias_count = 0
    max_gx = max_gy = 0.0
    read_g = plan['metadata']['readout_gradient_hz_per_mm']
    # Second pass integrates every block. Halo rows reproduce np.gradient of
    # the global field exactly, including the first/last one-sided differences.
    for block_index,(start,stop) in enumerate(blocks):
        _check_cancel(cancel)
        # Conservative re-admission protects against other processes consuming
        # RAM mid-run; the fixed estimate still includes allocator margin.
        ensure_memory_budget(estimate, label='B0 signal integration')
        halo_start, halo_stop = max(0,start-1),min(nys,stop+1)
        base_halo, support_halo = _shape_block(xs,ys[halo_start:halo_stop],p)
        truth_halo = (base_halo-shape_center)*multiplier+offset
        del base_halo
        select = slice(start-halo_start,stop-halo_start)
        truth_block = truth_halo[select]
        support = support_halo[select]
        gy_halo,gx_halo = np.gradient(truth_halo,dy/sf,dx/sf)
        gx,gy = gx_halo[select],gy_halo[select]
        values = truth_block[support]
        truth_count,truth_mean,truth_m2 = _merge_moments(truth_count,truth_mean,truth_m2,values)
        if values.size:
            max_gx=max(max_gx,float(np.max(np.abs(gx[support]))))
            max_gy=max(max_gy,float(np.max(np.abs(gy[support]))))
            fold_count += int(np.count_nonzero((1-gx[support]/read_g)<=0))
            phase_alias_count += int(np.count_nonzero(np.abs(values)>=plan['metadata']['unambiguous_hz']))
            frequency_alias_count += int(np.count_nonzero(np.abs(truth_block-read_g*xs[None,:])[support]>=plan['metadata']['adc_nyquist_hz']))
        rows=np.arange(start,stop)//sf
        np.add.at(counts,rows,support.reshape(stop-start,len(x),sf).sum(axis=2))
        np.add.at(sums,rows,(truth_block*support).reshape(stop-start,len(x),sf).sum(axis=2))
        del gx_halo,gy_halo,gx,gy,values
        rho = support.astype(float)*np.exp(1j*(.3+.01*xs[None,:]-.005*ys[start:stop,None]))
        for echo in range(2):
            for sample,(kx,t) in enumerate(zip(plan['kx_per_mm'],plan['sample_times_s'][echo])):
                _check_cancel(cancel)
                wave=np.exp(2j*np.pi*(truth_block*t-kx*xs[None,:])-t/(p['demo_t2star_ms']*.001))
                wave *= rho
                partial[echo,sample,start:stop]=np.sum(wave,axis=1)
        del wave,rho,truth_halo,truth_block,support_halo,support
    data=np.empty((2,len(y),len(x)),complex)
    rng=np.random.default_rng(p['seed'])
    for echo in range(2):
        for line,ky in enumerate(plan['ky_per_mm']):
            _check_cancel(cancel)
            data[echo,line]=partial[echo]@np.exp(-2j*np.pi*ky*ys)/(nxs*nys)
            data[echo,line]+=p['demo_noise']*(rng.standard_normal(len(x))+1j*rng.standard_normal(len(x)))
            if progress:
                progress(dict(stage='Subvoxel complex k-space integration',step=echo*len(y)+line+1,total=2*len(y),echo=echo+1,pe_line=line))
    del partial
    _check_cancel(cancel)
    result=reconstruct_b0(data,plan,allow_diagnostics=True)
    truth=np.divide(sums,counts,out=np.full(counts.shape,np.nan),where=counts>0)
    object_mask=counts>sf*sf*.2
    valid=object_mask & result['mask'] & np.isfinite(result['field_hz'])
    result['truth_hz'],result['truth_mask'],result['object_mask']=truth,valid,object_mask
    truth_rms=math.sqrt(max(0.0,truth_m2/truth_count))
    max_t=float(plan['sample_times_s'].max())
    max_phase_step=2*np.pi*max((max_t*max_gx+max(abs(plan['kx_per_mm'])))*dx/sf,
                             (max_t*max_gy+max(abs(plan['ky_per_mm'])))*dy/sf)
    metrics=result['metrics']
    metrics.update(demo_truth_rms_hz=truth_rms,demo_truth_rms_ppm=truth_rms/p['rf_tx_mhz'],
        demo_fold_fraction=fold_count/truth_count,demo_max_abs_slope_over_read_gradient=max_gx/read_g,
        demo_max_isochromat_phase_step_rad=max_phase_step,demo_subvoxel_factor=sf,
        demo_quadrature_convergence='not_certified',demo_rms_displacement_mm=truth_rms/read_g,
        demo_signal_mask_tube_fraction=float(np.sum(object_mask & result['mask'])/max(1,np.sum(object_mask))),
        demo_aliased_truth_fraction=phase_alias_count/truth_count,
        demo_receiver_frequency_alias_fraction=frequency_alias_count/truth_count,
        simulation_estimated_peak_bytes=estimate,simulation_block_rows=block_rows,
        simulation_max_block_cells=min(nys,block_rows+2)*nxs,
        simulation_isochromats=nxs*nys)

    if np.any(valid):
        metrics['demo_rmse_hz'] = float(np.sqrt(np.mean((result['field_hz'][valid]-truth[valid])**2)))
    if max_phase_step > np.pi:
        metrics['valid_map'] = False
        metrics['quality_status'] = 'numerical_resolution_limited'
        result['annotations'].append('Isochromat phase steps exceed pi; subvoxel integration is under-resolved. Increase subvoxel_factor before interpreting this simulation.')
    elif metrics['demo_fold_fraction']>0 or metrics['demo_rms_displacement_mm']>p['tube_diameter_mm']*.1:
        metrics['valid_map'] = False
        if metrics['quality_status']!='failed_signal': metrics['quality_status']='geometry_limited'
    result['annotations'].insert(0,'LOCAL PHYSICS DEMO — synthetic complex isochromat integration; no FPGA or shim writes.')
    result['annotations'].append(f'Tube {p["tube_diameter_mm"]:g} mm, field RMS {metrics["demo_truth_rms_ppm"]:.3g} ppm = {metrics["demo_truth_rms_hz"]:.3g} Hz at {p["rf_tx_mhz"]:g} MHz; XY gradient limit {p["xy_max_gradient_ut_per_mm"]:g} uT/mm. Z limit is twice XY, unused.')
    result['annotations'].append(f'Simulator geometric diagnostics: RMS displacement {metrics["demo_rms_displacement_mm"]:.3g} mm; folded area {metrics["demo_fold_fraction"]:.1%}; frequencies outside ADC Nyquist {metrics["demo_receiver_frequency_alias_fraction"]:.1%}. These truth diagnostics are not used to reconstruct the map.')
    result['annotations'].append(f'The macroscopic {p["demo_mixed_rms_ppm"]:g} ppm RMS mixed field is explicitly integrated. Intrinsic local transverse decay is a separate parameter; no extra T2* decay is derived from global RMS.')
    result['annotations'].append(f'Subvoxel quadrature uses {sf} x {sf} isochromats per voxel, with conservative neighbor-phase bound {max_phase_step:.3g} rad. Being below pi is not a convergence proof; cancellation-sensitive residual signals require a separate resolution comparison.')
    result['annotations'].append('Model assumes instantaneous effective RF at pulse midpoint, identical initial transverse magnetization per scan, no eddy currents or receiver nonidealities, and no field variation along Z. Finite-pulse excitation and T1 saturation are not simulated.')
    result['annotations'].append('Receiver-frequency alias diagnostics use ideal complex point samples. The actual analog/digital antialias filter response and receive bandwidth are not modeled and may cause additional signal loss.')
    if not metrics['valid_map']:
        result['annotations'].append('This scenario is diagnostic, not a quantitative B0/shim correction measurement. A large delta-TE phase range does not repair readout folding or signal loss.')
    return result


def simulate_mapping(params=None, progress=None, cancel=None):
    return _simulate_mapping(params, progress, cancel)


def subvoxel_convergence(params=None, factors=(16, 32, 64, 128)):
    """Independent-resolution comparison; never reports residual signal as converged automatically."""
    p = validate_params(params)
    p['demo_noise'] = 0.0
    factors = tuple(factors)
    for factor in factors:
        _integration_shape(p, factor)
    rows, previous = [], None
    for factor in factors:
        result = _simulate_mapping(p, integration_factor=factor)
        data = result['kspace']
        row = dict(subvoxel_factor=int(factor), kspace_norm=float(np.linalg.norm(data)),
                   relative_change_from_previous=None if previous is None else float(np.linalg.norm(data-previous)/max(np.linalg.norm(data),1e-30)),
                   max_neighbor_phase_bound_rad=result['metrics']['demo_max_isochromat_phase_step_rad'])
        rows.append(row); previous=data
    return dict(noise_disabled=True, converged=False, note='Resolution comparison only; no quantitative map accuracy certified.', rows=rows)


def export_mapping_plan(plan, directory):
    """Export reviewable JSON sequences plus actual encoding/timing metadata."""
    validate_mapping_plan(plan)
    folder = Path(directory)
    mode = plan['params']['acquisition_mode']
    targets = [folder / f'B0_{mode}_Scan_{index:03d}.json' for index in range(len(plan['sequences']))]
    targets.append(folder / 'mapping_manifest.json')
    if any(path.exists() for path in targets):
        raise FileExistsError('B0 export already exists; choose a new directory to preserve previous sequences.')
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for index, seq in enumerate(plan['sequences']):
        path = folder / f'B0_{mode}_Scan_{index:03d}.json'
        with path.open('x', encoding='utf-8') as stream:
            stream.write(json.dumps(seq, indent=2) + '\n')
        paths.append(str(path))
    manifest = dict(params=deepcopy(plan['params']), metadata=deepcopy(plan['metadata']),
                    kx_per_mm=plan['kx_per_mm'].tolist(), ky_per_mm=plan['ky_per_mm'].tolist(),
                    sample_times_s=plan['sample_times_s'].tolist(), sequence_files=[Path(p).name for p in paths],
                    scan_schedule=deepcopy(plan['scan_schedule']),
                    receiver_contract='Complex baseband data required. Sample times assume dwell-interval centers. Calibrate actual first-sample latency, receiver phase/sign and gradients; no automatic ADC0/ADC1 to I/Q assumption.')
    with (folder / 'mapping_manifest.json').open('x', encoding='utf-8') as stream:
        stream.write(json.dumps(manifest, indent=2) + '\n')
    return paths
