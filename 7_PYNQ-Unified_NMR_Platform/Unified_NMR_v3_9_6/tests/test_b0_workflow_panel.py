"""Folder/map review workflow, real checkpoint files and simulated acquisitions."""
from collections import deque
from copy import deepcopy
import gc
import json
from pathlib import Path
import sys
import threading
import weakref

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src_v3_9 import gui_b0_workflow_panel as gui
from src_v3_9 import b0_mapping as engine
from src_v3_9.b0_workspace import MappingWorkspace
from src_v3_9.gui_b0_mapping_panel import format_parameter_prompt
from src_v3_9.runtime_resources import active_task


class QueueLoop:
    def __init__(self):
        self.callbacks = deque()

    def add_callback(self, callback):
        self.callbacks.append(callback)

    def flush(self):
        while self.callbacks:
            self.callbacks.popleft()()


@pytest.fixture
def make_panel(tmp_path):
    panels = []
    def create(**kwargs):
        p = dict(engine.DEFAULT_PARAMS, matrix_x=8, matrix_y=8, subvoxel_factor=2,
                 demo_noise=0, demo_mixed_rms_ppm=0)
        panel = gui.B0MappingPanel(**kwargs)
        panels.append(panel)
        panel._io_loop = QueueLoop()
        panel.parameter_prompt.value = format_parameter_prompt(p)
        panel.folder_path.value = str(tmp_path/f'folder_{len(panels)}')
        panel.create_folder_btn.click()
        assert panel.last_error is None, panel.last_error
        assert panel.workspace is not None
        return panel
    yield create
    for panel in panels:
        if panel._thread is not None and panel._thread.is_alive():
            panel._stop_event.set()
            panel._thread.join(10)
        panel._io_loop.flush()
        panel.close()
    assert active_task() is None


@pytest.fixture
def acquisitions(monkeypatch):
    calls = []
    def acquire(sequence, params, *, cancel=None, progress=None):
        assert active_task() == 'B0 folder measurement'
        engine._check_cancel(cancel)
        calls.append(deepcopy(sequence))
        windows = sum(s['section_type']==1 for s in sequence['SectionConfig'].values())
        return dict(samples=np.ones((windows, params['matrix_x']), complex), data_source='simulation')
    monkeypatch.setattr(gui, 'simulate_scan', acquire)
    return calls


def finish(panel, *, flush=True):
    thread = panel._thread
    assert thread is not None
    thread.join(20)
    assert not thread.is_alive()
    assert active_task() is None
    if flush:
        panel._io_loop.flush()


def completed(path):
    ws = MappingWorkspace.load(path)
    return sum(e['status']=='completed' for e in ws.entries)


def test_every_run_acquires_whole_folder_and_replaces_records(make_panel, acquisitions):
    panel = make_panel()
    panel.map_btn.click()
    finish(panel)
    old_records = [e['record_file'] for e in panel.workspace.entries]
    assert len(acquisitions) == 16
    assert panel.result is not None
    assert 'Complete.' in panel.status.value
    assert panel.result_box.layout.display == ''
    assert np.isfinite(panel.acquired_figure.data[0].z).all()
    panel.map_btn.click()
    finish(panel)
    assert len(acquisitions) == 32
    assert all(e['record_file'] != old for e, old in zip(panel.workspace.entries, old_records))
    assert all((panel.workspace.directory/old).exists() for old in old_records)
    summary = json.loads((panel.workspace.directory/'map_summary.json').read_text())
    assert summary['complete'] is True
    assert not hasattr(panel, 'next_btn') and not hasattr(panel, 'run_all_btn')
    assert panel.settings_box.selected_index is None
    assert panel.scan_inspector.selected_index is None
    assert len(panel.primary_map.data) == 1
    assert 'Simulation' in panel.result_summary.value
    diagnostic = dict(panel.result, metrics=dict(panel.result['metrics'], quantitative_valid=False),
                      truth_hz=np.full_like(panel.result['field_hz'], 123456.))
    panel._render_result(diagnostic)
    assert 'Not a quantitative' in panel.result_summary.value
    assert 'Spatial SD' not in panel.result_summary.value
    np.testing.assert_equal(panel.primary_map.data[0].z, diagnostic['field_hz'])


