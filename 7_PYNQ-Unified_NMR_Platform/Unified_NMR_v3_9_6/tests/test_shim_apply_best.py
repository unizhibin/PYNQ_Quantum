"""Historical best applies one complete measured vector, never per-channel maxima."""
from dataclasses import replace
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src_v3_9.gui_shim_panel import ShimPanel
from src_v3_9.runtime_resources import close_widget_tree, reserve_task


@pytest.fixture
def panel():
    instance = ShimPanel(lambda *args: None, lambda *args: None, frequency_supported=True)
    instance._measure_acceptance = lambda *args: (100000, {})
    yield instance
    close_widget_tree(instance.widget)


def measured_run(panel, metric='t2star', *, stopped=False):
    scores = [20., 10., 15., None] if metric == 'fwhm' else [10., 30., 20., None]
    snapshots = [{ch: point*100+ch*7 for ch in range(8)} for point in range(1, 5)]
    panel.metric_choice.value = metric
    def run(ctx, params):
        for point, (score, dacs) in enumerate(zip(scores, snapshots), 1):
            ctx.begin_round(min(point, 3), 3)
            for ch, value in dacs.items():
                ctx.set_dac(ch, value)
            ctx.report_measurement(score, channels=(0, 1))
        if stopped:
            panel._on_stop_shim(None)
            ctx.check_stop()
        return scores[-2]
    strategy = SimpleNamespace(name='History fixture', selectable_metric=True, run=run)
    panel._shim_thread = object()
    panel._shim_worker(strategy, {'tr_ms': 0, 'objective_metric': metric}, metric)
    return snapshots


@pytest.mark.parametrize('metric', ['t2star', 'fid_area', 'fwhm'])
def test_apply_updates_all_eight_writes_sliders_and_final_snapshot(panel, metric):
    snapshots = measured_run(panel, metric)
    assert panel._current_dac == snapshots[-1]
    assert panel._best_measurement['dacs'] == snapshots[1]
    assert panel._best_measurement['round'] == 2
    assert panel._best_measurement['step'] == 2
    assert not panel.apply_best_btn.disabled
    writes = []
    panel._shim_dac_set_fn = lambda ch, value: writes.append((ch, value))
    panel._snr_locks = {0: snapshots[-1][0]}
    panel.apply_best_btn.click()
    assert writes == list(snapshots[1].items())
    assert panel._current_dac == panel._final_applied_dac == snapshots[1]
    assert all(slider.value == snapshots[1][ch] for ch, slider in panel._dac_sliders.items())
    assert panel.last_score == (10 if metric == 'fwhm' else 30)
    assert panel._snr_locks == {}
    assert 'Historical best DAC applied' in panel._dac_summary.value
    assert 'Round 2, step 2' in panel.shim_status.value
    assert 'not remeasured' in panel.shim_status.value
    assert 'no longer current' in panel._acceptance_result.value
    assert 'has not been recalibrated' in panel.frequency_result.value


def test_no_valid_history_button_is_disabled(panel):
    assert panel.apply_best_btn.disabled
    writes = []
    panel._shim_dac_set_fn = lambda *args: writes.append(args)
    panel._on_apply_best(None)
    assert not writes


def test_apply_is_blocked_while_running(panel):
    measured_run(panel)
    panel._shim_thread = object()
    writes = []
    panel._shim_dac_set_fn = lambda *args: writes.append(args)
    panel._on_apply_best(None)
    assert not writes
    panel._shim_thread = None


def test_stop_holds_values_until_explicit_apply(panel):
    snapshots = measured_run(panel, stopped=True)
    assert panel._current_dac == snapshots[-1]
    assert panel._final_applied_dac is None
    assert not panel.apply_best_btn.disabled
    panel.apply_best_btn.click()
    assert panel._current_dac == panel._final_applied_dac == snapshots[1]


def test_other_hardware_task_prevents_writes_and_preserves_snapshot(panel):
    snapshots = measured_run(panel)
    writes = []
    panel._shim_dac_set_fn = lambda *args: writes.append(args)
    with reserve_task('Other hardware operation'):
        panel.apply_best_btn.click()
    assert writes == []
    assert panel._final_applied_dac == snapshots[-1]


def test_write_failure_reports_partial_state_without_claiming_success(panel):
    snapshots = measured_run(panel)
    writes = []
    def write(ch, value):
        if ch == 3:
            raise RuntimeError('Synthetic SPI failure')
        writes.append((ch, value))
    panel._shim_dac_set_fn = write
    panel.apply_best_btn.click()
    assert writes == [(ch, snapshots[1][ch]) for ch in range(3)]
    assert panel._current_dac == {ch: snapshots[1 if ch < 3 else -1][ch] for ch in range(8)}
    assert panel._final_applied_dac is None
    assert panel.last_score is None
    assert 'failed on Ch 3' in panel.shim_status.value
    assert 'apply failed' in panel._dac_summary.value
    assert not panel.apply_best_btn.disabled  # Explicit retry remains available.


def test_manual_edits_keep_best_available_and_metric_change_invalidates_it(panel):
    snapshots = measured_run(panel)
    panel._dac_sliders[0].value = 17
    assert panel._best_measurement['dacs'] == snapshots[1]
    panel.apply_best_btn.click()
    assert panel._current_dac == snapshots[1]
    panel.metric_choice.value = 'fwhm'
    assert panel._best_measurement is None and panel.apply_best_btn.disabled


def test_new_run_keeps_current_dacs_but_clears_previous_best(panel):
    measured_run(panel)
    panel.apply_best_btn.click()
    expected = panel._current_dac.copy()
    writes, starts = [], []
    panel._shim_dac_set_fn = lambda *args: writes.append(args)
    key = panel.strategy_choice.value
    def run(ctx, params):
        starts.append(ctx.read_dac())
        assert panel._best_measurement is None
        assert panel.apply_best_btn.disabled
        return 1.0
    panel._strategies[key] = replace(panel._strategies[key], run=run)
    panel.parameter_prompt.value = 'tr_ms = 0\nsettle_s = 0'
    panel.run_shim_btn.click()
    worker = panel._shim_thread
    if worker is not None:
        worker.join(5)
        assert not worker.is_alive()
    assert starts == [expected] and writes == []
    assert panel._current_dac == expected
    assert panel.apply_best_btn.disabled
