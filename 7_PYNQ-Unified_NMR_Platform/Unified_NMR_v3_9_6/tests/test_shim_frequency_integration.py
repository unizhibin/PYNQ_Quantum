"""Auto-Shim IF feedback integration using simulated DDS/receiver signals."""
import copy
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src_v3_9.gui_shim_panel import ShimPanel
from src_v3_9.runtime_resources import close_widget_tree


def test_main_app_enables_frequency_calibration_but_local_demo_does_not():
    from src_v3_9 import app
    assert app._shim_panel.frequency_calibration.value is True
    assert app._shim_panel.pll_multi.value == 1.0
    panel = ShimPanel(lambda *args: None, lambda *args: None)
    try:
        assert not panel.frequency_calibration.value
        assert panel.frequency_calibration.disabled and panel.pll_multi.disabled
        assert 'unavailable' in panel.frequency_result.value
    finally:
        close_widget_tree(panel.widget)


@pytest.mark.parametrize('multiplier', [0, -1, float('nan'), float('inf')])
def test_invalid_multiplier_is_rejected_before_start(multiplier):
    panel = ShimPanel(Mock(), Mock(), frequency_supported=True)
    try:
        panel.pll_multi.value = multiplier
        panel._on_run_shim(None)
        assert panel._shim_thread is None and panel._active_params is None
        assert 'finite and positive' in panel.shim_status.value
    finally:
        close_widget_tree(panel.widget)


def test_run_snapshots_frequency_parameters_and_disables_controls():
    panel = ShimPanel(Mock(), Mock(), frequency_supported=True)
    entered, release = threading.Event(), threading.Event()
    def strategy(context, params):
        entered.set()
        assert release.wait(3)
        return 1.0
    panel._strategies = {'test': SimpleNamespace(parse_parameters=lambda text: {'tr_ms': 0, 'start_us': 275},
                                               metric_label='Score', selectable_metric=False,
                                               name='test', run=strategy)}
    panel.strategy_choice.unobserve(panel._on_strategy_selected, names='value')
    panel.strategy_choice.options = ['test']
    panel.pll_multi.value = 2.0
    try:
        panel._on_run_shim(None)
        worker = panel._shim_thread
        assert entered.wait(3)
        assert panel.pll_multi.disabled and panel.frequency_calibration.disabled
        assert panel._active_params['pll_multi'] == 2.0
        assert panel._active_params['start_us'] == 275
        assert panel._active_params['frequency_calibration'] is True
    finally:
        release.set()
        if panel._shim_thread is not None:
            panel._shim_thread.join(3)
        close_widget_tree(panel.widget)
    assert not worker.is_alive()
    assert panel._active_params is None


def test_real_helper_tracks_candidates_and_preserves_original_sequence(monkeypatch):
    from src_v3_9 import app
    from src_v3_9.gui_sequence_panel import build_fid_json
    original = build_fid_json(90, 100, 20000, 5.0, 4.95)
    # Frequency calibration requires a true, unencoded FID. The historical
    # bundled FID example has an X readout gradient and is intentionally rejected.
    for section in original['SectionConfig'].values():
        for axis in 'xyz':
            section[f'{axis}_gradient'] = section[f'{axis}_ref']
    unchanged = copy.deepcopy(original)
    panel = app._shim_panel
    monkeypatch.setattr(app._seq_panel, 'get_current_sequence', lambda: original)
    monkeypatch.setattr(panel, '_active_params', {'pll_multi': 2., 'frequency_calibration': True, 'start_us': 200.,
                                                'snr_threshold': 20., 'noise_range_hz': [200000., 300000.]})
    monkeypatch.setattr(panel, '_frequency_run_id', 9001)
    monkeypatch.setattr(panel, 'frequency_history', [])
    monkeypatch.setattr(panel, '_frequency_report', None)
    monkeypatch.setattr(app, '_shim_frequency_cache', {})
    carrier = [10_003_000.]
    scans = []
    fs = 1_000_000.
    t = np.arange(20_000) / fs
    def acquire(averages, stop_flag, sequence=None, *, fid_only=False, tr_ms=1000):
        assert averages == 2 and fid_only and tr_ms == 0
        tx = next(s['frequency_ch0'] for s in sequence['SectionConfig'].values() if s['section_type'] == 0)
        lo = next(s['frequency_ch1'] for s in sequence['SectionConfig'].values() if s['section_type'] == 1)
        scans.append((tx, lo))
        actual_lo = lo * panel._active_params['pll_multi'] * 1e6
        signal = np.exp(-t/.004) * np.cos(2*np.pi*(carrier[0] - actual_lo)*t + .3)
        signal[:150] += 1e5  # The run's start_us snapshot must exclude this.
        return signal, signal.copy(), fs
    monkeypatch.setattr(app, '_run_experiment_for_shim', acquire)
    event = threading.Event()
    data = app._run_fid_for_shim(2, event, tr_ms=0)
    first_final = scans[-1]
    assert abs(panel._frequency_report['measured_if_hz'] - 100000) <= 50
    assert panel._frequency_report['converged']
    assert abs(first_final[0]*2e6 - carrier[0]) < 50
    assert abs((first_final[0]-first_final[1])*2e6 - 100000) < 1e-5
    assert data[2] == fs
    before = len(scans)
    carrier[0] += 500
    app._run_fid_for_shim(2, event, tr_ms=0)
    assert scans[before] == first_final  # Reuse last calibrated sequence, not original TX.
    assert abs(panel._frequency_report['measured_if_hz'] - 100000) <= 50
    before = len(scans)
    panel._frequency_run_id += 1
    app._run_fid_for_shim(2, event, tr_ms=0)
    assert scans[before] == (5.0, 4.95)  # A new run starts from user settings.
    before = len(scans)
    panel._active_params['pll_multi'] = 4.0
    carrier[0] = 20_002_000.
    app._run_fid_for_shim(2, event, tr_ms=0)
    assert scans[before] == (5.0, 4.975)  # A changed multiplier also resets cached fields.
    assert abs(panel._frequency_report['actual_tx_hz'] - carrier[0]) <= 50
    assert original == unchanged
    assert 'Larmor' in panel.frequency_result.value
    assert 'Before (TX)' in panel.frequency_result.value
    assert '20.002000 MHz' in panel.frequency_result.value
    assert '<table>' not in panel.frequency_result.value
    assert panel._frequency_report['snr_threshold'] == 20
    assert 200000 <= panel._frequency_report['background_min_hz'] <= panel._frequency_report['background_max_hz'] <= 300000


