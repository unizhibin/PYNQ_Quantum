"""Regression tests for FID feedback and shim DAC cancellation."""

from datetime import datetime, timezone
from pathlib import Path
import sys
import threading

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src_v3_9.gui_shim_panel import ShimPanel
from src_v3_9.shim_algorithms import measure_t2star_ms


FS_HZ = 1_000_000


def synthetic_fid(t2_ms):
    t = np.arange(20_000) / FS_HZ
    rng = np.random.default_rng(42)
    fid = np.exp(-t / (t2_ms * 1e-3)) * np.cos(2 * np.pi * 79_321 * t + 0.5)
    fid += 0.37 + rng.normal(0, 0.025, size=t.size)
    fid[:100] += 100_000
    return fid


@pytest.mark.parametrize('t2_ms', [0.3, 4, 40])
def test_t2star_ignores_switching_transient(t2_ms):
    assert measure_t2star_ms(synthetic_fid(t2_ms), FS_HZ, 100) == pytest.approx(t2_ms, rel=0.05)


def test_t2star_rejects_unresolved_window():
    t = np.arange(20_000) / FS_HZ
    with pytest.raises(ValueError, match='unresolved'):
        measure_t2star_ms(np.cos(2 * np.pi * 79_321 * t), FS_HZ, 100)
    with pytest.raises(ValueError, match='Too few'):
        measure_t2star_ms(synthetic_fid(4), FS_HZ, 20_000)


def test_shim_acquisition_returns_averaged_fid_and_actual_sample_rate(monkeypatch):
    import json
    from types import SimpleNamespace

    from src_v3_9 import app

    # This regression isolates averaging; closed-loop IF is covered separately.
    monkeypatch.setattr(app._shim_panel.frequency_calibration, 'value', False)
    fid_path = Path(app.__file__).parent / 'Sequences' / 'FID.txt'
    sequence = json.loads(fid_path.read_text(encoding='utf-8'))
    monkeypatch.setattr(app.mri_overlay, 'get_overlay',
                        lambda: SimpleNamespace(initialized=True))
    monkeypatch.setattr(app._seq_panel, 'get_current_sequence', lambda: sequence)
    monkeypatch.setattr(app._hw_panel, 'get_clock_div', lambda: 200)
    event = threading.Event()
    averaged = (synthetic_fid(4), synthetic_fid(3))
    sequence_args = []
    invalidations = []

    def run(*, seq_dict, config, stop_flag):
        assert config.num_averages == 3
        assert config.tr_ms == 125.0
        assert stop_flag is event
        sequence_args.append(seq_dict)
        return averaged

    monkeypatch.setattr(app, 'run_api_sequence', run)
    monkeypatch.setattr(app, '_clear_loaded_sequence', lambda: invalidations.append(True))
    ch0, ch1, fs = app._run_fid_for_shim(3, event, tr_ms=125.0)
    assert ch0 is averaged[0] and ch1 is averaged[1]
    assert fs == 500_000
    app._run_experiment_for_shim(3, event, sequence, tr_ms=125.0)
    assert sequence_args == [None, sequence]
    assert invalidations == [True]


def test_uploaded_strategy_validates_prompt_and_runs_through_panel():
    writes = []
    acquired = []

    def acquire(averages, stop_event, sequence, *, tr_ms):
        acquired.append((averages, sequence, stop_event, tr_ms))
        return [2.5], [0], FS_HZ

    panel = ShimPanel(None, lambda ch, val: writes.append((ch, val)),
                      run_experiment_callback=acquire)
    source = b"""
STRATEGY = {
    'api_version': 1, 'name': 'Projection demo', 'metric': 'Residual', 'unit': 'Hz',
    'parameters': {'dac': {'type': 'int', 'min': 0, 'max': 500},
                   'averages': {'type': 'int', 'default': 3, 'min': 1}}
}
def parse_prompt(text):
    return {'dac': int(text.removeprefix('set DAC to '))}

def run(ctx, params):
    assert ctx.read_dac()[2] == 0
    ctx.set_dac(2, params['dac'])
    ch0, _, _ = ctx.run_experiment({'a': 'sequence'}, averages=params['averages'])
    ctx.report(2, 3, ch0[0])
    return ch0[0]
"""
    name = 'projection.py'
    upload = {'name': name, 'content': memoryview(source), 'type': 'text/x-python',
              'size': len(source), 'last_modified': datetime.now(timezone.utc)}
    panel.strategy_upload.value = (
        {name: upload} if isinstance(panel.strategy_upload.value, dict) else (upload,))
    assert panel.strategy_choice.value == 'File: projection.py'
    assert '"averages": 3' in panel.parameter_prompt.value
    assert '"dac": null' in panel.parameter_prompt.value
    assert '"tr_ms": 1000.0' in panel.parameter_prompt.value
    assert '0 to 500' in panel.strategy_help.value
    assert 'required' in panel.strategy_help.value
    assert panel._score_fig.layout.yaxis.title.text == 'Residual (Hz)'

    panel.parameter_prompt.value = '{"dac": 501}'
    panel.run_shim_btn.click()
    assert 'outside its allowed range' in panel.shim_status.value
    assert writes == [] and acquired == []

    panel.parameter_prompt.value = 'set DAC to 25'
    panel.run_shim_btn.click()
    with panel._dac_lock:
        worker = panel._shim_thread
    if worker is not None:
        worker.join(5)
        assert not worker.is_alive()
    assert writes == [(2, 25)]
    assert acquired == [(3, {'a': 'sequence'}, panel._stop_flag, 1000.0)]
    assert list(panel._score_fig.data[0].x) == [2]
    assert 'Residual (Hz): 2.5' in panel.shim_status.value


