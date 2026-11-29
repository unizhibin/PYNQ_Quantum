"""Shared explicit-gradient timing and display semantics (no hardware access)."""
from __future__ import annotations

import math

GRADIENT_FIELDS = tuple(f'{axis}_gradient' for axis in 'xyz') + tuple(f'{axis}_ref' for axis in 'xyz')
GRADIENT_UPDATE_MIN_US = 5.0
GRADIENT_COLOURS = ('#2563eb', '#dc2626', '#16a34a')


def gradient_vector(section):
    return tuple(int(section[key]) for key in GRADIENT_FIELDS)


def standard_initial_section(section):
    """Apply the start convention to a generated section, not to user input."""
    section.update(section_type=2, rstn=0, mux=0, trigger_mode=0)
    section.update({key: 0 for key in GRADIENT_FIELDS})
    return section


def validate_gradient_updates(sequence):
    """Require 5 us for changed DAC vectors, including both hardware loop edges.

    Same-vector RF/RX/delay subdivisions may be shorter, provided a >=5 us
    same-vector section follows before changing the vector: every RTL section
    strobes valid, so even an unchanged section can start a new SPI transaction.
    Section durations are
    truncated to 100 MHz clocks just as in the MMIO compiler. We inspect the
    graph of possible predecessor sections without expanding repetition counts.
    Startup DAC contents are unknown, so the first nonzero-ID section is also
    treated as an update. Section 0 remains a recommended convention, not a
    validation requirement; the current RTL does not strobe it on startup.
    """
    sections = sorted(sequence['SectionConfig'].values(), key=lambda s: int(s['section_id']))
    exp = sequence['ExpConfig']
    predecessors = {i: {i - 1} for i in range(1, len(sections))}
    start, end = int(exp['start_repeat_pointer']), int(exp['end_repeat_pointer'])
    cycle_count = int(exp['cycle_repetition_number'])
    experiment_count = int(exp['experiment_repetition_number'])
    if cycle_count > 1:
        predecessors.setdefault(start, set()).add(end)
    if experiment_count > 1:
        predecessors.setdefault(0, set()).add(len(sections) - 1)
    startup_only = experiment_count == 1 and not (cycle_count > 1 and start == 0)
    for i, section in enumerate(sections):
        previous = predecessors.get(i, set())
        changed = i == 1 or any(gradient_vector(sections[p]) != gradient_vector(section) for p in previous)
        if changed and int(float(section['delay']) * 100) < 500:
            raise ValueError(
                f'Section {i}: a gradient DAC update requires at least '
                f'{GRADIENT_UPDATE_MIN_US:g} us before the next section; '
                f"got {section['delay']} us."
            )
        for predecessor in previous:
            if gradient_vector(sections[predecessor]) == gradient_vector(section):
                continue
            if predecessor == 0 and startup_only:
                continue  # section 0's gradient valid is not strobed at first startup
            if int(float(sections[predecessor]['delay']) * 100) < 500:
                raise ValueError(
                    f'Before gradient DAC update at section {i}, predecessor section '
                    f'{predecessor} must last at least {GRADIENT_UPDATE_MIN_US:g} us: '
                    'every section strobes gradient valid. Insert a >=5 us same-gradient '
                    'settle section after a short RF section before changing gradients.'
                )


def normalized_gradient(signal, reference):
    """Return mathematical value, bounded display level, and explicit status.

    Saturation is only a rendering choice. Undefined/overrange values are never
    represented as valid normalized data. Zero signal and reference denotes the
    documented all-zero initialization state and is drawn at zero.
    """
    signal, reference = float(signal), float(reference)
    if not math.isfinite(signal) or not math.isfinite(reference):
        raise ValueError('Gradient signal and reference must be finite.')
    if reference == 0:
        if signal == 0:
            return 0.0, 0.0, 'zero initialization'
        return None, math.copysign(1.0, signal), 'undefined: reference is zero'
    value = (signal - reference) / reference
    if abs(value) > 1:
        return value, max(-1.0, min(1.0, value)), 'overrange: clipped for display'
    return value, value, 'valid'


def gradient_preview_data(sections):
    """Connected step lines in table order, including vertical transitions."""
    ordered = sorted(sections, key=lambda s: int(s['section_id']))
    result = {axis: {'x': [], 'y': [], 'raw': [], 'status': [], 'flag_x': [], 'flag_y': [], 'flag_status': []}
              for axis in 'xyz'}
    time_us = 0.0
    for sec in ordered:
        # Match the programmed duration rather than a potentially fractional clock.
        clocks = sec.get('_delay_clocks')
        if clocks is None:
            clocks = int(float(sec['delay']) * 100)
        end = time_us + int(clocks) / 100
        for axis in 'xyz':
            value, display, status = normalized_gradient(sec[f'{axis}_gradient'], sec[f'{axis}_ref'])
            trace = result[axis]
            trace['x'].extend((time_us, end))
            trace['y'].extend((display, display))
            trace['raw'].append(value)
            trace['status'].extend((status, status))
            if status.startswith(('undefined', 'overrange')):
                trace['flag_x'].append((time_us + end) / 2)
                trace['flag_y'].append(display)
                trace['flag_status'].append(f'Section {sec["section_id"]}: {status}')
        time_us = end
    return result
