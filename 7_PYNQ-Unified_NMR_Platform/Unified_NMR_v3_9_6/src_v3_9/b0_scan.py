"""One-file B0 signal simulation and checked assembly of completed scans.

The simulated object stays in a fixed physical coordinate system. Editing a
sequence changes the integrated encoding/timing, never the object or its field.
No acquisition, filesystem writes, or shim changes occur in this module.
"""
from copy import deepcopy
import hashlib
import json
import math

import numpy as np

from . import b0_mapping as mapping
from . import fpga_mri
from .runtime_resources import ensure_memory_budget


def _checked_trajectory(sequence, params):
    p = mapping.validate_params(params)
    seq = fpga_mri.normalize_sequence(deepcopy(sequence))
    sections = sorted(seq['SectionConfig'].values(), key=lambda s: s['section_id'])
    rf = [s for s in sections if s['section_type'] == 0]
    rx = [s for s in sections if s['section_type'] == 1]
    if len(rf) != 1 or len(rx) not in (1, 2):
        raise ValueError('Single-file simulation supports one RF excitation and one or two RX windows.')
    excitation = rf[0]
    if any(excitation[f'{a}_gradient'] != excitation[f'{a}_ref'] for a in 'xyz'):
        raise ValueError('RF under a gradient requires a finite-pulse excitation model; not supported.')
    if any(s['section_id'] < excitation['section_id'] for s in rx):
        raise ValueError('Every RX window must follow the RF excitation.')
    for s in sections:
        if s['trigger_mode'] != 0:
            raise ValueError('External-trigger timing is not defined by this local simulation.')
        if any(abs(s[f'{a}_gradient'] - s[f'{a}_ref']) > p['full_scale_delta_dac'] for a in 'xy'):
            raise ValueError('Section gradient exceeds the calibrated XY full-scale limit.')
        if excitation['section_id'] <= s['section_id'] <= rx[-1]['section_id'] and not s['rstn']:
            raise ValueError('DDS reset between excitation and readout is outside the coherent receiver model.')
    # DDS values are programmed in every section, including intervening delays.
    # A phase/frequency edit there must not silently bypass receiver-model checks.
    for s in sections:
        if not excitation['section_id'] <= s['section_id'] <= rx[-1]['section_id']:
            continue
        if (s['phase_ch0'] != 0 or s['phase_ch1'] != 0 or
                not math.isclose(s['frequency_ch0'], p['rf_tx_mhz'], abs_tol=1e-12, rel_tol=0) or
                not math.isclose(s['frequency_ch1'], p['rf_rx_mhz'], abs_tol=1e-12, rel_tol=0)):
            raise ValueError('RF/RX DDS phases must be zero and frequencies must match params; modified receiver phase/frequency needs a calibrated model.')
    if any(s['mux'] != int(s['section_type'] == 1) for s in [excitation, *rx]):
        raise ValueError('RF/RX mux routing differs from the supported transmit/receive model.')
    expected_ticks = p['matrix_x'] * int(round(p['dwell_us'] * 100))
    if any(int(s['delay'] * 100) != expected_ticks for s in rx):
        raise ValueError('Each RX duration must encode exactly matrix_x samples at dwell_us.')
    trajectory_params = dict(p, acquisition_mode='paired_gre' if len(rx) == 1 else 'dual_gre')
    trajectory = mapping.sequence_trajectory(seq, trajectory_params)
    if not np.all(np.isfinite(trajectory['k_per_mm'])) or np.any(trajectory['sample_times_s'] <= 0):
        raise ValueError('Actual sample trajectory/timing must be finite and after excitation.')
    return seq, p, trajectory


