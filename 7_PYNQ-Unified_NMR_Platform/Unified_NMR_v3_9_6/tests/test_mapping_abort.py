"""Explicit B0 reset is distinct from ordinary acquisition/Auto-Shim Stop."""
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import threading
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src_v3_9 import mri_overlay


def setup_hardware(monkeypatch):
    actions = []
    hw = mri_overlay.MRIOverlay()
    hw._initialized = True
    hw.ol = object()
    hw.pulse_gen = SimpleNamespace(write=lambda addr, value: actions.append(('PG', addr, value)), read=lambda addr: 0)
    hw.osci = SimpleNamespace(write=lambda addr, value: actions.append(('RX', addr, value)))
    hw.da4 = SimpleNamespace(write=lambda addr, value: actions.append(('gradient', addr, value)))
    hw.shim_ip = SimpleNamespace(write=Mock(side_effect=lambda addr, value: actions.append(('shim', addr, value))))
    monkeypatch.setattr(hw, '_halt_dma', lambda: actions.append(('DMA', 'halt')))
    monkeypatch.setattr(mri_overlay.time, 'sleep', lambda seconds: actions.append(('wait', seconds)))
    return hw, actions


def test_local_abort_is_explicitly_simulated():
    result = mri_overlay.MRIOverlay().abort_mapping_zero_outputs()
    assert result['status'] == 'simulated'
    assert not result['gradient_zero_commanded'] and not result['hardware_readback']
    assert not result['shim_zero_commanded']


def test_abort_stops_engines_and_drives_manual_gradient_broadcast(monkeypatch):
    hw, actions = setup_hardware(monkeypatch)
    result = hw.abort_mapping_zero_outputs()
    assert result['status'] == 'commanded'
    assert result['gradient_zero_commanded'] and not result['hardware_readback']
    assert result['shim_zero_commanded']
    gradient = [action for action in actions if action[0] == 'gradient']
    assert gradient == [('gradient', 16, 0), ('gradient', 4, 3),
                        ('gradient', 8, 15), ('gradient', 12, 0),
                        ('gradient', 20, 0), ('gradient', 0, 1)]
    assert actions[0] == ('PG', 0, 0)
    assert actions.index(('DMA', 'halt')) < actions.index(gradient[0])
    assert sum(action == ('wait', 5e-6) for action in actions) == 4
    assert hw._gradient_stream_suspended
    assert [action for action in actions if action[0] == 'shim'] == [
        ('shim', 4, 3), ('shim', 8, 15), ('shim', 12, 0), ('shim', 16, 0), ('shim', 0, 1)]


def test_dma_halt_failure_still_attempts_gradient_zero_and_keeps_buffer(monkeypatch):
    hw, actions = setup_hardware(monkeypatch)
    buf = SimpleNamespace(freebuffer=Mock())
    hw.output_buffer_0 = buf
    monkeypatch.setattr(hw, '_halt_dma', Mock(side_effect=TimeoutError('halt timeout')))
    with pytest.raises(mri_overlay.MappingAbortError) as raised:
        hw.abort_mapping_zero_outputs()
    result = raised.value.result
    assert result['status'] == 'partial_failure' and result['gradient_zero_commanded']
    assert any('Halt DMA' in error for error in result['errors'])
    assert ('gradient', 0, 1) in actions
    assert hw.output_buffer_0 is buf
    buf.freebuffer.assert_not_called()
    assert result['shim_zero_commanded']


def test_failed_gradient_write_is_reported_not_assumed_zero(monkeypatch):
    hw, _ = setup_hardware(monkeypatch)
    hw.da4.write = Mock(side_effect=RuntimeError('AXI write error'))
    with pytest.raises(mri_overlay.MappingAbortError) as raised:
        hw.abort_mapping_zero_outputs()
    result = raised.value.result
    assert result['status'] == 'partial_failure'
    assert not result['gradient_zero_commanded']
    assert any('Command gradient zero' in error for error in result['errors'])
    assert result['shim_zero_commanded']


def test_both_failed_output_groups_are_attempted_and_reported(monkeypatch):
    hw, _ = setup_hardware(monkeypatch)
    hw.da4.write = Mock(side_effect=RuntimeError('gradient write failed'))
    hw.shim_ip.write = Mock(side_effect=RuntimeError('shim write failed'))
    with pytest.raises(mri_overlay.MappingAbortError) as raised:
        hw.abort_mapping_zero_outputs()
    result = raised.value.result
    assert not result['gradient_zero_commanded'] and not result['shim_zero_commanded']
    assert len(result['errors']) == 2
    hw.da4.write.assert_called()
    hw.shim_ip.write.assert_called()


def test_ordinary_acquisition_cancellation_does_not_zero_dacs(monkeypatch):
    hw, actions = setup_hardware(monkeypatch)
    stop = threading.Event()
    stop.set()
    with pytest.raises(mri_overlay.AcquisitionCancelled):
        hw.acquire(object(), 1, 10, stop_flag=stop)
    assert actions == []
