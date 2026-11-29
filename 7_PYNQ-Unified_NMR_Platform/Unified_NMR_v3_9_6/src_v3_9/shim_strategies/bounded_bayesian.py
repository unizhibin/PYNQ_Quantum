"""Gaussian-process UCB on a bounded, integer shim DAC search space."""

import logging
from itertools import product

import numpy as np
from scipy.linalg import cho_factor, cho_solve, solve_triangular
from scipy.spatial.distance import cdist

from src_v3_9.shim_algorithms import DacSpace, SHIM_CHANNEL_NAMES
from src_v3_9.runtime_resources import ensure_memory_budget, MIB
from src_v3_9.shim_strategies._t2star import FidObjective, PARAMETERS, search_parameters, run_rounds


LOG = logging.getLogger('autoshim.bayesian')

STRATEGY = {
    'api_version': 1,
    'name': 'Bounded Bayesian Optimization',
    'metric': 'T2*',
    'unit': 'ms',
    'selectable_metric': True,
    'parameters': {
        **PARAMETERS,
        'max_iter': {'type': 'int', 'default': 40, 'min': 1,
                     'help': 'Maximum candidate measurements per round, including the starting point.'},
        **search_parameters(list(SHIM_CHANNEL_NAMES)),
        'warmup': {'type': 'int', 'default': 8, 'min': 1,
                   'help': 'Initial measurements including the starting point, before GP-guided search.'},
        'exploration': {'type': 'float', 'default': 2.0, 'min': 0,
                        'help': 'Weight of posterior uncertainty in the UCB acquisition score.'},
        'seed': {'type': 'int', 'default': 42, 'min': 0,
                 'help': 'Random seed for candidate generation; round r uses seed + r - 1.'},
    },
}


def _matern52(x, y):
    distance = np.sqrt(5) * cdist(x, y) / (0.4 * np.sqrt(x.shape[1]))
    return (1 + distance + distance**2 / 3) * np.exp(-distance)


def _upper_confidence_bound(candidates, observed, scores, exploration):
    """Predict standardized T2* and score by mean plus exploration times SD."""
    ensure_memory_budget(32 * MIB + 64 * len(observed)**2 +
                         64 * len(observed) * len(candidates), label='Bayesian GP')
    scores = (scores - np.mean(scores)) / max(float(np.std(scores)), 0.01)
    kernel = _matern52(observed, observed)
    # A small observation-noise term regularizes near-identical DAC settings.
    kernel.flat[:: len(observed) + 1] += 0.05**2
    factor = cho_factor(kernel, lower=True)
    cross = _matern52(observed, candidates)
    mean = cross.T @ cho_solve(factor, scores)
    projection = solve_triangular(factor[0], cross, lower=True)
    variance = np.maximum(1 - np.sum(projection**2, axis=0), 0)
    return mean + exploration * np.sqrt(variance)


def _suggest(rng, space, tried, scores, best, guided, exploration):
    dimensions = len(space.span)
    if not guided:
        for candidate in space.decode(rng.random((32, dimensions))):
            if tuple(candidate) not in tried:
                return tuple(candidate)
    else:
        global_points = rng.random((1024, dimensions))
        local_points = rng.normal(space.encode(best), 0.15, size=global_points.shape)
        pool = np.unique(space.decode(np.vstack((global_points, local_points))), axis=0)
        pool = np.array([point for point in pool if tuple(point) not in tried])
        if len(pool):
            free = space.span > 0
            observed = space.encode(list(scores))[:, free]
            acquisition = _upper_confidence_bound(
                space.encode(pool)[:, free], observed,
                np.array(list(scores.values())), exploration)
            return tuple(pool[np.argmax(acquisition)])
    # Small integer domains can exhaust all points in the random pool.
    return next((point for point in product(*(range(a, b + 1) for a, b in zip(space.low, space.high)))
                 if point not in tried), None)


def run(ctx, params):
    return run_rounds(ctx, params, _run_round)


def _run_round(ctx, params):
    channels = params['channels']
    initial = ctx.read_dac()
    space = DacSpace(params['search_range'])
    center = space.decode(space.encode([initial[ch] for ch in channels]))
    budget = params['max_iter']
    rng = np.random.default_rng(params['seed'])
    objective = FidObjective(ctx, params)
    scores = {}
    tried = set()
    best = None
    best_score = -np.inf
    LOG.info('Start channels=%s DAC bounds=%s measurement budget=%d',
             channels, params['search_range'], budget)

    for step in range(1, budget + 1):
        ctx.check_stop()
        guided = step > params['warmup'] and len(scores) >= 2
        candidate = (tuple(center) if step == 1 else _suggest(
            rng, space, tried, scores, best, guided, params['exploration']))
        if candidate is None:
            LOG.info('Finished: all bounded DAC combinations were measured')
            break
        dac = {ch: int(value) for ch, value in zip(channels, candidate)}
        stage = 'baseline' if step == 1 else ('UCB' if guided else 'warmup')
        LOG.info('[%d/%d] %s candidate DAC=%s', step, budget, stage, dac)
        for ch, value in dac.items():
            ctx.set_dac(ch, value)
        ctx.wait(params['settle_s'])
        score = objective.measure(channels)
        tried.add(candidate)
        if score > 0:
            scores[candidate] = score
            if score > best_score:
                best, best_score = candidate, score
            LOG.info('[%d/%d] %s=%.4g, best=%.4g', step, budget, objective.label,
                     objective.physical(score), objective.physical(best_score))
        else:
            LOG.info('[%d/%d] %s unresolved, best=%.4g', step, budget, objective.label,
                     objective.physical(best_score))
        ctx.report(step, budget, objective.physical(best_score))
        if objective.target and best_score >= objective.target:
            LOG.info('Finished: reached target %s=%.4g', objective.label, objective.target)
            break

    ctx.check_stop()
    if best is None:
        raise ValueError('No usable FID metric was measured. Current DAC values held.')
    for channel, value in zip(channels, best):
        ctx.set_dac(channel, int(value))
    value = objective.physical(best_score)
    LOG.info('Applied best DAC=%s %s=%.4g', dict(zip(channels, map(int, best))), objective.label, value)
    return value
