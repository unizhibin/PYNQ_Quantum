"""Calibration pass limits, median frequency estimates and channel-list offsets."""
from copy import deepcopy
import json
from pathlib import Path
import re
import sys
import threading

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src_v3_9 import shim_frequency as frequency
from src_v3_9.shim_strategy import Strategy, ShimStopped
from test_shim_frequency import fid_sequence, PhysicalReceiver
from test_shim_rounds import MODULES, experiment


@pytest.mark.parametrize('module', MODULES)
def test_continue_slices_channels_and_matching_bounds_only_for_first_round(module):
    strategy, params, ctx, current, starts, points, _ = experiment(module)
    params.update(channels=[0, 1, 3, 2, 4, 5], search_range=[(100, 300), (400, 800),
                  (600, 900), (600, 850), (650, 950), (700, 999)],
                  rounds=2, max_iter=3, **{'continue': True, 'continue_from': 2})
    original = deepcopy(params)
    events = []
    write = ctx._write
    def record(channel, value):
        events.append((ctx.round_index, channel, value))
        write(channel, value)
    ctx._write = record
    try:
        strategy.run(ctx, params)
        first = [(ch, val) for index, ch, val in events if index == 1]
        assert first[0][0] == 3
        assert {ch for ch, _ in first} <= {3, 2, 4, 5}
        bounds = dict(zip(params['channels'], params['search_range']))
        assert all(bounds[ch][0] <= value <= bounds[ch][1] for ch, value in first)
        assert all(point[2][0] == 100 and point[2][1] == 400 for point in points if point[0] == 1)
        assert {0, 1} <= {ch for index, ch, _ in events if index == 2}
        assert params == original
        assert len(starts) == 2
    finally:
        ctx._close()


@pytest.mark.parametrize('module', MODULES)
def test_prompt_defaults_and_validation(module):
    strategy = Strategy.from_module(module)
    params = strategy.parse_parameters(strategy.default_prompt())
    assert params['fid_converge_retry_number'] == 3
    assert params['calibrate_by_avg'] is False
    assert params['continue'] is False and params['continue_from'] == 0
    for invalid in ('continue = true\ncontinue_from = 8',
                    'continue_from = -1', 'continue_from = 1.5',
                    'fid_converge_retry_number = 0', 'fid_converge_retry_number = 101',
                    'calibrate_by_avg = 1', 'calibrate_by_avg = true\naverages = 129'):
        with pytest.raises(ValueError):
            strategy.parse_parameters(invalid)


def test_median_of_separate_frequency_estimates_and_recovery(monkeypatch):
    # One outlying estimate must not pull TX as a mean would. Use known estimator
    # outputs to isolate aggregation from the independently tested FFT estimator.
    estimates = iter([100200, 100220, 101500, 100005, 100010, 100800])
    monkeypatch.setattr(frequency, '_estimate_if', lambda *args, **kw: (next(estimates), {'snr': 30}))
    receiver = PhysicalReceiver(multi=8)
    class Stop:
        def __init__(self): self.waits = []
        def is_set(self): return False
        def wait(self, duration): self.waits.append(duration); return False
    stop = Stop()
    _, adjusted, report = frequency.calibrate_fid(receiver, fid_sequence(8), pll_multi=8,
        frequency_samples=3, max_passes=2, tr_ms=250, stop_event=stop)
    assert len(receiver.sequences) == 6
    assert stop.waits == [.25] * 5
    assert adjusted['SectionConfig']['Excite']['frequency_ch0'] * 8e6 == pytest.approx(10000220)
    assert report['measured_if_hz'] == 100010
    assert report['frequency_aggregation'] == 'median'
    assert report['frequency_samples'] == 3
    assert report['history'][0]['sample_if_hz'] == [100200, 100220, 101500]


def test_configurable_pass_limit_above_previous_limit(monkeypatch):
    count = 0
    def estimate(*args, **kwargs):
        nonlocal count
        count += 1
        return (100200 if count < 12 else 100000), {}
    monkeypatch.setattr(frequency, '_estimate_if', estimate)
    receiver = PhysicalReceiver()
    frequency.calibrate_fid(receiver, fid_sequence(), pll_multi=1, max_passes=12, tr_ms=0)
    assert count == 12
    count = 0
    with pytest.raises(frequency.FrequencyCalibrationError, match='within 4'):
        frequency.calibrate_fid(receiver, fid_sequence(), pll_multi=1, max_passes=4, tr_ms=0)
    assert count == 4


