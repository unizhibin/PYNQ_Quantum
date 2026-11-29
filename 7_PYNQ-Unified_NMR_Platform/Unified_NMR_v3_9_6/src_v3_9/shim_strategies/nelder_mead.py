from src_v3_9.shim_algorithms import SHIM_CHANNEL_NAMES, nelder_mead_optimize
from src_v3_9.shim_strategies._t2star import PARAMETERS, run_t2star, search_parameters


STRATEGY = {
    'api_version': 1,
    'name': 'Nelder-Mead',
    'metric': 'T2*',
    'unit': 'ms',
    'selectable_metric': True,
    'parameters': {
        **PARAMETERS,
        **search_parameters(list(SHIM_CHANNEL_NAMES)),
    },
}


def run(ctx, params):
    return run_t2star(ctx, params, nelder_mead_optimize, params['channels'], params['search_range'])
