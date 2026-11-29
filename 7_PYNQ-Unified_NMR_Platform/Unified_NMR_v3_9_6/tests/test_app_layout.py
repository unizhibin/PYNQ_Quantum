"""Host-only integration checks for the four independent workspaces."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def walk(widget):
    yield widget
    for child in getattr(widget, 'children', ()):
        yield from walk(child)


def test_auto_shim_is_one_top_level_workspace():
    from src_v3_9 import app
    assert [app._main_tab.get_title(i) for i in range(len(app._main_tab.children))] == [
        'Experiment Console', 'MRI Post-processing', 'B0 Mapping', 'Auto-Shim']
    assert [app._console_tabs.get_title(i) for i in range(len(app._console_tabs.children))] == [
        'Hardware', 'Sequence', 'Analysis']
    assert app._main_tab.children[3] is app._shim_panel.widget
    assert app._shim_panel.widget not in tuple(walk(app._experiment_console))
    assert sum(widget is app._shim_panel.widget for widget in walk(app.GUI_total)) == 1
    assert sum(isinstance(value, app.shim_module.ShimPanel)
               for value in vars(app).values()) == 1


def test_tab_switch_preserves_shim_state_and_callbacks():
    from src_v3_9 import app
    panel = app._shim_panel
    original_tab = app._main_tab.selected_index
    original_prompt = panel.parameter_prompt.value
    callbacks = (panel._run_fid, panel._run_experiment, panel._shim_dac_set_fn)
    stop_event, dacs, worker = panel._stop_flag, panel._current_dac, panel._shim_thread
    try:
        panel.parameter_prompt.value = original_prompt + '\n# unsaved user parameter draft'
        for index in (3, 1, 2, 0, 3):
            app._main_tab.selected_index = index
        assert panel.parameter_prompt.value.endswith('# unsaved user parameter draft')
        assert panel is app._shim_panel
        assert panel._stop_flag is stop_event
        assert panel._current_dac is dacs and panel._shim_thread is worker
        assert callbacks == (app._run_fid_for_shim, app._run_experiment_for_shim, app._shim_dac_set)
        assert panel._on_stop_shim in panel.stop_shim_btn._click_handlers.callbacks
        assert panel._on_reset_dac in panel.reset_dac_btn._click_handlers.callbacks
    finally:
        panel.parameter_prompt.value = original_prompt
        app._main_tab.selected_index = original_tab


def test_shim_workspace_can_shrink_and_wrap():
    import ipywidgets as widgets
    from src_v3_9 import app
    panel = app._shim_panel
    assert panel.widget.layout.width == '100%'
    assert panel.widget.layout.min_width == '0'
    assert panel.widget.layout.height in (None, '')  # No former 330px console viewport.
    assert panel.parameter_prompt.layout.width == '100%'
    assert panel._score_fig.layout.autosize and panel._score_fig.layout.width is None
    for widget in walk(panel.widget):
        if isinstance(widget, widgets.HBox):
            assert widget.layout.flex_flow == 'row wrap'
            assert widget.layout.min_width == '0'
    for slider in panel._dac_sliders.values():
        assert slider.layout.width == '100%' and slider.layout.min_width == '0'
    for column in panel.widget.children[0].children[1].children:
        assert column.layout.flex == '1 1 320px'
        assert column.layout.min_width == '0'
