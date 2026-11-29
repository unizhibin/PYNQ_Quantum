# ----------------------------------------------------------------------------------
# Authors: Yitian Chen, Zhibin Zhao, Yichao Peng
# Affiliation: Institut für Intelligente Sensorik und Theoretische Elektrotechnik (IIS), University of Stuttgart, Germany
# v4.1 migration date: 2026.10.02
# Software release: Unified NMR / MRI Control Software v3.9 (PulseGen 4.1)
# ----------------------------------------------------------------------------------

import numpy as np
import matplotlib.pyplot as plt
import json
from .gradient_sequence import (GRADIENT_COLOURS, gradient_preview_data,
                                validate_gradient_updates)



## ---- Address Map ---- ##

C_SEQUENCE_GENERATOR_EN            = 0x00

# configuration (write) registers
# set the number of sections
C_SET_NR_SECTIONS                  = 0x04
# write section selector
C_WRITE_SEL_SECTION                = 0x08
# set section type
C_SET_SECTION_TYPE                 = 0x0C
# set section duration (delay)
C_SET_DELAY                        = 0x10
# set section multiplexer
C_SET_MUX                          = 0x14
# set repetition start pointer
C_SET_START_REPEAT_POINTER         = 0x18
# set repetition end pointer
C_SET_END_REPEAT_POINTER           = 0x1C
# set cycle repetition count
C_SET_CYCLE_REPETITION_NUMBER      = 0x20
# set experiment repetition count
C_SET_EXPERIMENT_REPETITION_NUMBER = 0x24
# channel 0 – set phase
C_SET_PHASE_CH0                    = 0x28
# channel 0 – set frequency
C_SET_FREQUENCY_CH0                = 0x2C
# channel 1 – set phase
C_SET_PHASE_CH1                    = 0x30
# channel 1 – set frequency
C_SET_FREQUENCY_CH1                = 0x34
# DDS reset (active low)
C_SET_RESETN_DDS                   = 0x38

# channel busy flag
C_GET_BUSY                         = 0x3C
# data ready flag
C_GET_DATA_READY                   = 0x40
# number of DDS channels
C_GET_NR_DDS_CH                    = 0x44
# memory depth
C_GET_MEM_DEPTH                    = 0x48
# number of activity
C_GET_NR_ACTIVITY                  = 0x4C

# set LED output
C_SET_LED                         = 0x50
# set gradient X
C_SET_GRADIENT_X                  = 0x54
# set gradient Y
C_SET_GRADIENT_Y                  = 0x58
# set gradient Z
C_SET_GRADIENT_Z                  = 0x5C
# set gradient X reference
C_SET_GRADIENT_X_REF              = 0x60
# set gradient Y reference
C_SET_GRADIENT_Y_REF              = 0x64
# set gradient Z reference
C_SET_GRADIENT_Z_REF              = 0x68
C_COMMIT_SECTION = 0x6C
C_READBACK_SECTION = 0x70
C_READBACK_WORD = 0x74
C_READBACK_DATA = 0x78
C_SET_TRIGGER_MODE = 0x7C

import copy
import math
import threading
import time
import warnings

EXPECTED_NR_ACTIVITY = 15
SECTION_DEPTH = 2048
GRADIENT_MAX = 4095  # Unified_NMR_v2.0: C_GRADIENT_DAC_WIDTH=12
PULSE_CLOCK_MHZ = 100
MIN_SECTION_CLOCKS = 5  # advance -> arm -> issue -> dwell -> capture -> ready
# The custom ASIC divides by two internally (IQ divider); preserve the intentional
# x2 compensation and the established v3.6 calibration constant.
FREQUENCY_WORDS_PER_MHZ = 100 * 171798 * 2
PHASE_WORDS_PER_DEGREE = 2**32 / 360
UINT32_MAX = 2**32 - 1
PROGRAM_LOCK = threading.RLock()
DISABLE_SETTLE_S = 0.0001


