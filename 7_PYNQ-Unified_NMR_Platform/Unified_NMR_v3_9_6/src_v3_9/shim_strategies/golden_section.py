from src_v3_9.shim_algorithms import auto_cali_golden
from src_v3_9.shim_strategies._t2star import PARAMETERS, run_t2star, search_parameters


STRATEGY = {
    'api_version': 1,
    'name': 'Golden Section',
    'metric': 'T2*',
    'unit': 'ms',
    'selectable_metric': True,
    'parameters': {
        **PARAMETERS,
        **search_parameters([0, 1, 2, 3, 6, 7, 5, 4]),
    },
}


def run(ctx, params):
    return run_t2star(ctx, params, auto_cali_golden, params['channels'], params['search_range'])