def _object_grid(p):
    """Reproduce the existing phantom grid without substituting a scan plan."""
    sf, nxs, nys, rows = mapping._integration_shape(p)
    nominal_read_dac = int(round(1 / (p['fov_x_mm'] * p['dwell_us'] * 1e-6 * mapping.gradient_calibration(p))))
    if nominal_read_dac <= 0:
        raise ValueError('Phantom reference FOV quantizes to a zero gradient.')
    fov_x = 1 / (nominal_read_dac * mapping.gradient_calibration(p) * p['dwell_us'] * 1e-6)
    dx, dy = fov_x / p['matrix_x'], p['fov_y_mm'] / p['matrix_y']
    x = (np.arange(p['matrix_x']) - p['matrix_x']//2) * dx
    y = (np.arange(p['matrix_y']) - p['matrix_y']//2) * dy
    offsets = (np.arange(sf)+.5)/sf-.5
    return ((x[:, None]+offsets[None, :]*dx).ravel(),
            (y[:, None]+offsets[None, :]*dy).ravel(), rows)


def simulate_scan(sequence, params, *, cancel=None, progress=None):
    """Integrate the supplied sections into complex (RX windows, nx) samples.

    All configured subvoxel spins and float64/complex128 precision are retained.
    Noise has the same independent quadrature SD as simulate_mapping, but uses
    a sequence-content keyed seed so resumed file execution is reproducible.
    Its random draws are intentionally not the monolithic full-map draw order.
    """
    mapping._check_cancel(cancel)
    seq, p, trajectory = _checked_trajectory(sequence, params)
    estimate = mapping.estimate_peak_bytes(p)
    ensure_memory_budget(estimate, label='B0 single-file simulation')
    xs, ys, rows = _object_grid(p)
    blocks = [(start, min(len(ys), start+rows)) for start in range(0, len(ys), rows)]
    count, mean, m2 = 0, 0.0, 0.0
    for index, (start, stop) in enumerate(blocks):
        mapping._check_cancel(cancel)
        ensure_memory_budget(estimate, label='B0 single-file normalization')
        base, support = mapping._shape_block(xs, ys[start:stop], p)
        count, mean, m2 = mapping._merge_moments(count, mean, m2, base[support])
        if progress:
            progress(dict(stage='Field normalization', step=index+1, total=2*len(blocks)))
    del base, support
    if count == 0:
        raise ValueError('Tube contains no integration samples.')
    scale = math.sqrt(max(0.0, m2/count))
    mixed = p['demo_mixed_rms_ppm'] > 0
    if mixed and scale <= 1e-14:
        raise ValueError('Mixed-field spatial shape has zero variance.')
    multiplier = p['demo_mixed_rms_ppm']*p['rf_tx_mhz']/scale if mixed else 1.0
    center = mean if mixed else 0.0
    offset = p['demo_offset_hz'] + (p['rf_tx_mhz']-p['rf_rx_mhz'])*1e6
    k, times = trajectory['k_per_mm'], trajectory['sample_times_s']
    partial = np.empty((*times.shape, len(ys)), dtype=np.complex128)
    for index, (start, stop) in enumerate(blocks):
        mapping._check_cancel(cancel)
        ensure_memory_budget(estimate, label='B0 single-file signal integration')
        base, support = mapping._shape_block(xs, ys[start:stop], p)
        truth = (base-center)*multiplier+offset
        rho = support.astype(float)*np.exp(1j*(.3+.01*xs[None, :]-.005*ys[start:stop, None]))
        for echo in range(len(times)):
            for sample, t in enumerate(times[echo]):
                mapping._check_cancel(cancel)
                wave = np.exp(2j*np.pi*(truth*t-k[echo, sample, 0]*xs[None, :])-t/(p['demo_t2star_ms']*.001))
                wave *= rho
                partial[echo, sample, start:stop] = np.sum(wave, axis=1)
        if progress:
            progress(dict(stage='Actual section signal integration', step=len(blocks)+index+1, total=2*len(blocks)))
    samples = np.empty(times.shape, dtype=np.complex128)
    for echo in range(len(times)):
        for sample in range(times.shape[1]):
            mapping._check_cancel(cancel)
            samples[echo, sample] = partial[echo, sample] @ np.exp(-2j*np.pi*k[echo, sample, 1]*ys)/(len(xs)*len(ys))
    digest = hashlib.sha256(json.dumps(seq, sort_keys=True, separators=(',', ':')).encode()).digest()
    seed = np.random.SeedSequence([p['seed'], int.from_bytes(digest[:8], 'little')])
    rng = np.random.default_rng(seed)
    samples += p['demo_noise']*(rng.standard_normal(samples.shape)+1j*rng.standard_normal(samples.shape))
    mapping._check_cancel(cancel)
    return dict(samples=samples, trajectory=trajectory, data_source='simulation',
                sequence=seq, params=p, simulation_isochromats=len(xs)*len(ys),
                simulation_estimated_peak_bytes=estimate,
                annotations=[
                    'Local synthetic complex samples integrated from the actual supplied sections; no FPGA or shim writes.',
                    'Ideal instantaneous RF at midpoint, identical initial magnetization for each scan; TR saturation, finite-pulse excitation, eddy currents and receiver nonidealities are not modeled.',
                    'Fixed physical phantom grid; XY non-slice-selective Z projection. Subvoxel convergence is not certified.',
                    'Independent quadrature noise SD follows demo_noise; deterministic sequence-keyed draws differ from full-map RNG ordering.'])


def assemble_scan_map(records, params):
    """Reconstruct only complete, encoding-equivalent acquisitions.

    The canonical plan is solely a validated reconstruction contract. Each
    supplied acquisition's actual sampling trajectory must independently match
    that contract; edited source sections are retained as provenance. Changed
    trajectories or TE are never silently replaced by nominal coordinates.
    """
    p = mapping.validate_params(params)
    if not isinstance(records, (list, tuple)) or len(records) != p['matrix_y']*(2 if p['acquisition_mode']=='paired_gre' else 1):
        raise ValueError('B0 map requires every PE/echo scan exactly once; acquisition is incomplete.')
    sources = {r.get('data_source', 'unspecified') for r in records}
    if len(sources) > 1:
        raise ValueError('Cannot combine mixed data sources into one map.')
    if sources == {'measured'}:
        states = [record.get('acquisition_state') for record in records]
        if any(not isinstance(state, dict) or not isinstance(state.get('shim_dacs'), list)
               or len(state['shim_dacs']) != 8 or
               any(type(value) is not int or not 0 <= value <= 4095 for value in state['shim_dacs'])
               for state in states):
            raise ValueError('Measured scans require the eight commanded shim DAC values for each acquisition.')
        if any(state['shim_dacs'] != states[0]['shim_dacs'] for state in states[1:]):
            raise ValueError('Shim DAC state changed between scans (for example after Interrupt + zero). '
                             'Reacquire a consistent complete map; old and new shim states cannot be combined.')
    ensure_memory_budget(mapping.estimate_peak_bytes(p), label='Assemble B0 scan map')
    plan = mapping.build_mapping_plan(p)
    expected = {(s['pe_index'], s['echo_index']): i for i, s in enumerate(plan['scan_schedule'])}
    data = np.empty((2, p['matrix_y'], p['matrix_x']), dtype=np.complex128)
    actual_sequences, actual_trajectories = [None]*len(records), [None]*len(records)
    seen = set()
    # These fields only propose a nominal sequence; actual trajectories below
    # establish timing. All physical object/grid/receiver/calibration parameters
    # must match across records and reconstruction.
    timing_fields = {'tr_ms', 'te1_ms', 'te2_ms', 'rf_us', 'pe_us', 'gradient_guard_us'}
    for record in records:
        seq, rp, tr = _checked_trajectory(record['sequence'], record['params'])
        if any(rp[name] != p[name] for name in p.keys()-timing_fields):
            raise ValueError('Per-scan physical/receiver parameters differ from the map contract.')
        schedule = record['schedule']
        pe, echo = schedule['pe_index'], schedule['echo_index']
        if (isinstance(pe, bool) or not isinstance(pe, (int, np.integer)) or
                (echo is not None and (isinstance(echo, bool) or not isinstance(echo, (int, np.integer))))):
            raise ValueError('PE and echo indices must be integers (dual-GRE echo index is None).')
        key = (pe, echo)
        if key not in expected or key in seen:
            raise ValueError('Duplicate or invalid PE/echo scan schedule.')
        index = expected[key]
        target = plan['trajectories'][index]
        for field in ('k_per_mm', 'sample_times_s'):
            if np.shape(tr[field]) != np.shape(target[field]) or not np.allclose(tr[field], target[field], atol=1e-10, rtol=0):
                raise ValueError(f'Actual {field} differs from the common mapping contract. Modified TE/encoding cannot be assembled as a nominal B0 map; acquire a consistent complete map.')
        values = np.asarray(record['samples'])
        if values.shape != target['sample_times_s'].shape or not np.iscomplexobj(values) or not np.all(np.isfinite(values)):
            raise ValueError('Scan samples must be finite complex arrays with shape (RX windows, matrix_x).')
        if echo is None:
            data[:, pe, :] = values
        else:
            data[echo, pe, :] = values[0]
        actual_sequences[index], actual_trajectories[index] = seq, tr
        seen.add(key)
    result = mapping.reconstruct_b0(data, plan, allow_diagnostics=True)
    result['acquired_sequences'] = actual_sequences
    result['acquired_trajectories'] = actual_trajectories
    result['reconstruction_contract'] = 'independently verified sampling-equivalent canonical plan'
    result['data_source'] = next(iter(sources))
    result['annotations'].append('Every actual file trajectory and RF/receiver contract was checked against the reconstruction grid. Original edited sections and durations remain in acquired_sequences; the plan is the equivalent decoding contract.')
    if result['data_source'] == 'simulation':
        result['annotations'].append('Per-file local simulation: ideal RF, no T1 saturation or receiver nonidealities; subvoxel convergence is not certified. Signal-gate validity does not independently certify spatial accuracy.')
    return result