def _invalidate_program(ip):
    # Shared by every driver object using this overlay instance. Even a failed
    # partial load must invalidate older objects that otherwise appear reusable.
    ip._nmr_program_token = object()

SECTION_WORDS = (
    'section_type', 'delay', 'mux', 'phase_ch0', 'frequency_ch0',
    'phase_ch1', 'frequency_ch1', 'rstn', 'x_gradient', 'y_gradient',
    'z_gradient', 'x_ref', 'y_ref', 'z_ref', 'trigger_mode',
)
SECTION_WORD_INDEX = {name: i for i, name in enumerate(SECTION_WORDS)}
SECTION_REGISTERS = (
    C_SET_SECTION_TYPE, C_SET_DELAY, C_SET_MUX, C_SET_PHASE_CH0,
    C_SET_FREQUENCY_CH0, C_SET_PHASE_CH1, C_SET_FREQUENCY_CH1,
    C_SET_RESETN_DDS, C_SET_GRADIENT_X, C_SET_GRADIENT_Y, C_SET_GRADIENT_Z,
    C_SET_GRADIENT_X_REF, C_SET_GRADIENT_Y_REF, C_SET_GRADIENT_Z_REF,
    C_SET_TRIGGER_MODE,
)
EXPERIMENT_FIELDS = (
    'nr_sections', 'start_repeat_pointer', 'end_repeat_pointer',
    'cycle_repetition_number', 'experiment_repetition_number',
)
EXPERIMENT_REGISTERS = (
    C_SET_NR_SECTIONS, C_SET_START_REPEAT_POINTER, C_SET_END_REPEAT_POINTER,
    C_SET_CYCLE_REPETITION_NUMBER, C_SET_EXPERIMENT_REPETITION_NUMBER,
)
LEGACY_SECTION_FIELDS = {'gradient_sweep_flag'} | {
    f'{a}_sweep_{suffix}' for a in 'xyz' for suffix in ('offset', 'step_size')
}
LEGACY_EXPERIMENT_FIELDS = {f'gradient_{a}_sweep_step' for a in 'xyz'}


def _number(value, field):
    if isinstance(value, (bool, np.bool_)):
        raise ValueError(f'{field} must be numeric, not boolean.')
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f'{field} must be a finite number.') from exc
    if not math.isfinite(result):
        raise ValueError(f'{field} must be a finite number.')
    return result


def _as_int(value, field_name):
    result = _number(value, field_name)
    if result != math.floor(result):
        raise ValueError(f'{field_name} must be an integer, got {value!r}.')
    return int(result)


def _bounded(value, field, low, high):
    result = _as_int(value, field)
    if not low <= result <= high:
        raise ValueError(f'{field} must be {low}..{high}, got {result}.')
    return result


def _mapping(config):
    if isinstance(config, dict):
        return dict(config)
    rows = list(config)
    result = {str(k): v for k, v in rows}
    if len(rows) != len(result):
        raise ValueError('Duplicate configuration field.')
    return result


def _array_value(config_array, key, default=None):
    return _mapping(config_array).get(key, default)