@pytest.mark.parametrize('algorithm', [
    'Golden Section', 'Nelder-Mead', 'Bounded Bayesian Optimization',
])
@pytest.mark.parametrize('reset', [False, True])
def test_stop_or_reset_while_candidate_is_acquiring(algorithm, reset, monkeypatch):
    acquiring = threading.Event()
    release = threading.Event()
    writes = []
    fid = synthetic_fid(4)

    def acquire(averages, stop_event):
        assert averages == 3
        if len(writes) > 1:
            acquiring.set()
            assert release.wait(5)
            assert stop_event.is_set()
        return fid, None, FS_HZ

    panel = ShimPanel(acquire, lambda ch, val: writes.append((ch, val)))
    monkeypatch.setattr(panel._stop_flag, 'wait', lambda _: panel._stop_flag.is_set())
    panel.strategy_choice.value = algorithm
    panel.parameter_prompt.value = 'averages = 3'
    panel._dac_sliders[0].value = 800
    panel.run_shim_btn.click()
    worker = panel._shim_thread
    try:
        assert acquiring.wait(5)
        before = writes.copy()
        assert panel._current_dac[0] != 800
        if reset:
            panel.reset_dac_btn.click()
        else:
            panel.stop_shim_btn.click()
    finally:
        release.set()
        worker.join(5)

    assert not worker.is_alive()
    assert writes == before + ([(ch, 0) for ch in range(8)] if reset else [])
    held = dict(before)
    assert [slider.value for slider in panel._dac_sliders.values()] == (
        [0] * 8 if reset else [held.get(ch, 0) for ch in range(8)])
    assert ('set to 0' if reset else 'values held') in panel.shim_status.value


def test_bayesian_search_respects_integer_bounds_and_keeps_best(caplog):
    from src_v3_9.shim_strategies import bounded_bayesian

    dacs = dict.fromkeys(range(8), 123)
    dacs[0] = 0
    observed = []
    trace = []

    class Context:
        def read_dac(self):
            return dacs.copy()

        def set_dac(self, channel, value):
            dacs[channel] = value

        def wait(self, seconds):
            pass

        def check_stop(self):
            pass

        def acquire_fid(self, *, averages):
            observed.append(dacs.copy())
            return synthetic_fid(6 if dacs[0] == 0 else 2), None, FS_HZ

        def report(self, step, total, score):
            trace.append((step, score))

        def report_measurement(self, score, *, channels):
            assert tuple(channels) == (0,)

    caplog.set_level('INFO', logger='autoshim.bayesian')
    params = {name: spec['default'] for name, spec in bounded_bayesian.STRATEGY['parameters'].items()}
    params.update(channels=[0], search_range=[(0, 1)], warmup=2, max_iter=10)
    score = bounded_bayesian.run(Context(), params)
    assert [values[0] for values in observed] == [0, 1]
    assert all(values[ch] == 123 for values in observed for ch in range(1, 8))
    assert dacs == observed[0]
    assert score == pytest.approx(6, rel=0.05)
    assert trace == [(1, score), (2, score)]
    assert 'all bounded DAC combinations were measured' in caplog.text


