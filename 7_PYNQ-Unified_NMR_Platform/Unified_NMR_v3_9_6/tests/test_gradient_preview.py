"""Offline gradient contract tests, with physical polarity and update boundaries."""
from copy import deepcopy
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src_v3_9 import fpga_mri, gui_sequence_panel
from src_v3_9.gradient_sequence import (gradient_preview_data, normalized_gradient,
                                       standard_initial_section, validate_gradient_updates)


def fixture():
    sections = {}
    for i in range(5):
        sections[f's{i}'] = gui_sequence_panel._section(
            i, 2, 10, 5, 5, gx=1000, gy=1000, gz=1000, gxr=1000, gyr=1000, gzr=1000)
    standard_initial_section(sections['s0'])
    return {'ExpConfig': dict(nr_sections=5, start_repeat_pointer=1, end_repeat_pointer=3,
                              cycle_repetition_number=1, experiment_repetition_number=1),
            'SectionConfig': sections}


def test_physical_sign_reference_swing_and_zero_initialization():
    assert normalized_gradient(0, 1000) == (-1, -1, 'valid')
    assert normalized_gradient(1000, 1000) == (0, 0, 'valid')
    assert normalized_gradient(2000, 1000) == (1, 1, 'valid')
    assert normalized_gradient(1500, 1000)[0] == .5
    assert normalized_gradient(0, 0) == (0, 0, 'zero initialization')
    raw, visible, status = normalized_gradient(500, 0)
    assert raw is None and visible == 1 and status.startswith('undefined')
    raw, visible, status = normalized_gradient(3000, 1000)
    assert raw == 2 and visible == 1 and status.startswith('overrange')


def test_connected_vertical_transitions_and_no_raw_dac_hover():
    seq = fixture()
    seq['SectionConfig']['s2']['x_gradient'] = 0
    seq['SectionConfig']['s3']['x_gradient'] = 2000
    data = gradient_preview_data(seq['SectionConfig'].values())['x']
    # A physical step from -1 to +1 must be a vertical segment, not a gap/ramp.
    assert data['x'][5] == data['x'][6] == 30
    assert (data['y'][5], data['y'][6]) == (-1, 1)
    assert np.isfinite(data['y']).all()
    figure = gui_sequence_panel.build_timeline_figure(seq)
    gradient_traces = [t for t in figure.data if t.name in ('Gx', 'Gy', 'Gz')]
    assert len(gradient_traces) == 3
    assert len({t.line.color for t in gradient_traces}) == 3
    assert all(t.yaxis == 'y2' for t in gradient_traces)
    assert all('Gradients:' not in (t.hovertemplate or '') for t in figure.data)


def test_display_limit_is_explicit_and_never_breaks_the_trace():
    seq = fixture()
    seq['SectionConfig']['s2'].update(x_gradient=500, x_ref=0)
    seq['SectionConfig']['s3'].update(y_gradient=3000, y_ref=1000)
    figure = gui_sequence_panel.build_timeline_figure(seq)
    assert any('undefined' in a.text for a in figure.layout.annotations)
    markers = [t for t in figure.data if t.mode == 'markers']
    assert len(markers) == 2
    assert all(np.isfinite(t.y).all() for t in figure.data)


def test_five_microseconds_applies_to_updates_not_static_rf_sections():
    seq = fixture()
    seq['SectionConfig']['s2'].update(section_type=0, delay=.05)
    fpga_mri.normalize_sequence(seq)  # same DAC vector can subdivide RF timing
    seq['SectionConfig']['s2']['x_gradient'] = 1001
    with pytest.raises(ValueError, match='gradient DAC update'):
        fpga_mri.normalize_sequence(seq)
    seq['SectionConfig']['s2']['delay'] = 4.999
    with pytest.raises(ValueError, match='gradient DAC update'):
        fpga_mri.normalize_sequence(seq)
    seq['SectionConfig']['s2']['delay'] = 5
    fpga_mri.normalize_sequence(seq)


def test_reference_only_update_and_repeat_edges_are_checked():
    seq = fixture()
    seq['SectionConfig']['s3'].update(x_ref=999, delay=4)
    with pytest.raises(ValueError, match='Section 3'):
        validate_gradient_updates(seq)
    seq = fixture()
    seq['ExpConfig'].update(start_repeat_pointer=2, cycle_repetition_number=2)
    seq['SectionConfig']['s2']['delay'] = .05
    seq['SectionConfig']['s3']['x_gradient'] = 1500
    with pytest.raises(ValueError, match='Section 2'):
        validate_gradient_updates(seq)  # s3 -> s2 changes, even though s1 -> s2 does not
    seq = fixture()
    seq['ExpConfig']['experiment_repetition_number'] = 2
    seq['SectionConfig']['s0']['delay'] = 1
    with pytest.raises(ValueError, match='Section 0'):
        validate_gradient_updates(seq)


