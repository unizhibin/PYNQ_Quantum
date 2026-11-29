"""Versioned strategy entry point, parameter validation and per-run hardware API."""

from ast import literal_eval
from copy import deepcopy
from dataclasses import dataclass
import json
import math
from inspect import Parameter, signature
from numbers import Integral
import sys
from threading import current_thread
from types import ModuleType
from uuid import uuid4

from .shim_algorithms import DAC_MIN, DAC_MAX, SHIM_CHANNEL_NAMES
from .fid_metrics import LowSnrError, evaluate_fid_snr, validate_noise_range


DEFAULT_TR_MS = 1000.0
TR_PARAMETER = {
    'type': 'float', 'default': DEFAULT_TR_MS, 'min': 0, 'unit': 'ms',
    'help': 'Wait after each scan before changing shim DACs or acquiring the next average.',
}
SNR_PARAMETERS = {
    'snr_threshold': {'type': 'float', 'default': 8.0, 'min': 0.1, 'max': 1e12,
                      'help': 'Minimum FID SNR. Golden Section restores the last SNR-valid DAC and locks that channel for all remaining rounds; joint searches stop.'},
    'noise_range_hz': {'type': 'frequency_range', 'default': [150000.0, None], 'unit': 'Hz',
                       'help': 'Actual ADC noise interval [low, high]; null high means Nyquist. Must contain at least 16 FFT bins and exclude the FID peak. No automatic band fallback.'},
}
CALIBRATION_PARAMETERS = {
    'fid_converge_retry_number': {'type': 'int', 'default': 3, 'min': 1, 'max': 100,
        'help': 'Maximum calibration passes per candidate, including the initial pass. Not additional retries. SNR and frequency safety checks remain active.'},
    'calibrate_by_avg': {'type': 'bool', 'default': False,
        'help': 'Use averages independent single-scan frequency estimates per pass and their median to update TX/RX. Scoring still averages waveforms. Every calibration scan must pass quality checks; averages must be 1–128 in this mode.'},
}


class ShimStopped(Exception):
    """The operator stopped this run."""


def _unique_dict(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'Duplicate parameter: {key}')
        result[key] = value
    return result


def _parse_assignments(text):
    if text.lstrip().startswith('{'):
        return json.loads(text, object_pairs_hook=_unique_dict)
    values = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        key, separator, value = line.partition('=')
        if not separator or not key.strip() or not value.strip():
            raise ValueError('Use one name = value per line, or paste a JSON object.')
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            value = value.strip()
            if value.startswith('['):
                try:
                    value = literal_eval(value)
                except (SyntaxError, ValueError):
                    pass
        values.append((key.strip(), value))
    return _unique_dict(values)


PARAMETER_TYPES = {
    'int': int, 'float': float, 'bool': bool, 'str': str,
    'int_list': list, 'dac_ranges': list, 'frequency_range': list,
}


def _validate_value(name, value, spec):
    kind = spec['type']
    low, high = spec.get('min'), spec.get('max')
    if kind == 'float' and type(value) in (int, float):
        value = float(value)
    if type(value) is not PARAMETER_TYPES[kind]:
        raise ValueError(f'{name} must be {kind}.')
    if kind == 'frequency_range':
        return validate_noise_range(value)
    if kind == 'dac_ranges':
        if not value or any(
            not isinstance(pair, (list, tuple)) or len(pair) != 2
            or any(type(limit) is not int for limit in pair)
            or not DAC_MIN <= pair[0] <= pair[1] <= DAC_MAX
            for pair in value
        ):
            raise ValueError(f'{name} must contain integer (low, high) pairs with '
                             f'{DAC_MIN} ≤ low ≤ high ≤ {DAC_MAX}.')
        return [tuple(pair) for pair in value]
    if kind == 'int_list':
        if not value or any(type(item) is not int for item in value):
            raise ValueError(f'{name} must be a nonempty list of integers.')
        if spec.get('unique') and len(set(value)) != len(value):
            raise ValueError(f'{name} must contain distinct values.')
    if kind in ('int', 'float', 'int_list'):
        for number in value if kind == 'int_list' else [value]:
            if kind == 'float' and not math.isfinite(number):
                raise ValueError(f'{name} must be finite.')
            if (low is not None and number < low) or (high is not None and number > high):
                raise ValueError(f'{name} is outside its allowed range [{low}, {high}].')
    return value