def test_median_frequency_feedback_with_real_noisy_fids_and_pll_eight():
    receiver = PhysicalReceiver(multi=8, shift=200, noise=.002)
    _, _, report = frequency.calibrate_fid(receiver, fid_sequence(8), pll_multi=8,
        frequency_samples=3, tr_ms=0)
    assert report['converged'] and report['passes'] == 2
    assert len(receiver.sequences) == 6
    assert report['actual_tx_hz'] == pytest.approx(receiver.larmor, abs=5)


@pytest.mark.parametrize('changed_source', [False, True])
def test_continue_only_reuses_frequency_for_unchanged_sequence(monkeypatch, changed_source):
    from src_v3_9 import app
    source = fid_sequence(8)
    params = dict(pll_multi=8, frequency_calibration=True, **{'continue': True})
    monkeypatch.setattr(app._seq_panel, 'get_current_sequence', lambda: source)
    monkeypatch.setattr(app._shim_panel, '_active_params', params)
    monkeypatch.setattr(app._shim_panel, '_frequency_run_id', 800)
    cached = frequency._set_fields(source, 10.002/8, 9.902/8)
    monkeypatch.setattr(app, '_shim_frequency_cache', dict(
        key=(799, app._sequence_signature(source), 8.), sequence=cached))
    if changed_source:
        source['SectionConfig']['Excite']['delay'] += 1
    seen = []
    receiver = PhysicalReceiver(multi=8, shift=2000)
    def acquire(averages, stop_flag, sequence=None, **kwargs):
        seen.append(deepcopy(sequence))
        return receiver(sequence)
    monkeypatch.setattr(app, '_run_experiment_for_shim', acquire)
    app._run_fid_for_shim(1, threading.Event(), tr_ms=0)
    expected_tx = 10/8 if changed_source else 10.002/8
    assert seen[0]['SectionConfig']['Excite']['frequency_ch0'] == expected_tx


def test_median_does_not_bypass_noise_rejection_or_stop():
    def noise(sequence):
        rng = np.random.default_rng(801)
        data = rng.normal(size=8192)
        return data, data.copy(), 1e6
    with pytest.raises(frequency.FrequencyCalibrationError):
        frequency.calibrate_fid(noise, fid_sequence(), pll_multi=1, frequency_samples=3, tr_ms=0)
    stop = threading.Event()
    receiver = PhysicalReceiver()
    def acquire(sequence):
        data = receiver(sequence)
        stop.set()
        return data
    with pytest.raises(ShimStopped):
        frequency.calibrate_fid(acquire, fid_sequence(), pll_multi=1,
                                frequency_samples=3, stop_event=stop, tr_ms=0)
    assert len(receiver.sequences) == 1


def test_app_uses_single_calibration_scans_but_preserves_score_averages(monkeypatch):
    from src_v3_9 import app
    from src_v3_9.gui_sequence_panel import build_fid_json
    sequence = build_fid_json(60, 100, 20000, 1.25, 1.2375)
    monkeypatch.setattr(app._seq_panel, 'get_current_sequence', lambda: sequence)
    monkeypatch.setattr(app._shim_panel, '_active_params', dict(pll_multi=8,
        frequency_calibration=True, calibrate_by_avg=True, fid_converge_retry_number=7))
    monkeypatch.setattr(app, '_shim_frequency_cache', {})
    calls = []
    def acquire(averages, *args, **kwargs):
        calls.append(averages)
        t = np.arange(20000) / 1e6
        signal = np.exp(-t/.004) * np.cos(2*np.pi*100000*t)
        return signal, signal.copy(), 1e6
    monkeypatch.setattr(app, '_run_experiment_for_shim', acquire)
    original = frequency.calibrate_fid
    def calibrate(*args, **kwargs):
        assert kwargs['max_passes'] == 7
        return original(*args, **kwargs)
    monkeypatch.setattr(frequency, 'calibrate_fid', calibrate)
    app._run_fid_for_shim(3, threading.Event(), tr_ms=0)
    assert calls == [1, 1, 1, 3]


def test_notebooks_and_measurement_guide_are_english():
    for filename in ('LAUNCH_V3_9_MainGUI.ipynb', 'LAUNCH_V3_9_MainGUI_MagMeasurement.ipynb',
                     'MAG_MEASUREMENT_README.md'):
        content = (ROOT / filename).read_text(encoding='utf-8')
        decoded = json.dumps(json.loads(content), ensure_ascii=False) if filename.endswith('.ipynb') else content
        assert not re.search(r'[\u3400-\u9fff]', decoded), filename