def section_words(section):
    """Compile one complete section to the exact 15-word RAM layout."""
    s = _mapping(section)
    missing = set(SECTION_WORDS) - {'trigger_mode'} - s.keys()
    unknown = s.keys() - set(SECTION_WORDS) - {'section_id'}
    if missing or unknown:
        raise ValueError(f'Section fields: missing={sorted(missing)}, unknown={sorted(unknown)}.')
    stype = _bounded(s['section_type'], 'section_type', 0, 2)
    delay = _number(s['delay'], 'delay')
    if not 0 <= delay < (UINT32_MAX + 1) / PULSE_CLOCK_MHZ:
        raise ValueError('delay is outside the 32-bit timer range.')
    clocks = int(delay * PULSE_CLOCK_MHZ)
    if not MIN_SECTION_CLOCKS <= clocks <= UINT32_MAX:
        raise ValueError(f'delay must encode {MIN_SECTION_CLOCKS}..{UINT32_MAX} clocks at 100 MHz.')
    words = [stype, clocks, _bounded(s['mux'], 'mux', 0, 1)]
    for ch in (0, 1):
        phase = _number(s[f'phase_ch{ch}'], f'phase_ch{ch}') % 360
        frequency = _number(s[f'frequency_ch{ch}'], f'frequency_ch{ch}')
        if not 0 <= frequency < (UINT32_MAX + 1) / FREQUENCY_WORDS_PER_MHZ:
            raise ValueError(f'frequency_ch{ch} cannot be represented by the configured DDS scaling.')
        word = int(frequency * FREQUENCY_WORDS_PER_MHZ)
        words.extend((int(phase * PHASE_WORDS_PER_DEGREE) & UINT32_MAX, word))
    words.append(_bounded(s['rstn'], 'rstn', 0, 1))
    words.extend(_bounded(s[k], k, 0, GRADIENT_MAX) for k in SECTION_WORDS[8:14])
    words.append(_bounded(s.get('trigger_mode', 0), 'trigger_mode', 0, 3))
    return tuple(words)


def normalize_sequence(data):
    """Validate and copy JSON/dict input; migrate only inactive legacy sweeps."""
    if not isinstance(data, dict) or set(data) != {'ExpConfig', 'SectionConfig'}:
        raise ValueError('Sequence must contain exactly ExpConfig and SectionConfig.')
    d = copy.deepcopy(data)
    e, sections = d['ExpConfig'], d['SectionConfig']
    if not isinstance(e, dict) or not isinstance(sections, dict) or not sections:
        raise ValueError('ExpConfig and nonempty SectionConfig must be objects.')
    legacy = bool(LEGACY_EXPERIMENT_FIELDS & e.keys())
    for name, s in sections.items():
        if not isinstance(s, dict):
            raise ValueError(f'Section {name} must be an object.')
        if _as_int(s.get('gradient_sweep_flag', 0), 'gradient_sweep_flag') != 0:
            raise ValueError(f'{name}: active gradient sweep is unsupported by PulseGen 4.1. '
                             'Expand it to explicit per-section gradient DAC values.')
        legacy |= bool(LEGACY_SECTION_FIELDS & s.keys())
        for key in LEGACY_SECTION_FIELDS:
            s.pop(key, None)
        s.setdefault('trigger_mode', 0)
        s['section_id'] = _bounded(s.get('section_id'), f'{name}.section_id', 0, SECTION_DEPTH - 1)
        section_words(s)
    for key in LEGACY_EXPERIMENT_FIELDS:
        e.pop(key, None)
    if set(e) != set(EXPERIMENT_FIELDS):
        raise ValueError(f'ExpConfig requires exactly {", ".join(EXPERIMENT_FIELDS)}.')
    n = _bounded(e['nr_sections'], 'nr_sections', 1, SECTION_DEPTH)
    ids = sorted(s['section_id'] for s in sections.values())
    if ids != list(range(n)):
        raise ValueError('section_id values must be unique and contiguous from 0 to nr_sections - 1.')
    for key in EXPERIMENT_FIELDS:
        e[key] = _bounded(e[key], key, 0, UINT32_MAX)
    if not 0 <= e['start_repeat_pointer'] <= e['end_repeat_pointer'] < n:
        raise ValueError('Repeat pointers must satisfy 0 <= start <= end < nr_sections.')
    if e['end_repeat_pointer'] == n - 1:
        raise ValueError('PulseGen 4.1 requires a trailing section after the repeat window '
                         'to avoid the RTL end-of-sequence boundary defect.')
    if min(e['cycle_repetition_number'], e['experiment_repetition_number']) < 1:
        raise ValueError('Cycle and experiment repetition counts must be at least 1.')
    d['SectionConfig'] = dict(sorted(sections.items(), key=lambda item: item[1]['section_id']))
    validate_gradient_updates(d)
    if legacy:
        warnings.warn('Removed inactive legacy sweep fields; explicit gradients are unchanged.',
                      UserWarning, stacklevel=2)
    return d


