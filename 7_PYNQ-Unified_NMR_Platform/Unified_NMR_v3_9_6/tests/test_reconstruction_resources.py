"""Offline panel lifecycle and shared resource reservation regressions."""
from collections import deque
from pathlib import Path
import sys
import threading
import gc
import weakref
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src_v3_9 import gui_reconstruction_panel as gui
from src_v3_9.runtime_resources import active_task, reserve_task


class QueueLoop:
    def __init__(self):
        self.callbacks = deque()

    def add_callback(self, callback):
        self.callbacks.append(callback)

    def flush(self):
        while self.callbacks:
            self.callbacks.popleft()()


@pytest.fixture
def panel(monkeypatch):
    panel = gui.ReconstructionPanel(ROOT / 'Data')
    panel._ui_loop = QueueLoop()
    monkeypatch.setattr(gui, 'estimate_reconstruction_bytes', lambda *_: 1)
    yield panel
    panel.close()
    if panel._thread is not None:
        panel._thread.join(timeout=10)
    panel._ui_loop.flush()
    assert active_task() is None


def fake_result():
    return SimpleNamespace(kspace=np.ones((4, 8), complex),
                           magnitude=np.ones((4, 8)), roi=None,
                           settings={'enhance_clip': 99.5, 'ROI_MM_X': 10, 'ROI_MM_Y': 10},
                           geometry={'FOVx': .01, 'FOVy': .02})


def test_worker_dispatches_and_coalesces_progress_to_ui(panel, monkeypatch):
    result = fake_result()
    def compute(*_, progress, cancel):
        assert active_task() == 'MRI reconstruction'
        for i in range(1, 101):
            progress(i, 100)
        return result
    monkeypatch.setattr(gui, 'reconstruct', compute)
    figures = (panel.fig_kspace, panel.fig_image)
    panel.start_btn.click()
    panel._thread.join(10)
    assert not panel._thread.is_alive()
    assert active_task() is None
    assert panel.result is None
    assert panel._busy
    assert len(panel._ui_loop.callbacks) == 2
    panel._ui_loop.flush()
    assert panel.result is result
    assert not panel._busy
    assert panel.progress.value == 100
    assert isinstance(panel.fig_kspace.data[0].z, np.ndarray)
    panel.clear_results()
    assert panel.result is None
    assert len(panel.fig_kspace.data[0].z) == 0
    assert figures == (panel.fig_kspace, panel.fig_image)


def test_reservation_blocks_other_jobs_until_cancelled_worker_exits(panel, monkeypatch):
    entered, exit_gate = threading.Event(), threading.Event()
    def compute(*_, progress, cancel):
        entered.set()
        assert exit_gate.wait(10)
        assert cancel.is_set()
        raise gui.ReconstructionCancelled('cancelled')
    monkeypatch.setattr(gui, 'reconstruct', compute)
    panel.start_btn.click()
    assert entered.wait(5)
    with pytest.raises(RuntimeError, match='still running'):
        reserve_task('Auto-Shim')
    with pytest.raises(RuntimeError, match='wait'):
        panel.clear_results()
    panel.stop_btn.click()
    assert active_task() == 'MRI reconstruction'
    assert panel._busy
    exit_gate.set()
    panel._thread.join(10)
    panel._ui_loop.flush()
    assert 'stopped' in panel.status.value
    assert panel.result is None
    assert not panel._busy


def test_busy_other_task_does_not_start_or_clear_existing_results(panel):
    result = panel.result = fake_result()
    with reserve_task('B0 mapping'):
        panel.start_btn.click()
        assert panel._thread is None
        assert panel.result is result
        assert not panel._busy
        assert 'still running' in panel.status.value


def test_thread_start_failure_releases_reservation(panel, monkeypatch):
    def fail(_):
        raise RuntimeError('thread launch failure')
    monkeypatch.setattr(threading.Thread, 'start', fail)
    panel.start_btn.click()
    assert active_task() is None
    assert not panel._busy
    assert panel._thread is None
    assert 'thread launch failure' in panel.status.value


def test_close_cancels_without_releasing_running_worker_or_touching_foreign_widgets(panel, monkeypatch):
    foreign = gui.widgets.HTML('outside panel')
    entered, exit_gate = threading.Event(), threading.Event()
    def compute(*_, progress, cancel):
        entered.set()
        assert exit_gate.wait(10)
        assert cancel.is_set()
        progress(1, 1)
        return fake_result()
    monkeypatch.setattr(gui, 'reconstruct', compute)
    panel.start_btn.click()
    assert entered.wait(5)
    panel.close()
    panel.close()
    assert panel.widget.comm is None
    assert panel.fig_kspace.comm is None
    assert foreign.comm is not None
    assert active_task() == 'MRI reconstruction'
    exit_gate.set()
    panel._thread.join(10)
    panel._ui_loop.flush()
    assert active_task() is None
    assert panel.result is None
    foreign.close()


def test_queued_completion_ignored_after_close(panel, monkeypatch):
    arrays = []
    def compute(*_, **__):
        result = fake_result()
        arrays.append(weakref.ref(result.kspace))
        return result
    monkeypatch.setattr(gui, 'reconstruct', compute)
    panel.start_btn.click()
    panel._thread.join(10)
    assert panel._ui_loop.callbacks
    assert arrays[0]() is not None
    panel.close()
    gc.collect()
    assert arrays[0]() is None  # No need to run the queued completion callback.
    panel._ui_loop.flush()
    assert panel.result is None


def test_display_failure_restores_controls(panel, monkeypatch):
    monkeypatch.setattr(gui, 'reconstruct', lambda *_, **__: fake_result())
    monkeypatch.setattr(panel, '_draw_result', lambda: (_ for _ in ()).throw(ValueError('render error')))
    panel.start_btn.click()
    panel._thread.join(10)
    panel._ui_loop.flush()
    assert 'render error' in panel.status.value
    assert panel.result is None
    assert not panel._busy


def test_low_memory_folder_inspection_keeps_panel_loadable(monkeypatch):
    def refuse(_):
        raise MemoryError('Insufficient RAM for trace inspection')
    monkeypatch.setattr(gui, 'inspect_dataset', refuse)
    panel = gui.ReconstructionPanel(ROOT / 'Data')
    try:
        assert 'Insufficient RAM' in panel.status.value
        assert panel._preset is None
        assert panel.start_btn.disabled
        assert panel.widget.comm is not None
    finally:
        panel.close()
