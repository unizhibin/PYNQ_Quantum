"""Main-app reset acknowledgement updates shim state without duplicate writes."""
from types import SimpleNamespace
from unittest.mock import Mock
import pytest


def test_main_reset_syncs_all_eight_acknowledged_commands(monkeypatch):
    from src_v3_9 import app
    panel = app._shim_panel
    old, known = panel._current_dac.copy(), panel._commanded_channels.copy()
    shim_write = Mock()
    report = dict(status='commanded', gradient_zero_commanded=True, shim_zero_commanded=True)
    hw = SimpleNamespace(abort_mapping_zero_outputs=Mock(return_value=report))
    monkeypatch.setattr(app.mri_overlay, 'get_overlay', lambda: hw)
    monkeypatch.setattr(panel, '_shim_dac_set_fn', shim_write)
    try:
        panel._current_dac.update({ch: 100+ch for ch in range(8)})
        text = app._abort_b0_outputs()
        assert panel.get_dac_state()['current_dac'] == {ch:0 for ch in range(8)}
        assert panel.get_dac_state()['known']
        assert 'no physical DAC readback' in text
        shim_write.assert_not_called()
        hw.abort_mapping_zero_outputs.assert_called_once()
    finally:
        panel._current_dac.update(old)
        panel._commanded_channels = known
        for ch in range(8):
            panel._sync_slider(ch)
        panel._update_dac_summary()


def test_partial_reset_updates_successful_shim_group_and_propagates_error(monkeypatch):
    from src_v3_9 import app
    report = dict(status='partial_failure', gradient_zero_commanded=False,
                  shim_zero_commanded=True, errors=['Gradient write failed'])
    error = app.mri_overlay.MappingAbortError(report)
    hw = SimpleNamespace(abort_mapping_zero_outputs=Mock(side_effect=error))
    sync = Mock()
    monkeypatch.setattr(app.mri_overlay, 'get_overlay', lambda: hw)
    monkeypatch.setattr(app._shim_panel, 'sync_commanded_dacs', sync)
    with pytest.raises(app.mri_overlay.MappingAbortError):
        app._abort_b0_outputs()
    sync.assert_called_once_with({ch:0 for ch in range(8)})