@pytest.mark.parametrize('algorithm, overrides, labels', [
    ('Golden Section', 'channels = [0, 3]\nsearch_range = [(100, 102), (700, 702)]\nmax_iter = 1',
     # Each out-of-range initial channel is measured before clipping so a
     # low-SNR first candidate has a verified rollback DAC.
     ['Ch 0<br>Step 1–4', 'Ch 3<br>Step 5–8']),
    ('Bounded Bayesian Optimization', 'channels = [0, 3]\nsearch_range = [(100, 102), (700, 999)]\nmax_iter = 4',
     ['Ch 0, 3<br>Step 1–4']),
    ('Nelder-Mead', 'channels = [0, 3, 7]\n'
     'search_range = [(100, 102), (700, 999), (4095, 4095)]\nmax_iter = 1',
     ['Ch 0, 3, 7<br>Step 1–3']),
])
def test_progress_plots_measured_t2star_and_dac_snapshots(algorithm, overrides, labels, monkeypatch):
    from types import SimpleNamespace

    current = dict.fromkeys(range(8), 0)
    observed = []
    events = []
    fids = {tau: synthetic_fid(tau) for tau in (4, 6)}

    def acquire(averages, stop_event, *, tr_ms):
        assert tr_ms == 125.0
        events.append(('acquire',))
        observed.append(current.copy())
        tau = 6 if len(observed) % 2 else 4
        return fids[tau], None, FS_HZ

    def set_dac(channel, value):
        events.append(('write',))
        current[channel] = value

    panel = ShimPanel(acquire, set_dac)
    monkeypatch.setattr(panel._stop_flag, 'wait',
                        lambda seconds: events.append(('wait', seconds)))
    panel.strategy_choice.value = algorithm
    panel.parameter_prompt.value = f'settle_s = 0.025\ntr_ms = 125\n{overrides}'
    panel.run_shim_btn.click()
    worker = panel._shim_thread
    if worker is not None:
        worker.join(5)
        assert not worker.is_alive()

    fig = panel._score_fig
    trace = fig.data[0]
    assert panel.last_score is not None
    for index, event in enumerate(events):
        if event == ('acquire',):
            assert events[index - 1] == ('wait', 0.025)
            assert events[index + 1] == ('wait', 0.125)
    assert observed[0] == dict.fromkeys(range(8), 0)
    assert observed[-1] == current
    candidates = observed[1:-1]
    assert list(trace.x) == list(range(1, len(candidates) + 1))
    assert list(trace.y) == pytest.approx([4 if i % 2 == 0 else 6
                                          for i in range(len(candidates))], rel=0.05)
    assert fig.layout.yaxis.title.text == 'T2* (ms)'
    assert [annotation.text for annotation in fig.layout.annotations] == labels
    assert [shape.x0 for shape in fig.layout.shapes] == ([4.5] if len(labels) == 2 else [])
    for text, values in zip(trace.text, candidates):
        assert all(f'Ch {ch} (' in text for ch in values)
        assert [int(fragment.split(' = ')[-1]) for row in text.split('<br>')[1:]
                for fragment in row.split(' · ')] == list(values.values())
    panel._on_progress_point(trace, SimpleNamespace(point_inds=[1]), None)
    assert panel._point_detail.value == trace.text[1]
    selected = panel._strategies[algorithm].parse_parameters(panel.parameter_prompt.value)
    for channel, (lo, hi) in zip(selected['channels'], selected['search_range']):
        for dacs in candidates:
            assert type(dacs[channel]) is int
            if algorithm == 'Golden Section':
                # The unchanged original DAC remains visible while establishing
                # a recovery baseline, and until this channel's search starts.
                assert dacs[channel] == observed[0][channel] or lo <= dacs[channel] <= hi
            else:
                assert lo <= dacs[channel] <= hi
    table = panel._acceptance_result.value
    assert 'Before / After Optimization' in table
    assert all(label in table for label in (
        'FWHM (Hz)', 'Width at 0.55% (Hz)', 'Width at 0.11% (Hz)', 'T2* (ms)'))