def test_baseline_frequency_failure_aborts_before_any_candidate_write():
    from src_v3_9.shim_frequency import FrequencyCalibrationError
    acquire = Mock(side_effect=FrequencyCalibrationError('No reliable carrier'))
    write = Mock()
    panel = ShimPanel(acquire, write, frequency_supported=True)
    strategy_run = Mock()
    strategy = SimpleNamespace(name='test', selectable_metric=True, run=strategy_run)
    try:
        panel._shim_worker(strategy, {'tr_ms': 0, 'start_us': 100, 'settle_s': 0}, 'T2*')
        strategy_run.assert_not_called()
        write.assert_not_called()
        assert 'No reliable carrier' in panel.shim_status.value
        assert panel._final_applied_dac is None
    finally:
        close_widget_tree(panel.widget)


def test_load_gradient_free_fid_preserves_requested_frequencies_and_timing(monkeypatch):
    from src_v3_9 import app
    from src_v3_9.gui_sequence_panel import SequencePanel, build_fid_json
    sequence_panel = SequencePanel(apply_sequence_callback=lambda seq: 'Mock apply only.')
    old = build_fid_json(90, 100, 20000, 5, 4.95)
    old_copy = copy.deepcopy(old)
    sequence_panel._current_json = old
    sequence_panel.qc_p90.value = 47
    sequence_panel.qc_t_dead.value = 120
    sequence_panel.qc_t_acq_fid.value = 16000
    sequence_panel.qc_f_tx.value = 10.0
    sequence_panel.qc_f_rx.value = 9.9
    monkeypatch.setattr(app, '_seq_panel', sequence_panel)
    monkeypatch.setattr(app, '_shim_frequency_cache', {})
    try:
        assert app._shim_panel._load_fid_callback is app._load_gradient_free_shim_fid
        app._shim_panel.load_calibration_fid_btn.click()
        result = sequence_panel.get_current_sequence()
        assert result is not old and old == old_copy
        assert all(section[f'{axis}_gradient'] == section[f'{axis}_ref']
                   for section in result['SectionConfig'].values() for axis in 'xyz')
        first = next(section for section in result['SectionConfig'].values() if section['section_id'] == 0)
        assert all(first[f'{axis}_{kind}'] == 0 for axis in 'xyz' for kind in ('gradient', 'ref'))
        rf = next(section for section in result['SectionConfig'].values() if section['section_type'] == 0)
        rx = next(section for section in result['SectionConfig'].values() if section['section_type'] == 1)
        assert (rf['delay'], rx['delay'], result['SectionConfig']['PostTXPreTX']['delay']) == (47, 16000, 120)
        assert all(section['frequency_ch0'] == 10 and section['frequency_ch1'] == 9.9
                   for section in result['SectionConfig'].values())
        assert 'Gradient-free' in app._shim_panel.shim_status.value
    finally:
        sequence_panel.close()


