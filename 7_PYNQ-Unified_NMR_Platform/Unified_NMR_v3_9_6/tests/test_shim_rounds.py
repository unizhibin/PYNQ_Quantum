"""Repeated searches on coupled shim fields, including carry-forward and Stop."""
from pathlib import Path
import sys
import threading

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src_v3_9.shim_strategy import ShimContext, ShimStopped, Strategy, load_strategy
from src_v3_9.shim_strategies import golden_section, nelder_mead, bounded_bayesian

MODULES = [golden_section, nelder_mead, bounded_bayesian]


def experiment(module, metric='t2star', *, target=0, stop_at=None):
    strategy = Strategy.from_module(module)
    params = strategy.parse_parameters('rounds = 3\nchannels = [0, 1]\n'
        'search_range = [(100, 300), (400, 800)]\nmax_iter = 8\ntr_ms = 0\nsettle_s = 0')
    params.update(objective_metric=metric, target_ms=target)
    current = dict.fromkeys(range(8), 777)
    current.update({0:100, 1:400})
    stop = threading.Event()
    starts, points, writes = [], [], []
    time = np.arange(16000)/1e6

    def write(channel, value):
        assert type(value) is int
        current[channel] = value
        writes.append(current.copy())

    def acquire(averages, event):
        # An elongated, coupled field makes a second coordinate sweep useful.
        x, y = (current[0]-100)/200, (current[1]-400)/400
        cost = (x-y)**2 + .1*(y-.85)**2
        t2 = .002 + .008/(1+20*cost)
        signal = np.exp(-time/t2)*np.cos(2*np.pi*100000*time+.3)
        if stop_at == 'acquire' and ctx.round_index == 2:
            event.set()
        return signal, signal.copy(), 1e6

    class Context(ShimContext):
        def begin_round(self, index, total):
            super().begin_round(index, total)
            starts.append((index, current.copy()))
            if stop_at == 'boundary' and index == 2:
                stop.set()

    ctx = Context(stop, current.copy, write, None, acquire, lambda *args: None,
        measurement=lambda value, channels, dacs: points.append((ctx.round_index, value, dacs.copy())), tr_ms=0)
    return strategy, params, ctx, current, starts, points, writes


@pytest.mark.parametrize('module', MODULES)
@pytest.mark.parametrize('metric', ['t2star', 'fwhm', 'fid_area'])
def test_rounds_start_at_previous_best_and_remeasure(module, metric):
    strategy, params, ctx, current, starts, points, _ = experiment(module, metric)
    result = strategy.run(ctx, params)
    assert [index for index, _ in starts] == [1, 2, 3]
    choose = min if metric == 'fwhm' else max
    for index, initial in starts:
        measured = [p for p in points if p[0] == index]
        assert measured[0][2] == initial
        best = choose(measured, key=lambda p: p[1])
        ending = starts[index][1] if index < 3 else current
        # Deterministic measurements tie at the same physical setting.
        assert ending == best[2]
        assert all(p[2][ch] == 777 for p in measured for ch in range(2, 8))
        assert all(100 <= p[2][0] <= 300 and 400 <= p[2][1] <= 800 for p in measured)
    assert result == pytest.approx(choose(p[1] for p in points if p[0] == 3))
    if module is golden_section and metric == 't2star':
        assert result > max(p[1] for p in points if p[0] == 1)


@pytest.mark.parametrize('module', MODULES)
def test_target_stops_all_rounds(module):
    strategy, params, ctx, _, starts, _, _ = experiment(module, target=1)
    assert strategy.run(ctx, params) >= 1
    assert len(starts) == 1


@pytest.mark.parametrize('module', MODULES)
@pytest.mark.parametrize('stop_at', ['boundary', 'acquire'])
def test_stop_holds_last_written_values_across_round_boundary(module, stop_at):
    strategy, params, ctx, current, starts, _, writes = experiment(module, stop_at=stop_at)
    with pytest.raises(ShimStopped):
        strategy.run(ctx, params)
    assert len(starts) == 2
    assert current == writes[-1]
    if stop_at == 'boundary':
        assert current == starts[-1][1]


@pytest.mark.parametrize('module', MODULES)
def test_rounds_parameter_loaded_from_dropdown_or_python_file(module):
    for strategy in (Strategy.from_module(module), load_strategy(Path(module.__file__).name,
                                                               Path(module.__file__).read_bytes())):
        assert 'rounds = 1' in strategy.default_prompt()
        assert strategy.parse_parameters('rounds = 4')['rounds'] == 4
        for invalid in ('0', '-1', '101', '1.5', 'true'):
            with pytest.raises(ValueError):
                strategy.parse_parameters(f'rounds = {invalid}')


def test_bayesian_rounds_use_reproducible_distinct_random_streams(monkeypatch):
    seeds = []
    original = np.random.default_rng
    def record_seed(seed):
        seeds.append(seed)
        return original(seed)
    monkeypatch.setattr(bounded_bayesian.np.random, 'default_rng', record_seed)
    strategy, params, ctx, *_ = experiment(bounded_bayesian)
    strategy.run(ctx, params)
    assert seeds == [params['seed'], params['seed']+1, params['seed']+2]


def test_bayesian_gp_observations_reset_each_round(monkeypatch):
    sizes = []
    original = bounded_bayesian._upper_confidence_bound
    strategy, params, ctx, *_ = experiment(bounded_bayesian)
    params['warmup'] = 2
    def record_size(candidates, observed, scores, exploration):
        sizes.append((ctx.round_index, len(observed)))
        return original(candidates, observed, scores, exploration)
    monkeypatch.setattr(bounded_bayesian, '_upper_confidence_bound', record_size)
    strategy.run(ctx, params)
    for index in range(1, 4):
        assert [size for round_index, size in sizes if round_index == index] == list(range(2, 8))
