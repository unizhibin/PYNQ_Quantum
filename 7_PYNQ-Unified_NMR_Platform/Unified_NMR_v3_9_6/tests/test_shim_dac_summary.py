"""Reported DACs must match completed software writes, including cancellation."""
import sys
from pathlib import Path
from types import SimpleNamespace
import xml.etree.ElementTree as ET

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src_v3_9.gui_shim_panel import ShimPanel
from src_v3_9.shim_algorithms import SHIM_CHANNEL_NAMES
from src_v3_9.runtime_resources import close_widget_tree


@pytest.fixture
def panel():
    instance = ShimPanel(lambda *args: None, lambda *args: None)
    yield instance
    close_widget_tree(instance.widget)


def rows(panel):
    return ET.fromstring('<div>' + panel._dac_summary.value + '</div>').findall('.//tbody/tr')


def run(panel, function):
    strategy = SimpleNamespace(name='Summary test', selectable_metric=False, run=function)
    panel._shim_thread = object()
    panel._shim_worker(strategy, {'tr_ms': 0}, 'Score')


def test_completed_run_lists_all_integer_dacs_and_names(panel):
    def strategy(context, params):
        for channel in range(8):
            context.set_dac(channel, 100 + channel)
        return 12.5
    run(panel, strategy)
    assert 'Final applied DAC (software commanded; no hardware readback)' in panel._dac_summary.value
    assert len(rows(panel)) == 8
    for channel, row in enumerate(rows(panel)):
        assert row.find('th').text == f'Ch {channel} ({SHIM_CHANNEL_NAMES[channel]})'
        assert [td.text for td in row.findall('td')] == [str(100 + channel), str(100 + channel), 'Commanded']


def test_stop_lists_current_values_without_inventing_best(panel):
    def strategy(context, params):
        context.set_dac(0, 321)
        panel._on_stop_shim(None)
        context.set_dac(0, 999)  # Must be rejected after Stop.
    run(panel, strategy)
    assert panel._current_dac[0] == 321
    assert panel._final_applied_dac is None
    assert 'Stopped: current DAC held' in panel._dac_summary.value
    assert rows(panel)[0].findall('td')[0].text == '321'
    assert all(row.findall('td')[1].text == '—' for row in rows(panel))


def test_zero_updates_all_rows_and_removes_previous_recommendation(panel):
    writes = []
    panel._shim_dac_set_fn = lambda ch, value: writes.append((ch, value))
    panel._final_applied_dac = {channel: 123 for channel in range(8)}
    panel._on_reset_dac(None)
    assert writes == [(channel, 0) for channel in range(8)]
    assert 'Zero: all eight channels commanded to 0' in panel._dac_summary.value
    assert all([td.text for td in row.findall('td')] == ['0', '—', 'Commanded'] for row in rows(panel))


def test_failed_strategy_keeps_last_commanded_value_and_no_recommendation(panel):
    def strategy(context, params):
        context.set_dac(2, 456)
        raise RuntimeError('Synthetic failure')
    run(panel, strategy)
    assert 'Failed: last successful software commands' in panel._dac_summary.value
    assert rows(panel)[2].findall('td')[0].text == '456'
    assert panel._final_applied_dac is None


def test_failed_zero_does_not_claim_failed_channel_is_zero(panel):
    panel._write_dac(3, 789)
    def write(channel, value):
        if channel == 3:
            raise RuntimeError('write failed')
    panel._shim_dac_set_fn = write
    panel._on_reset_dac(None)
    assert 'Zero write failed' in panel._dac_summary.value
    assert rows(panel)[3].findall('td')[0].text == '789'


def test_external_command_sync_updates_sliders_without_writing_again(panel):
    from unittest.mock import Mock
    panel._shim_dac_set_fn = Mock()
    assert not panel.get_dac_state()['known']
    panel.sync_commanded_dacs(dict.fromkeys(range(8), 0))
    panel._shim_dac_set_fn.assert_not_called()
    assert panel.get_dac_state()['known']
    assert panel.get_dac_state()['known_channels'] == list(range(8))
    assert all(slider.value == 0 for slider in panel._dac_sliders.values())
    assert 'externally commanded to 0' in panel._dac_summary.value