def test_stop_zeros_inside_lease_and_next_run_starts_over(make_panel, monkeypatch, acquisitions):
    entered = threading.Event()
    events = []
    real_mock = gui.simulate_scan
    count = [0]
    def acquire(sequence, params, *, cancel=None):
        count[0] += 1
        if count[0] == 2:
            entered.set()
            assert cancel.wait(10)
            events.append('scan_cancelled')
            raise engine.MappingCancelled()
        return real_mock(sequence, params, cancel=cancel)
    def zero():
        assert active_task() == 'B0 folder measurement'
        events.append('zero')
        return 'Verified callback: gradient sig/ref zero commands completed.'
    panel = make_panel(stop_reset_callback=zero)
    monkeypatch.setattr(gui, 'simulate_scan', acquire)
    panel.map_btn.click()
    assert entered.wait(10)
    panel.abort_btn.click()
    finish(panel)
    assert events == ['scan_cancelled', 'zero']
    assert completed(panel.workspace.directory) == 1
    assert panel.result is None
    assert 'first file' in panel.status.value
    assert json.loads((panel.workspace.directory/'map_summary.json').read_text())['complete'] is False
    monkeypatch.setattr(gui, 'simulate_scan', real_mock)
    panel.map_btn.click()
    finish(panel)
    assert completed(panel.workspace.directory) == 16
    assert len(acquisitions) == 17


def test_reset_failure_is_error_and_never_claims_zero(make_panel, monkeypatch):
    entered = threading.Event()
    def acquire(sequence, params, *, cancel=None):
        entered.set()
        assert cancel.wait(10)
        raise engine.MappingCancelled()
    def fail_zero():
        assert active_task() == 'B0 folder measurement'
        raise RuntimeError('Gradient zero write failed')
    monkeypatch.setattr(gui, 'simulate_scan', acquire)
    panel = make_panel(stop_reset_callback=fail_zero)
    panel.map_btn.click()
    assert entered.wait(10)
    panel.abort_btn.click()
    finish(panel)
    assert 'Gradient zero write failed' in panel.last_error
    assert panel.result is None
    assert completed(panel.workspace.directory) == 0
    assert panel.progress.bar_style == 'danger'


def test_overwrite_file_is_used_in_next_full_folder_run(make_panel, acquisitions):
    panel = make_panel()
    panel.map_btn.click()
    finish(panel)
    panel.preview_selector.value = 3
    seq = json.loads(panel.sequence_editor.value)
    seq['SectionConfig']['TRRecovery']['delay'] += 100
    panel.sequence_editor.value = json.dumps(seq)
    panel.save_sequence_btn.click()
    assert panel.last_error is None
    assert completed(panel.workspace.directory) == 15
    assert panel.workspace.next_pending() == 3
    assert list((panel.workspace.directory/'history').glob('*.json'))
    panel.map_btn.click()
    finish(panel)
    assert len(acquisitions) == 32
    assert acquisitions[19] == seq
    assert completed(panel.workspace.directory) == 16
    assert panel.result is not None


def test_parameter_changes_create_new_folder_without_modifying_loaded_files(make_panel, acquisitions, tmp_path):
    panel = make_panel()
    original_path = panel.workspace.directory
    original = panel.workspace.read_sequence(0)
    params = dict(panel.workspace.params, te1_ms=1.75)
    panel.parameter_prompt.value = format_parameter_prompt(params)
    panel.map_btn.click()
    assert 'new folder' in panel.last_error
    assert not acquisitions
    panel.folder_path.value = str(tmp_path/'adjusted')
    panel.create_folder_btn.click()
    assert panel.workspace.params['te1_ms'] == 1.75
    assert MappingWorkspace.load(original_path).read_sequence(0) == original
    panel.map_btn.click()
    finish(panel)
    assert len(acquisitions) == 16
    assert panel.result is not None