@dataclass(frozen=True)
class Strategy:
    name: str
    metric: str
    unit: str
    parameters: dict
    run: object
    parse_prompt: object = None
    selectable_metric: bool = False

    @classmethod
    def from_module(cls, module):
        info = getattr(module, 'STRATEGY', None)
        run = getattr(module, 'run', None)
        parser = getattr(module, 'parse_prompt', None)
        if not isinstance(info, dict) or info.get('api_version') != 1:
            raise ValueError('Declare STRATEGY with api_version = 1.')
        if not callable(run) or (parser is not None and not callable(parser)):
            raise ValueError('Provide run(ctx, params) and optionally parse_prompt(text).')
        name, metric, unit = info.get('name'), info.get('metric', 'Score'), info.get('unit', '')
        if any(not isinstance(label, str) for label in (name, metric, unit)) or not name or not metric:
            raise ValueError('Declare a strategy name and valid metric/unit labels.')
        parameters = deepcopy(info.get('parameters', {}))
        if not isinstance(parameters, dict):
            raise ValueError('STRATEGY.parameters must be a dictionary.')
        parameters.setdefault('tr_ms', TR_PARAMETER.copy())
        for key, spec in {**SNR_PARAMETERS, **CALIBRATION_PARAMETERS}.items():
            parameters.setdefault(key, deepcopy(spec))
        for key, spec in parameters.items():
            if not isinstance(key, str) or not key.isidentifier() or not isinstance(spec, dict):
                raise ValueError('Declare each parameter as a name and a parameter dictionary.')
            kind = spec.get('type')
            if kind not in PARAMETER_TYPES:
                raise ValueError(f'{key} has an unsupported type.')
            low, high = spec.get('min'), spec.get('max')
            for bound in (low, high):
                if bound is not None and (kind not in ('int', 'float', 'int_list')
                                          or type(bound) not in (int, float)
                                          or not math.isfinite(bound)):
                    raise ValueError(f'{key} has an invalid numeric bound.')
            if low is not None and high is not None and low > high:
                raise ValueError(f'{key} has min greater than max.')
            if 'default' in spec:
                _validate_value(key, spec['default'], spec)
        strategy = cls(name, metric, unit, parameters, run, parser,
                       info.get('selectable_metric', False) is True)
        strategy._validate_search_range({key: spec['default'] for key, spec in parameters.items()
                                         if 'default' in spec})
        return strategy

    def _validate_search_range(self, values):
        if values.get('calibrate_by_avg', False) and not 1 <= values.get('averages', 1) <= 128:
            raise ValueError('Median frequency calibration requires averages between 1 and 128.')
        if values.get('continue', False):
            if not 0 <= values.get('continue_from', 0) < len(values.get('channels', [])):
                raise ValueError('continue_from must be a zero-based position within channels.')
        if self.parameters.get('search_range', {}).get('type') == 'dac_ranges':
            if 'channels' not in self.parameters:
                raise ValueError('A DAC search_range requires a channels parameter.')
            if {'search_range', 'channels'} <= values.keys():
                if len(values['search_range']) != len(values['channels']):
                    raise ValueError('search_range must contain one (low, high) pair per channel, in channels order.')

    def default_prompt(self, draft=''):
        values = {name: spec.get('default') for name, spec in self.parameters.items()}
        if draft.strip():
            try:
                parsed = self._parse_prompt(draft)
                if not isinstance(parsed, dict):
                    return draft
                values.update(parsed)
            except Exception:
                return draft  # Keep unfinished edits available for correction.
        if self.parse_prompt is not None:
            return json.dumps(values, ensure_ascii=False, indent=2)
        return '\n'.join(f'{name} = {self.format_value(name, value)}'
                         for name, value in values.items())

    def format_value(self, name, value):
        if (self.parameters.get(name, {}).get('type') == 'dac_ranges'
                and isinstance(value, list) and all(isinstance(pair, (list, tuple)) for pair in value)):
            return repr([tuple(pair) for pair in value])
        return json.dumps(value, ensure_ascii=False)

    def _parse_prompt(self, text):
        if not text.strip():
            return {}
        if self.parse_prompt is None or text.lstrip().startswith('{'):
            return _parse_assignments(text)
        return self.parse_prompt(text)

    def parse_parameters(self, text):
        values = self._parse_prompt(text)
        if not isinstance(values, dict):
            raise ValueError('The parameter prompt must produce a dictionary.')
        unknown = values.keys() - self.parameters.keys()
        if unknown:
            raise ValueError('Unknown parameters: ' + ', '.join(map(str, unknown)))
        result = {}
        for name, spec in self.parameters.items():
            if name in values:
                value = values[name]
                if value is None and 'default' not in spec:
                    raise ValueError(f'Missing required parameter: {name}')
            elif 'default' in spec:
                value = deepcopy(spec['default'])
            else:
                raise ValueError(f'Missing required parameter: {name}')
            result[name] = _validate_value(name, value, spec)
        self._validate_search_range(result)
        return result

    @property
    def metric_label(self):
        return f'{self.metric} ({self.unit})' if self.unit else self.metric


def load_strategy(filename, source):
    if not filename.lower().endswith('.py'):
        raise ValueError('Select a Python strategy file (.py).')
    module = ModuleType(f'_autoshim_{uuid4().hex}')
    module.__file__ = filename
    sys.modules[module.__name__] = module
    try:
        exec(compile(source, filename, 'exec'), vars(module))
        return Strategy.from_module(module)
    except BaseException:
        del sys.modules[module.__name__]
        raise