def test_defaults_prefill_and_channel_ranges_validate():
    panel = ShimPanel(None, lambda *_: None)
    for name in panel.strategy_choice.options:
        panel.strategy_choice.value = name
        strategy = panel._strategies[name]
        params = strategy.parse_parameters(panel.parameter_prompt.value)
        assert panel.parameter_prompt.value == strategy.default_prompt()
        assert params['search_range'] == [(0, 4095)] * len(params['channels'])
        with pytest.raises(ValueError, match='one .* pair per channel'):
            strategy.parse_parameters('channels = [3, 0]\nsearch_range = [(0, 4095)]')
        with pytest.raises(ValueError, match='integer .* pairs'):
            strategy.parse_parameters('channels = [0]\nsearch_range = [(0, 2.5)]')
        assert strategy.parse_parameters(
            '{"channels": [3, 0], "search_range": [[4095, 4095], [200, 700]]}'
        )['search_range'] == [(4095, 4095), (200, 700)]
    last = panel.strategy_choice.value
    panel.parameter_prompt.value = 'averages = 4'
    panel.strategy_choice.value = 'Golden Section'
    panel.strategy_choice.value = last
    strategy = panel._strategies[last]
    params = strategy.parse_parameters(panel.parameter_prompt.value)
    assert params['averages'] == 4
    assert params['tr_ms'] == 1000.0
    assert set(params) == set(strategy.parameters)
    assert all(f'{key} = ' in panel.parameter_prompt.value for key in params)


def test_bayesian_upload_after_fresh_import(monkeypatch):
    from src_v3_9 import shim_algorithms
    from src_v3_9.shim_strategy import load_strategy
    from src_v3_9.shim_strategies import bounded_bayesian

    source = Path(bounded_bayesian.__file__).read_bytes()
    with monkeypatch.context() as stale_kernel:
        stale_kernel.delattr(shim_algorithms, 'DacSpace')
        with pytest.raises(ImportError, match='DacSpace'):
            load_strategy('bounded_bayesian.py', source)
    strategy = load_strategy('bounded_bayesian.py', source)
    assert strategy.parse_parameters(strategy.default_prompt())['tr_ms'] == 1000.0


def test_dac_normalization_respects_different_channel_spans():
    from src_v3_9.shim_algorithms import DacSpace

    space = DacSpace([(100, 200), (500, 2500), (4095, 4095)])
    assert space.encode([125, 1000, 4095]).tolist() == [0.25, 0.25, 0]
    assert space.decode([0.25, 0.25, 0.25]).tolist() == [125, 1000, 4095]
    assert space.decode([-0.1, 1.1, 1]).tolist() == [100, 2500, 4095]


def test_fwhm_reports_absorption_width_in_hz():
    from src_v3_9.shim_algorithms import measure_fwhm_hz

    width = measure_fwhm_hz(synthetic_fid(2), FS_HZ, 100, peak_hz=79_000)
    assert width == pytest.approx(1 / (np.pi * 0.002), rel=0.08)


def test_lineshape_reports_low_widths_only_when_resolved():
    from src_v3_9.shim_algorithms import measure_lineshape

    t = np.arange(120_000) / FS_HZ
    signal = np.exp(-t / 0.004) * np.cos(2 * np.pi * 79_321 * t + 0.5)
    noise = np.random.default_rng(10).normal(size=t.size)
    peak, clean = measure_lineshape(signal + 0.0001 * noise, FS_HZ, 100)
    assert peak == pytest.approx(79_321, abs=3)
    assert 0 < clean[50] < clean[0.55] < clean[0.11]
    _, noisy = measure_lineshape(signal + 0.025 * noise, FS_HZ, 100)
    assert noisy[50] == pytest.approx(clean[50], rel=0.08)
    assert noisy[0.55] is None and noisy[0.11] is None


@pytest.mark.parametrize('algorithm', ['Golden Section', 'Nelder-Mead', 'Bounded Bayesian Optimization'])
@pytest.mark.parametrize('metric, label, better', [
    ('fwhm', 'FWHM (Hz)', min),
    ('fid_area', 'FID Integrated Area (mV·ms)', max),
])
def test_metric_dropdown_tunes_and_plots_in_physical_units(algorithm, metric, label, better):
    current = [0] * 8
    fids = [synthetic_fid(1), synthetic_fid(4)]

    def acquire(averages, stop_event):
        return fids[current[0]], None, FS_HZ

    panel = ShimPanel(acquire, current.__setitem__)
    panel.strategy_choice.value = algorithm
    panel.metric_choice.value = metric
    panel.parameter_prompt.value = (
        'channels = [0]\nsearch_range = [(0, 1)]\n'
        'settle_s = 0\ntr_ms = 0\nmax_iter = 2\ntarget_ms = 0.000001')
    panel.run_shim_btn.click()
    worker = panel._shim_thread
    if worker is not None:
        worker.join(5)
        assert not worker.is_alive()
    values = panel._score_fig.data[0].y
    assert len(values) == 2  # T2* target is irrelevant in both modes.
    assert panel._score_fig.layout.yaxis.title.text == label
    assert all(value > 0 for value in values)
    assert panel.last_score == pytest.approx(better(values))
    assert current[0] == 1
    assert label in panel.shim_status.value