def parse_dict(data):
    d = normalize_sequence(data)
    return (np.array(list(d['ExpConfig'].items()), dtype=object),
            [np.array(list(s.items()), dtype=object) for s in d['SectionConfig'].values()])


def _unique_object(pairs):
    d = {}
    for key, value in pairs:
        if key in d:
            raise ValueError(f'Duplicate JSON key: {key}')
        d[key] = value
    return d


def loads_sequence(text):
    return normalize_sequence(json.loads(text, object_pairs_hook=_unique_object))


def parse_json(json_file):
    with open(json_file, encoding='utf-8') as f:
        return parse_dict(loads_sequence(f.read()))


def validate_hardware(ip):
    if ip is None:
        raise RuntimeError('Pulse generator is not initialized.')
    actual = tuple(int(ip.read(a)) for a in (C_GET_NR_ACTIVITY, C_GET_MEM_DEPTH, C_GET_NR_DDS_CH))
    if actual != (EXPECTED_NR_ACTIVITY, SECTION_DEPTH, 2):
        raise RuntimeError(f'PulseGen 4.1 requires activities/depth/DDS=(15, 2048, 2); got {actual}. '
                           'Load the matching Unified_NMR_v2.0 BIT/HWH pair.')
    return actual


def _disable(ip):
    ip.write(C_SEQUENCE_GENERATOR_EN, 0)
    if int(ip.read(C_SEQUENCE_GENERATOR_EN)) & 1:
        raise RuntimeError('Pulse generator did not disable; section RAM was not written.')
    # v4.1 CU resets its state/counters on the pulse clock, after the AXI write.
    # BUSY is not cleared in the i_en=0 branch and can remain latched after an
    # abort, so polling BUSY here would deadlock. Keep EN low for 100 us before
    # any RAM commit or rising edge; this also drains the output register stages.
    time.sleep(DISABLE_SETTLE_S)
    if int(ip.read(C_SEQUENCE_GENERATOR_EN)) & 1:
        raise RuntimeError('Pulse generator enable changed during disable; refusing to continue.')


def read_section_word(ip, section_id, word):
    sid = _bounded(section_id, 'section_id', 0, SECTION_DEPTH - 1)
    index = SECTION_WORD_INDEX[word] if isinstance(word, str) else _bounded(word, 'word', 0, 14)
    with PROGRAM_LOCK:
        validate_hardware(ip)
        ip.write(C_READBACK_SECTION, sid)
        ip.write(C_READBACK_WORD, index)
        # Ordered MMIO read supplies a bus round trip for the registered RAM output.
        ip.read(C_READBACK_WORD)
        return int(ip.read(C_READBACK_DATA)) & UINT32_MAX


def _write_section(ip, sid, words, verify=True):
    if int(ip.read(C_SEQUENCE_GENERATOR_EN)) & 1:
        raise RuntimeError('Disable the pulse generator before committing section RAM.')
    ip.write(C_WRITE_SEL_SECTION, sid)
    for addr, value in zip(SECTION_REGISTERS, words):
        ip.write(addr, value)
    ip.write(C_COMMIT_SECTION, 1)
    if verify:
        for index, expected in enumerate(words):
            actual = read_section_word(ip, sid, index)
            if actual != expected:
                raise RuntimeError(f'Section {sid}, {SECTION_WORDS[index]} readback mismatch: '
                                   f'expected {expected:#x}, got {actual:#x}. Sequence stays disabled.')


