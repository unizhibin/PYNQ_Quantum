"""Per-file physical execution and conservative complete-map assembly."""
from copy import deepcopy
from pathlib import Path
import sys
import threading

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src_v3_9 import b0_mapping as mapping
from src_v3_9 import b0_scan as scans


@pytest.fixture
def case():
    p = dict(mapping.DEFAULT_PARAMS, subvoxel_factor=2, demo_noise=0,
             demo_mixed_rms_ppm=0, demo_offset_hz=30,
             demo_gx_hz_per_mm=0, demo_gy_hz_per_mm=0,
             demo_curvature_hz_per_mm2=0)
    return p, mapping.build_mapping_plan(p)


def records_from(data, p, plan):
    records = []
    for seq, schedule in zip(plan['sequences'], plan['scan_schedule']):
        pe, echo = schedule['pe_index'], schedule['echo_index']
        samples = data[:, pe] if echo is None else data[echo, pe][None, :]
        records.append(dict(sequence=deepcopy(seq), params=dict(p), samples=samples.copy(),
                            schedule=dict(schedule), data_source='simulation'))
    return records


def test_single_scan_matches_full_mapping_rows(case):
    p, plan = case
    full = mapping.simulate_mapping(p)
    for index in (0, 1, 14, 31):
        actual = scans.simulate_scan(plan['sequences'][index], p)
        pe, echo = plan['scan_schedule'][index]['pe_index'], plan['scan_schedule'][index]['echo_index']
        np.testing.assert_allclose(actual['samples'][0], full['kspace'][echo, pe], rtol=2e-13, atol=1e-15)
        assert actual['data_source'] == 'simulation'
        assert actual['simulation_isochromats'] == 1024


def test_default_million_spin_scan_preserves_mixed_field_result():
    p = dict(mapping.DEFAULT_PARAMS, demo_noise=0)
    full = mapping.simulate_mapping(p)
    index = 17
    actual = scans.simulate_scan(full['plan']['sequences'][index], p)
    np.testing.assert_allclose(actual['samples'][0], full['kspace'][1, 8], rtol=2e-12, atol=1e-15)
    assert actual['simulation_isochromats'] == 1048576
    assert actual['simulation_estimated_peak_bytes'] < 64*1024**2


def test_edited_delay_changes_signal_with_actual_te_not_nominal_plan(case):
    p, plan = case
    original = plan['sequences'][16]
    edited = deepcopy(original)
    edited['SectionConfig']['WaitTE1']['delay'] += 100
    baseline = scans.simulate_scan(original, p)
    actual = scans.simulate_scan(edited, p)
    dt = .0001
    np.testing.assert_allclose(actual['trajectory']['sample_times_s'], baseline['trajectory']['sample_times_s']+dt, atol=1e-14)
    factor = np.exp(2j*np.pi*p['demo_offset_hz']*dt-dt/(p['demo_t2star_ms']*.001))
    np.testing.assert_allclose(actual['samples'], baseline['samples']*factor, rtol=1e-12, atol=1e-15)


def test_actual_xy_readout_gradient_uses_direct_spin_integral(case):
    p, plan = case
    p = dict(p, subvoxel_factor=1)
    edited = deepcopy(plan['sequences'][16])
    for name in ('Readout1Setup', 'Echo1'):
        edited['SectionConfig'][name]['x_gradient'] -= 30
        edited['SectionConfig'][name]['y_gradient'] += 5
    actual = scans.simulate_scan(edited, p)
    x, y = mapping._coordinates(plan)
    xx, yy = np.meshgrid(x, y)
    support = xx**2+yy**2 <= (p['tube_diameter_mm']/2)**2
    rho = support*np.exp(1j*(.3+.01*xx-.005*yy))
    expected = []
    for k, t in zip(actual['trajectory']['k_per_mm'][0], actual['trajectory']['sample_times_s'][0]):
        wave = rho*np.exp(2j*np.pi*(p['demo_offset_hz']*t-k[0]*xx-k[1]*yy)-t/(p['demo_t2star_ms']*.001))
        expected.append(wave.mean())
    np.testing.assert_allclose(actual['samples'][0], expected, rtol=1e-12, atol=1e-15)


def test_tr_edit_preserves_signal_and_rf_duration_edit_uses_midpoint(case):
    p, plan = case
    seq = deepcopy(plan['sequences'][16])
    original = scans.simulate_scan(seq, p)
    seq['SectionConfig']['TRRecovery']['delay'] += 500
    changed = scans.simulate_scan(seq, p)
    np.testing.assert_array_equal(changed['samples'], original['samples'])
    assert changed['trajectory']['duration_s'] == pytest.approx(original['trajectory']['duration_s']+.0005)
    seq['SectionConfig']['Excitation']['delay'] += 20
    longer_rf = scans.simulate_scan(seq, p)
    np.testing.assert_allclose(longer_rf['trajectory']['sample_times_s'], original['trajectory']['sample_times_s']+.00001, atol=1e-14)


def test_dual_echo_single_file_supported(case):
    p, _ = case
    p.update(acquisition_mode='dual_gre', te2_ms=4)
    plan = mapping.build_mapping_plan(p)
    full = mapping.simulate_mapping(p)
    actual = scans.simulate_scan(plan['sequences'][8], p)
    np.testing.assert_allclose(actual['samples'], full['kspace'][:, 8], rtol=1e-12, atol=1e-15)
    assembled = scans.assemble_scan_map(records_from(full['kspace'], p, plan), p)
    np.testing.assert_array_equal(assembled['images'], full['images'])