class ShimContext:
    """Access the experiment and DACs for the lifetime of one strategy run."""

    def __init__(self, stop_event, read_dac, write_dac, acquire, acquire_fid, progress,
                 measurement=None, *, tr_ms=DEFAULT_TR_MS, channel_lock=None):
        self._stop_event = stop_event
        self._read = read_dac
        self._write = write_dac
        self._acquire = acquire
        self._acquire_fid = acquire_fid
        self._progress = progress
        self._measurement = measurement
        self._tr_ms = tr_ms
        self._owner = current_thread()
        self._active = True
        self.round_index = 1
        self.round_count = 1
        self.locked_channels = {}
        self._channel_lock = channel_lock
        self._snr_settings = None

    def configure_snr(self, params):
        self._snr_settings = dict(start_us=params.get('start_us', 100),
            snr_threshold=params.get('snr_threshold', 8.0),
            noise_range_hz=params.get('noise_range_hz', [150000.0, None]))

    def lock_channel(self, channel, value, reason):
        self.check_stop()
        self.locked_channels[channel] = value
        if self._channel_lock is not None:
            self._channel_lock(channel, value, str(reason))

    def begin_round(self, index, total):
        """Identify a strategy round without resetting DACs or the experiment."""
        self.check_stop()
        if type(index) is not int or type(total) is not int or not 1 <= index <= total <= 100:
            raise ValueError('Round progress requires integers 1 ≤ index ≤ total ≤ 100.')
        self.round_index, self.round_count = index, total

    def _close(self):
        self._active = False

    def check_stop(self):
        if not self._active or current_thread() is not self._owner:
            raise RuntimeError('Use the shim context only from the active strategy run.')
        if self._stop_event.is_set():
            raise ShimStopped

    def read_dac(self):
        self.check_stop()
        return self._read()

    def set_dac(self, channel, value):
        self.check_stop()
        if isinstance(channel, bool) or not isinstance(channel, Integral) or channel not in SHIM_CHANNEL_NAMES:
            raise ValueError('Shim channel must be an integer from 0 to 7.')
        if isinstance(value, bool) or not isinstance(value, Integral) or not DAC_MIN <= value <= DAC_MAX:
            raise ValueError(f'Shim DAC must be an integer in [{DAC_MIN}, {DAC_MAX}].')
        if channel in self.locked_channels and value != self.locked_channels[channel]:
            raise RuntimeError(f'Ch {channel} is locked after low SNR at DAC {self.locked_channels[channel]}.')
        self._write(int(channel), int(value))

    def wait(self, seconds):
        self.check_stop()
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError('Wait time must be finite and nonnegative.')
        if self._stop_event.wait(seconds):
            raise ShimStopped

    def acquire_fid(self, *, averages=1, tr_ms=None):
        """Acquire the loaded single-window sequence. Return (ch0, ch1, fs_hz)."""
        data = self._measure(self._acquire_fid, averages, tr_ms=tr_ms)
        if self._snr_settings is not None:
            evaluate_fid_snr(data[0], data[2], **self._snr_settings)
        return data

    def run_experiment(self, sequence=None, *, averages=1, tr_ms=None):
        """Acquire a sequence dictionary or the currently loaded sequence."""
        if self._acquire is None:
            raise RuntimeError('General sequence acquisition is unavailable.')
        return self._measure(self._acquire, averages, sequence, tr_ms=tr_ms)

    def _measure(self, callback, averages, *args, tr_ms):
        self.check_stop()
        if type(averages) is not int or averages < 1:
            raise ValueError('Averages must be a positive integer.')
        tr_ms = self._tr_ms if tr_ms is None else tr_ms
        if not math.isfinite(tr_ms) or tr_ms < 0:
            raise ValueError('TR must be finite and nonnegative.')
        try:
            parameters = signature(callback).parameters
        except (TypeError, ValueError):
            parameters = {}
        supports_tr = ('tr_ms' in parameters
                       or any(p.kind is Parameter.VAR_KEYWORD for p in parameters.values()))
        kwargs = {'tr_ms': tr_ms} if supports_tr else {}
        try:
            result = callback(averages, self._stop_event, *args, **kwargs)
        except LowSnrError:
            self.check_stop()
            if tr_ms:
                self.wait(tr_ms / 1000)
            raise
        self.check_stop()
        if tr_ms:
            self.wait(tr_ms / 1000)
        return result

    def report(self, step, total, score):
        self.check_stop()
        if not 0 <= step <= total or total <= 0 or not math.isfinite(score):
            raise ValueError('Progress requires 0 ≤ step ≤ total and a finite score.')
        self._progress(step, total, float(score))

    def report_measurement(self, score, *, channels):
        """Plot one measured candidate. Use None when the fit has no valid score."""
        self.check_stop()
        channels = tuple(channels)
        if (not channels or len(set(channels)) != len(channels)
                or any(ch not in SHIM_CHANNEL_NAMES for ch in channels)):
            raise ValueError('Measurement channels must be distinct shim channels (0–7).')
        if score is not None and not math.isfinite(score):
            raise ValueError('Measurement score must be finite or None.')
        if self._measurement is not None:
            self._measurement(None if score is None else float(score), channels, self._read())