def test_zero_start_loop_and_both_predecessors_are_checked_without_expansion():
    seq = fixture()
    seq['ExpConfig'].update(start_repeat_pointer=0, cycle_repetition_number=2**31,
                           experiment_repetition_number=2**31)
    seq['SectionConfig']['s0']['delay'] = 4.99
    with pytest.raises(ValueError, match='Section 0'):
        validate_gradient_updates(seq)
    seq['SectionConfig']['s0']['delay'] = 5
    validate_gradient_updates(seq)
    seq = fixture()
    seq['ExpConfig'].update(start_repeat_pointer=2, cycle_repetition_number=2)
    seq['SectionConfig']['s2'].update(delay=.05, x_gradient=1000)
    seq['SectionConfig']['s1']['x_gradient'] = 2000
    # The loop predecessor matches, but the initial linear predecessor does not.
    with pytest.raises(ValueError, match='Section 2'):
        validate_gradient_updates(seq)


def test_short_static_rf_needs_a_full_same_gradient_guard_before_next_update():
    seq = fixture()
    seq['SectionConfig']['s2'].update(section_type=0, delay=1)
    seq['SectionConfig']['s3']['x_gradient'] = 1500
    with pytest.raises(ValueError, match='predecessor section 2'):
        validate_gradient_updates(seq)
    # A neutral/same-vector settle section after the short RF makes the next
    # changed vector arrive after the full 5 us update contract.
    seq['SectionConfig']['s3'].update(x_gradient=1000, delay=5)
    seq['SectionConfig']['s4']['x_gradient'] = 1500
    validate_gradient_updates(seq)


def test_repeat_predecessors_and_startup_only_exception():
    seq = fixture()
    seq['SectionConfig']['s0']['delay'] = 1
    validate_gradient_updates(seq)  # first-start section 0 emits no gradient valid
    seq['ExpConfig'].update(start_repeat_pointer=0, cycle_repetition_number=2)
    # Match the preceding end value to zero so only the outgoing edge 0->1 fails.
    standard_initial_section(seq['SectionConfig']['s3'])
    with pytest.raises(ValueError, match='predecessor section 0'):
        validate_gradient_updates(seq)
    seq = fixture()
    seq['ExpConfig'].update(start_repeat_pointer=2, cycle_repetition_number=2)
    seq['SectionConfig']['s2']['x_gradient'] = 1500
    seq['SectionConfig']['s3'].update(x_gradient=1500, delay=1)
    seq['SectionConfig']['s4']['x_gradient'] = 1500
    # Loop target differs from the predecessor only on return to s1 in this plan.
    seq['ExpConfig']['start_repeat_pointer'] = 1
    with pytest.raises(ValueError, match='predecessor section 3'):
        validate_gradient_updates(seq)


def test_initial_section_is_a_generator_convention_not_a_hard_validation():
    for seq in (gui_sequence_panel.build_fid_json(90, 15, 40000, 5),
                gui_sequence_panel.build_cpmg_json(4, 2000, 90, 180, 500, 5)):
        first = next(s for s in seq['SectionConfig'].values() if s['section_id'] == 0)
        assert first['section_type'] == 2 and first['rstn'] == 0
        assert all(first[k] == 0 for k in ('x_gradient', 'y_gradient', 'z_gradient', 'x_ref', 'y_ref', 'z_ref'))
    seq = fixture()
    seq['SectionConfig']['s0'].update(section_type=0, rstn=1, x_gradient=100)
    normalized = fpga_mri.normalize_sequence(seq)
    assert normalized['SectionConfig']['s0']['section_type'] == 0


def test_short_cpmg_rf_has_separate_reference_setup_without_lengthening_rf():
    seq = gui_sequence_panel.build_cpmg_json(4, 2000, 1, 2, 500, 5)
    fpga_mri.normalize_sequence(seq)
    sections = list(seq['SectionConfig'].values())
    assert sections[1]['section_type'] == 2 and sections[1]['delay'] == 5
    rf = [s for s in sections if s['section_type'] == 0]
    assert [s['delay'] for s in rf] == [1, 2]


def test_matplotlib_and_plotly_use_the_same_three_axis_normalization():
    seq = fixture()
    seq['SectionConfig']['s2'].update(x_gradient=0, y_gradient=1500, z_gradient=2000)
    expected = gradient_preview_data(seq['SectionConfig'].values())
    e, s = fpga_mri.parse_dict(seq)
    fig = fpga_mri.MRI_Sequence(None, e, s).visualize_sequence(show=False)
    assert len(fig.axes) == 6
    for line, axis in zip(fig.axes[2].lines, 'xyz'):
        np.testing.assert_array_equal(line.get_ydata(), expected[axis]['y'])


def test_compiled_preview_never_truncates_clock_counts_a_second_time():
    seq = fixture()
    seq['SectionConfig']['s2']['delay'] = 1.15  # same gradients; sub-5 us subdivision is legal
    e, s = fpga_mri.parse_dict(seq)
    driver = fpga_mri.MRI_Sequence(None, e, s)
    _, records = driver._compile()
    expected_end = sum(words[1] for _, words in records) / 100
    fig = driver.visualize_sequence(show=False)
    assert fig.axes[2].lines[0].get_xdata()[-1] == pytest.approx(expected_end)