@pytest.mark.parametrize('change,message', [
    (lambda s: s['Excitation'].update(z_gradient=2049), 'RF under'),
    (lambda s: s['PhaseEncode'].update(z_gradient=2049), 'Z encoding'),
    (lambda s: s['WaitTE1'].update(section_type=0), 'one RF'),
    (lambda s: s['Echo1'].update(delay=1088), 'exactly'),
    (lambda s: s['Echo1'].update(phase_ch1=20), 'DDS phases'),
    (lambda s: s['WaitTE1'].update(phase_ch1=20), 'DDS phases'),
    (lambda s: s['Echo1'].update(mux=0), 'mux routing'),
    (lambda s: s['Excitation'].update(frequency_ch0=11), 'frequencies'),
    (lambda s: s['WaitTE1'].update(rstn=0), 'DDS reset'),
    (lambda s: s['WaitTE1'].update(trigger_mode=1), 'External-trigger'),
])
def test_unsupported_sequence_contract_is_explicit(case, change, message):
    p, plan = case
    sequence = deepcopy(plan['sequences'][0])
    change(sequence['SectionConfig'])
    with pytest.raises(ValueError, match=message):
        scans.simulate_scan(sequence, p)


def test_noise_reproducible_and_independent_quadrature(case):
    p, plan = case
    p['demo_noise'] = .001
    first = scans.simulate_scan(plan['sequences'][0], p)['samples']
    second = scans.simulate_scan(plan['sequences'][0], p)['samples']
    np.testing.assert_array_equal(first, second)
    p['seed'] += 1
    assert not np.array_equal(first, scans.simulate_scan(plan['sequences'][0], p)['samples'])


def test_cancellation_and_memory_refusal_precede_phantom_allocation(case, monkeypatch):
    p, plan = case
    stop = threading.Event()
    stop.set()
    with pytest.raises(mapping.MappingCancelled):
        scans.simulate_scan(plan['sequences'][0], p, cancel=stop)
    def refused(*_, **__):
        raise MemoryError('RAM refused')
    monkeypatch.setattr(scans, 'ensure_memory_budget', refused)
    monkeypatch.setattr(scans, '_object_grid', lambda _: pytest.fail('allocated phantom before budget'))
    with pytest.raises(MemoryError, match='RAM refused'):
        scans.simulate_scan(plan['sequences'][0], p)


def test_progress_can_cancel_during_normalization(case):
    p, plan = case
    stop = threading.Event()
    with pytest.raises(mapping.MappingCancelled):
        scans.simulate_scan(plan['sequences'][0], p, cancel=stop, progress=lambda _: stop.set())


def test_assembly_reorders_complete_records_and_keeps_edited_provenance(case):
    p, plan = case
    full = mapping.simulate_mapping(p)
    records = records_from(full['kspace'], p, plan)
    records[3]['sequence']['SectionConfig']['TRRecovery']['delay'] += 500
    actual = scans.assemble_scan_map(records[::-1], p)
    np.testing.assert_array_equal(actual['images'], full['images'])
    assert actual['acquired_sequences'][3]['SectionConfig']['TRRecovery']['delay'] != plan['sequences'][3]['SectionConfig']['TRRecovery']['delay']
    assert actual['data_source'] == 'simulation'


@pytest.mark.parametrize('defect,message', [
    ('missing', 'incomplete'), ('duplicate', 'Duplicate'), ('te', 'sample_times_s'),
    ('gradient', 'k_per_mm'), ('params', 'parameters differ'), ('real', 'finite complex'),
    ('nan', 'finite complex'), ('index', 'integers'), ('source', 'mixed data sources')])
def test_assembly_never_disguises_incompatible_records(case, defect, message):
    p, plan = case
    records = records_from(np.ones((2, 16, 16), complex), p, plan)
    if defect == 'missing': records.pop()
    if defect == 'duplicate': records[-1] = deepcopy(records[0])
    if defect == 'te': records[0]['sequence']['SectionConfig']['WaitTE1']['delay'] += 20
    if defect == 'gradient': records[0]['sequence']['SectionConfig']['PhaseEncode']['y_gradient'] += 1
    if defect == 'params': records[0]['params']['demo_offset_hz'] += 1
    if defect == 'real': records[0]['samples'] = records[0]['samples'].real
    if defect == 'nan': records[0]['samples'][0, 0] = np.nan
    if defect == 'index': records[0]['schedule']['pe_index'] = 0.0
    if defect == 'source': records[0]['data_source'] = 'measured'
    with pytest.raises(ValueError, match=message):
        scans.assemble_scan_map(records, p)


def test_regenerated_frequency_and_params_supported(case):
    p, _ = case
    p.update(rf_tx_mhz=12, rf_rx_mhz=12)
    plan = mapping.build_mapping_plan(p)
    actual = scans.simulate_scan(plan['sequences'][0], p)
    assert np.isfinite(actual['samples']).all()


def test_measured_shim_state_change_after_zero_is_not_merged(case):
    p, plan = case
    records = records_from(np.ones((2, 16, 16), complex), p, plan)
    for record in records:
        record['data_source'] = 'measured'
        record['acquisition_state'] = {'shim_dacs': [100]*8}
    records[-1]['acquisition_state'] = {'shim_dacs': [0]*8}
    with pytest.raises(ValueError, match='Shim DAC state changed'):
        scans.assemble_scan_map(records, p)
    records[-1]['acquisition_state'] = None
    with pytest.raises(ValueError, match='eight commanded shim'):
        scans.assemble_scan_map(records, p)