def test_reopen_folder_reacquires_all_files(make_panel, acquisitions):
    first = make_panel()
    first.map_btn.click()
    finish(first)
    second = make_panel()
    second.folder_path.value = str(first.workspace.directory)
    second.load_folder_btn.click()
    assert completed(second.workspace.directory) == 16
    second.map_btn.click()
    finish(second)
    assert len(acquisitions) == 32
    assert second.result is not None


def test_loading_another_folder_clears_previous_map(make_panel, acquisitions):
    panel = make_panel()
    other = make_panel()
    panel.map_btn.click()
    finish(panel)
    assert panel.result is not None
    panel.folder_path.value = str(other.workspace.directory)
    panel.load_folder_btn.click()
    assert panel.result is None
    assert panel.result_box.layout.display == 'none'
    assert not np.any(np.isfinite(np.asarray(panel.map_figure.data[0].z, dtype=float)))


def test_interrupt_pending_ui_completion_still_zeroes_and_discards_result(make_panel, acquisitions):
    zeros = []
    def zero():
        assert active_task() is not None
        zeros.append(True)
        return 'Gradient sig/ref zero commands completed.'
    panel = make_panel(stop_reset_callback=zero)
    panel.map_btn.click()
    finish(panel, flush=False)
    assert panel._folder_terminal is not None
    panel.abort_btn.click()
    panel._io_loop.flush()
    assert zeros == [True]
    assert panel.result is None
    assert 'zero' in panel.status.value.lower()
    assert json.loads((panel.workspace.directory/'map_summary.json').read_text())['complete'] is False


def test_close_releases_queued_result_without_draining_loop(make_panel, acquisitions):
    panel = make_panel()
    panel.map_btn.click()
    finish(panel, flush=False)
    assert panel._folder_terminal is not None
    reference = weakref.ref(panel._folder_terminal[1]['field_hz'])
    panel.close()
    gc.collect()
    assert reference() is None
    assert panel._closed
    assert panel.map_figure.comm is None
    panel._io_loop.flush()
    assert panel.result is None


def test_thread_start_failure_releases_lease_and_restores_controls(make_panel, acquisitions, monkeypatch):
    panel = make_panel()
    monkeypatch.setattr(threading.Thread, 'start', lambda _: (_ for _ in ()).throw(RuntimeError('start failed')))
    panel.map_btn.click()
    assert active_task() is None
    assert 'start failed' in panel.last_error
    assert not panel.map_btn.disabled
    assert not panel._workflow_active


def test_changed_folder_path_requires_explicit_load(make_panel, acquisitions):
    panel, other = make_panel(), make_panel()
    old = panel.workspace.directory
    panel.folder_path.value = str(other.workspace.directory)
    panel.map_btn.click()
    assert 'Load folder' in panel.last_error
    assert not acquisitions
    assert panel.workspace.directory == old
    panel.load_folder_btn.click()
    panel.map_btn.click()
    finish(panel)
    assert len(acquisitions) == 16
    assert panel.workspace.directory == other.workspace.directory


def test_reload_invalidates_old_map_after_external_sequence_edit(make_panel, acquisitions):
    panel = make_panel()
    panel.map_btn.click()
    finish(panel)
    assert panel.result is not None
    external = MappingWorkspace.load(panel.workspace.directory)
    sequence = external.read_sequence(0)
    sequence['SectionConfig']['WaitTE1']['delay'] += 20
    external.save_sequence(0, sequence)
    panel.load_folder_btn.click()
    assert completed(panel.workspace.directory) == 15
    assert panel.result is None
    assert not np.any(np.isfinite(np.asarray(panel.map_figure.data[0].z, dtype=float)))


def test_owned_widget_registry_returns_to_baseline_after_close(make_panel):
    from ipywidgets.widgets.widget import _instances
    foreign = gui.widgets.HTML('Unrelated panel')
    baseline = set(_instances)
    panel = make_panel()
    for index in (1, 2, 0):
        panel.preview_selector.value = index
    panel.load_folder_btn.click()
    assert panel.last_error is None
    panel.close()
    gc.collect()
    try:
        assert foreign.comm is not None
        assert set(_instances) == baseline
    finally:
        foreign.close()