def test_load_fid_is_blocked_by_another_reserved_worker(monkeypatch):
    from src_v3_9 import app, runtime_resources
    load = Mock()
    monkeypatch.setattr(app._seq_panel, 'load_sequence_dict', load)
    lease = runtime_resources.reserve_task('Another acquisition')
    try:
        app._shim_panel.load_calibration_fid_btn.click()
        load.assert_not_called()
        assert 'still running' in app._shim_panel.shim_status.value
    finally:
        lease.release()


def test_missing_sequence_is_a_fatal_calibration_error(monkeypatch):
    from src_v3_9 import app
    from src_v3_9.shim_frequency import FrequencyCalibrationError
    monkeypatch.setattr(app._seq_panel, 'get_current_sequence', lambda: {})
    monkeypatch.setattr(app._shim_panel, '_active_params', {'frequency_calibration': True, 'pll_multi': 1})
    with pytest.raises(FrequencyCalibrationError, match='Load gradient-free FID'):
        app._run_fid_for_shim(1, threading.Event(), tr_ms=0)


def test_frequency_reports_log_only_new_measurement_rows(caplog):
    panel = ShimPanel(Mock(), Mock(), frequency_supported=True)
    report = dict(evaluation=1, pass_index=2, pll_multi=2, tx_field_mhz=5.0,
                  rx_field_mhz=4.95, measured_if_hz=100003, stage='converged')
    try:
        with caplog.at_level('INFO', logger='autoshim.runner'):
            panel.report_frequency_calibration(report)
            panel.report_frequency_calibration(report)
        messages = [record.message for record in caplog.records if 'IF calibration evaluation=' in record.message]
        assert len(messages) == 1 and 'measuredIF_Hz=100003' in messages[0]
        assert len(panel.frequency_history) == 1
    finally:
        close_widget_tree(panel.widget)


def test_larmor_summary_keeps_initial_setting_and_only_latest_estimate():
    panel = ShimPanel(Mock(), Mock(), frequency_supported=True)
    try:
        panel.report_frequency_calibration(dict(stage='acquiring', actual_tx_hz=10e6))
        for evaluation in range(30):
            panel.report_frequency_calibration(dict(stage='converged', evaluation=evaluation,
                actual_tx_hz=10e6+evaluation*100, actual_lo_hz=9.9e6+evaluation*100,
                measured_if_hz=100000.2))
        text = panel.frequency_result.value
        assert '10.000000' in text and '10.002900 MHz' in text
        assert len(text) < 250 and '<table' not in text
        panel.report_frequency_calibration(dict(stage='failed', measured_if_hz=None))
        assert 'Calibration failed' in panel.frequency_result.value
        assert '10.002900 MHz' in panel.frequency_result.value
        panel.frequency_history.clear()  # A new optimization starts a new baseline.
        panel.report_frequency_calibration(dict(stage='acquiring', actual_tx_hz=20e6))
        assert '20.000000' in panel.frequency_result.value
        assert '10.002900' not in panel.frequency_result.value
    finally:
        close_widget_tree(panel.widget)


@pytest.mark.parametrize('calibration', [False, True])
def test_running_shim_reuses_sequence_snapshot_until_next_run(monkeypatch, calibration):
    from src_v3_9 import app
    from src_v3_9.gui_sequence_panel import build_fid_json
    source = build_fid_json(90, 100, 20000, 10, 9.9)
    for section in source['SectionConfig'].values():
        for axis in 'xyz':
            section[f'{axis}_gradient'] = section[f'{axis}_ref']
    original = copy.deepcopy(source)
    params = dict(frequency_calibration=calibration, pll_multi=1, start_us=100)
    monkeypatch.setattr(app._shim_panel, '_active_params', params)
    monkeypatch.setattr(app._shim_panel, '_frequency_run_id', 101)
    monkeypatch.setattr(app, '_shim_frequency_cache', {})
    monkeypatch.setattr(app._seq_panel, 'get_current_sequence', lambda: source)
    seen = []
    def acquire(averages, stop_flag, sequence=None, **kwargs):
        seen.append(copy.deepcopy(sequence))
        time = np.arange(20000)/1e6
        signal = np.exp(-time/.004)*np.cos(2*np.pi*100000*time)
        return signal, signal.copy(), 1e6
    monkeypatch.setattr(app, '_run_experiment_for_shim', acquire)
    app._run_fid_for_shim(1, threading.Event(), tr_ms=0)
    next_evaluation = len(seen)
    first_key = next(iter(source['SectionConfig']))
    source['SectionConfig'][first_key]['delay'] += 25
    app._run_fid_for_shim(1, threading.Event(), tr_ms=0)
    assert seen[next_evaluation] == seen[0]
    assert seen[next_evaluation]['SectionConfig'][first_key]['delay'] == original['SectionConfig'][first_key]['delay']
    app._shim_panel._frequency_run_id += 1
    app._run_fid_for_shim(1, threading.Event(), tr_ms=0)
    assert seen[-1]['SectionConfig'][first_key]['delay'] == source['SectionConfig'][first_key]['delay']