class MRI_Section:
    def __init__(self, ip, SectionConfig):
        self.ip = ip
        self.SectionConfig = SectionConfig
        self.read_SectionConfig()

    def read_SectionConfig(self):
        self.config = _mapping(self.SectionConfig)
        self.section_id = _bounded(self.config.get('section_id'), 'section_id', 0, SECTION_DEPTH - 1)
        self.words = section_words(self.config)
        for key, value in self.config.items():
            setattr(self, key, value)

    def WriteReg(self):
        self.read_SectionConfig()
        with PROGRAM_LOCK:
            validate_hardware(self.ip)
            if int(self.ip.read(C_SEQUENCE_GENERATOR_EN)) & 1:
                raise RuntimeError('Disable the pulse generator before committing section RAM.')
            _invalidate_program(self.ip)
            _disable(self.ip)
            _write_section(self.ip, int(self.section_id), self.words)

    def ReadReg(self):
        self.SectionReadout = np.array([('section_id', self.section_id)] + [
            (name, read_section_word(self.ip, self.section_id, i))
            for i, name in enumerate(SECTION_WORDS)], dtype=object)
        return self.SectionReadout


class MRI_Sequence:
    def __init__(self, ip, ExpConfig, SecList):
        self.ip, self.ExpConfig, self.SecList = ip, ExpConfig, SecList
        self.Sections, self.load_summary = [], {}
        self._validated = self._programmed = False

    @property
    def is_programmed(self):
        return (self._programmed and
                getattr(self.ip, '_nmr_program_token', None) is self._program_token)

    def _compile(self):
        d = normalize_sequence({'ExpConfig': _mapping(self.ExpConfig),
                                'SectionConfig': {str(i): _mapping(s) for i, s in enumerate(self.SecList)}})
        e = d['ExpConfig']
        self.read_ExpConfig()
        records = [(s['section_id'], section_words(s)) for s in d['SectionConfig'].values()]
        return e, records

    def read_ExpConfig(self):
        for k, v in _mapping(self.ExpConfig).items():
            setattr(self, k, v)

    def validate_config(self, *, check_hardware=True):
        e, records = self._compile()
        if check_hardware:
            validate_hardware(self.ip)
        self.load_summary = dict(e, section_ids=[sid for sid, _ in records],
                                 mem_depth=SECTION_DEPTH, nr_activity=EXPECTED_NR_ACTIVITY)
        self._validated = True
        return self.load_summary

    def program(self, *, verify=True):
        # Compile every section before the first hardware write.
        e, records = self._compile()
        with PROGRAM_LOCK:
            validate_hardware(self.ip)
            self._programmed = False
            _invalidate_program(self.ip)
            _disable(self.ip)
            for key, addr in zip(EXPERIMENT_FIELDS, EXPERIMENT_REGISTERS):
                self.ip.write(addr, e[key])
                if int(self.ip.read(addr)) != e[key]:
                    raise RuntimeError(f'Experiment register {key} readback mismatch; sequence stays disabled.')
            for sid, words in records:
                _write_section(self.ip, sid, words, verify=verify)
            self._programmed = True
            self._program_token = self.ip._nmr_program_token
            self._programmed_records = (e, records)
            self.Sections = [MRI_Section(self.ip, s) for s in self.SecList]
            self.load_summary = dict(e, mem_depth=SECTION_DEPTH, nr_activity=EXPECTED_NR_ACTIVITY,
                                     verified=verify, section_ids=[sid for sid, _ in records])
        return self

    def write_ExpConfig(self):
        e, _ = self._compile()
        with PROGRAM_LOCK:
            validate_hardware(self.ip)
            self._programmed = False
            _invalidate_program(self.ip)
            _disable(self.ip)
            for key, addr in zip(EXPERIMENT_FIELDS, EXPERIMENT_REGISTERS):
                self.ip.write(addr, e[key])

    def write_all_Sections(self):
        return self.program()

    def write_one_Section(self, section):
        e, records = self._compile()
        sid = _bounded(section, 'section_id', 0, e['nr_sections'] - 1)
        with PROGRAM_LOCK:
            validate_hardware(self.ip)
            for key, addr in zip(EXPERIMENT_FIELDS, EXPERIMENT_REGISTERS):
                if int(self.ip.read(addr)) != e[key]:
                    raise RuntimeError('Experiment configuration changed; program the full sequence first.')
            _invalidate_program(self.ip)
            _disable(self.ip)
            self._programmed = False
            _write_section(self.ip, sid, dict(records)[sid])
        return MRI_Section(self.ip, next(s for s in self.SecList
                                        if _as_int(_mapping(s)['section_id'], 'section_id') == sid))

    def validate_programmed(self):
        """Check before arming DMA as well as immediately before enabling."""
        if not self.is_programmed or self._compile() != self._programmed_records:
            raise RuntimeError('Program the complete sequence before starting it.')
        validate_hardware(self.ip)
        for key, addr in zip(EXPERIMENT_FIELDS, EXPERIMENT_REGISTERS):
            if int(self.ip.read(addr)) != self._programmed_records[0][key]:
                raise RuntimeError(f'Experiment register {key} changed; program the sequence again.')

    def start_sequence(self):
        with PROGRAM_LOCK:
            self.validate_programmed()
            _disable(self.ip)
            self.ip.write(C_SEQUENCE_GENERATOR_EN, 1)
            if not int(self.ip.read(C_SEQUENCE_GENERATOR_EN)) & 1:
                raise RuntimeError('Pulse generator failed to enable.')

    def stop_sequence(self):
        with PROGRAM_LOCK:
            _disable(self.ip)

    def visualize_sequence(self, *, dpi=150, save_path=None, show=True):
        e, records = self._compile()
        data = np.array([words for _, words in records])
        edges = np.r_[0, np.cumsum(data[:, 1] / PULSE_CLOCK_MHZ)]
        fig, axes = plt.subplots(6, 1, figsize=(16, 9), sharex=True)
        channels = [('TX', data[:, 0] == 0), ('RX', data[:, 0] == 1),
                    ('Normalized G', None), ('MUX', data[:, 2]),
                    ('External trigger', data[:, 14] & 1),
                    ('Modulation trigger', (data[:, 14] >> 1) & 1)]
        sections = [dict(section_id=sid, delay=words[1] / PULSE_CLOCK_MHZ, _delay_clocks=words[1],
                         **{key: words[j] for j, key in enumerate(SECTION_WORDS) if key in
                            ('x_gradient', 'y_gradient', 'z_gradient', 'x_ref', 'y_ref', 'z_ref')})
                    for sid, words in records]
        gradients = gradient_preview_data(sections)
        flagged = False
        for i, (label, values) in enumerate(channels):
            if i == 2:
                for axis, colour in zip('xyz', GRADIENT_COLOURS):
                    trace = gradients[axis]
                    axes[i].plot(trace['x'], trace['y'], color=colour, label=f'G{axis}')
                    if trace['flag_x']:
                        flagged = True
                        axes[i].scatter(trace['flag_x'], trace['flag_y'], color=colour,
                                        marker='^', facecolors='none')
                axes[i].set_ylim(-1.15, 1.15)
                axes[i].set_yticks([-1, 0, 1], ['−1', '0', '+1'])
                axes[i].legend(loc='upper right')
            else:
                axes[i].stairs(values, edges, baseline=None)
            axes[i].set_ylabel(label)
            axes[i].axvspan(edges[e['start_repeat_pointer']], edges[e['end_repeat_pointer'] + 1], alpha=.08)
            axes[i].grid(alpha=.2)
        axes[-1].set_xlabel('Time (µs); one section-table pass, shaded repeat window')
        if flagged:
            axes[2].set_title('△ Display limit: undefined reference or overrange (not valid ±1 data)',
                              fontsize=9, color='#b45309')
        fig.tight_layout()
        if save_path:
            fig.savefig(save_path, dpi=dpi, bbox_inches='tight')
        if show:
            plt.show()
        plt.close(fig)
        return fig
