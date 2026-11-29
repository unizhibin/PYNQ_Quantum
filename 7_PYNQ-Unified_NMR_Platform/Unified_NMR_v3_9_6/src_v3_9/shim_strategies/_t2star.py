import logging

from .. import shim_algorithms as alg
from ..shim_strategy import TR_PARAMETER, SNR_PARAMETERS, CALIBRATION_PARAMETERS
from ..fid_metrics import LowSnrError


FID_METRICS = {
    't2star': ('T2* Fit', 'T2* (ms)'),
    'fwhm': ('FWHM', 'FWHM (Hz)'),
    'fid_area': ('FID Integrated Area', 'FID Integrated Area (mV·ms)'),
}


def search_parameters(channels):
    return {
        'channels': {'type': 'int_list', 'default': channels, 'min': 0, 'max': 7,
                     'unique': True, 'help': 'Channels to optimize, in search_range order.'},
        'search_range': {'type': 'dac_ranges', 'default': [(alg.DAC_MIN, alg.DAC_MAX)] * len(channels),
                         'unit': 'DAC counts',
                         'help': f'One inclusive integer (low, high) pair per channel ({alg.DAC_MIN}–{alg.DAC_MAX}). '
                                 'Use equal bounds to hold a channel at that code.'},
    }


PARAMETERS = {
    'tr_ms': TR_PARAMETER,
    **SNR_PARAMETERS,
    **CALIBRATION_PARAMETERS,
    'continue': {'type': 'bool', 'default': False,
        'help': 'Start a new run at continue_from in the channel list for its first round only. Keep current DACs; later rounds use the complete list.'},
    'continue_from': {'type': 'int', 'default': 0, 'min': 0, 'max': 7,
        'help': 'Zero-based list position, not a channel ID. Joint strategies optimize the remaining subspace in round 1.'},
    'rounds': {'type': 'int', 'default': 1, 'min': 1, 'max': 100,
               'help': 'Full search rounds using the same sequence. Each starts from the previous round best DACs. '
                       'max_iter applies per round; a T2* target stops all rounds early.'},
    'start_us': {'type': 'float', 'default': 100.0, 'min': 0, 'unit': 'µs',
                 'help': 'Time from the first RX sample. Set after the switching transient and within the FID window.'},
    'target_ms': {'type': 'float', 'default': 0.0, 'min': 0, 'unit': 'ms',
                  'help': 'Early-stop threshold for T2* Fit. Use 0 to disable.'},
    'peak_hz': {'type': 'float', 'default': 0.0, 'min': 0, 'unit': 'Hz',
                'help': 'FWHM reference frequency. Use 0 for automatic peak selection.'},
    'peak_span_hz': {'type': 'float', 'default': 5000.0, 'min': 1, 'unit': 'Hz',
                     'help': 'FWHM search half-width around a nonzero peak_hz.'},
    'max_iter': {'type': 'int', 'default': 10, 'min': 1,
                 'help': 'Maximum search iterations per round (per channel for Golden Section).'},
    'averages': {'type': 'int', 'default': 1, 'min': 1,
                 'help': 'Number of FID scans averaged at each setting.'},
    'settle_s': {'type': 'float', 'default': 2.0, 'min': 0, 'unit': 's',
                 'help': 'Wait time before acquisition after applying a candidate.'},
}


class FidObjective:
    """Keep the optimizer maximizing while reporting the metric in physical units."""

    def __init__(self, ctx, params):
        self.ctx = ctx
        self.params = params
        self.metric = params.get('objective_metric', 't2star')
        self.label = FID_METRICS[self.metric][1]
        self.target = params['target_ms'] if self.metric == 't2star' else 0.0
        self.has_valid_score = False

    def physical(self, score):
        if score <= 0:
            raise ValueError(f'No valid measurement for {self.label}.')
        return 1 / score if self.metric == 'fwhm' else score

    def measure(self, channels):
        try:
            ch0, _, fs = self.ctx.acquire_fid(averages=self.params['averages'])
        except LowSnrError:
            self.ctx.report_measurement(None, channels=channels)
            raise
        start = self.params['start_us']
        try:
            if self.metric == 'fwhm':
                value = alg.measure_fwhm_hz(ch0, fs, start, self.params.get('peak_hz', 0),
                                            self.params.get('peak_span_hz', 5000))
            elif self.metric == 'fid_area':
                value = alg.measure_fid_area(ch0, fs, start)
            else:
                value = alg.measure_t2star_ms(ch0, fs, start)
        except ValueError:
            self.ctx.report_measurement(None, channels=channels)
            if not self.has_valid_score:
                raise
            return -1.0  # Invalid candidates rank below every valid objective score.
        self.has_valid_score = True
        self.ctx.report_measurement(value, channels=channels)
        return 1 / value if self.metric == 'fwhm' else value


def make_t2star_measurement(ctx, params):
    """Provide the existing T2* measurement callback for uploaded strategies."""
    return FidObjective(ctx, {**params, 'objective_metric': 't2star'}).measure


def run_rounds(ctx, params, run_one):
    """Repeat a bounded search from its applied best, without accumulating models.

    Re-measure the starting point every round. Keep one context, stop event,
    acquisition sequence and frequency-calibration session for the whole run.
    """
    rounds = params.get('rounds', 1)
    if type(rounds) is not int or not 1 <= rounds <= 100:
        raise ValueError('rounds must be an integer from 1 to 100.')
    start = params.get('continue_from', 0) if params.get('continue', False) else 0
    if type(start) is not int or not 0 <= start < len(params['channels']):
        raise ValueError('continue_from must be a zero-based position within channels.')
    log = logging.getLogger('autoshim.runner')
    if hasattr(ctx, 'configure_snr'):
        ctx.configure_snr(params)
    for index in range(1, rounds + 1):
        ctx.check_stop()
        if hasattr(ctx, 'begin_round'):
            ctx.begin_round(index, rounds)
        round_params = dict(params)
        if index == 1 and start:
            round_params['channels'] = params['channels'][start:]
            round_params['search_range'] = params['search_range'][start:]
        if 'seed' in round_params:
            round_params['seed'] += index - 1
        log.info('Round %d/%d starting DAC=%s', index, rounds, ctx.read_dac())
        result = run_one(ctx, round_params)
        ctx.check_stop()
        log.info('Round %d/%d complete: score=%s DAC=%s', index, rounds, result, ctx.read_dac())
        if set(params.get('channels', [])) and set(params['channels']) <= getattr(ctx, 'locked_channels', {}).keys():
            log.info('All selected channels are locked after low SNR; remaining rounds skipped.')
            break
        if (params.get('objective_metric', 't2star') == 't2star'
                and params.get('target_ms', 0) and result >= params['target_ms']):
            break
    return result


def run_t2star(ctx, params, optimizer, channels, search_range):
    return run_rounds(ctx, params, lambda active, settings:
                      _run_t2star_round(active, settings, optimizer,
                                        settings.get('channels', channels),
                                        settings.get('search_range', search_range)))


def _run_t2star_round(ctx, params, optimizer, channels, search_range):
    objective = FidObjective(ctx, params)

    def progress(step, total, score):
        ctx.report(step, total, objective.physical(score))

    options = {}
    if optimizer is alg.auto_cali_golden:
        options = dict(locked_channels=getattr(ctx, 'locked_channels', None),
                       on_channel_locked=getattr(ctx, 'lock_channel', None))
    score = optimizer(objective.measure, ctx.set_dac, channels, ctx.read_dac(),
                      search_range, params['max_iter'], objective.target,
                      lambda: ctx.wait(params['settle_s']), progress, **options)
    return objective.physical(score)
