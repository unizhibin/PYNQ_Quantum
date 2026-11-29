"""Resource admission, failure recovery, and bounded frontend payloads."""
import sys
from pathlib import Path
import threading

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src_v3_9 import runtime_resources as rr


def test_nested_reservation_and_exception_release():
    with pytest.raises(ValueError):
        with rr.exclusive_task('outer'):
            with rr.exclusive_task('nested'):
                assert rr.active_task() == 'outer'
                raise ValueError('failure')
    assert rr.active_task() is None


def test_ui_reservation_handoff_blocks_other_threads():
    lease = rr.reserve_task('worker')
    entered, finish = threading.Event(), threading.Event()
    def worker():
        with lease:
            with rr.exclusive_task('nested'):
                entered.set()
                finish.wait(2)
    thread = threading.Thread(target=worker)
    thread.start()
    assert entered.wait(2)
    try:
        with pytest.raises(RuntimeError, match='still running'):
            rr.reserve_task('other panel')
        with pytest.raises(RuntimeError, match='worker'):
            lease.release()
    finally:
        finish.set()
        thread.join(2)
    assert rr.active_task() is None


def test_low_memory_unknown_and_cma_admission(monkeypatch):
    snapshot = dict(available_bytes=rr.SYSTEM_RESERVE_BYTES, cma_free_bytes=None)
    monkeypatch.setattr(rr, 'memory_snapshot', lambda: snapshot)
    with pytest.raises(MemoryError, match='system reserve'):
        rr.reserve_task('too large', 1)
    assert rr.active_task() is None
    snapshot['available_bytes'] = None
    with pytest.raises(MemoryError, match='cannot determine'):
        rr.ensure_memory_budget(1)
    snapshot.update(available_bytes=2**31, cma_free_bytes=4*rr.MIB)
    with pytest.raises(MemoryError, match='CMA'):
        rr.check_dma_budget(rr.MIB)
    with pytest.raises(MemoryError, match='per-task'):
        rr.ensure_memory_budget(rr.MAX_WORKING_BYTES+1)
    with pytest.raises(MemoryError, match='DMA buffer'):
        rr.check_dma_budget(rr.MAX_DMA_BYTES+1)


def test_peak_preserving_plot_limit_and_clear():
    from src_v3_9.gui_plot_panel import PlotPanel, SCREEN_POINTS
    panel = PlotPanel()
    try:
        x = np.arange(200001.)
        y = np.zeros_like(x)
        y[123457] = 123
        panel.update_fft(x, y)
        assert len(panel.fig_fft.data[0].x) <= SCREEN_POINTS
        assert max(panel.fig_fft.data[0].y) == 123
        panel.update_t2(x, y, fit_curve=y, t2_value=5)
        assert len(panel.fig_fft.data[1].x) <= SCREEN_POINTS
        panel.update_t2(x, y)
        assert not panel.fig_fft.data[2].visible
        assert len(panel.fig_fft.data[2].x) == 0
        panel.clear_data()
        assert all(len(t.y) == 0 for t in panel.fig_fft.data)
    finally:
        rr.close_widget_tree(panel.widget)


def test_chunked_save_preserves_padding_and_time(tmp_path):
    from src_v3_9.data_io import save_data
    a = np.arange(33001.)
    b = np.arange(20001.)
    path = save_data(a, b, 'chunked', clock_div=64, out_dir=tmp_path)
    data = np.loadtxt(path, delimiter=',', skiprows=1)
    np.testing.assert_array_equal(data[:, 0], np.arange(len(a))*.64)
    np.testing.assert_array_equal(data[:, 1], a)
    np.testing.assert_array_equal(data[:len(b), 2], b)
    assert np.all(data[len(b):, 2] == 0)


def test_large_fid_fft_rejected_before_allocation(monkeypatch):
    from src_v3_9 import shim_algorithms as sa
    called = []
    monkeypatch.setattr(sa, 'rfft', lambda *a, **kw: called.append(True))
    with pytest.raises(MemoryError):
        sa._absorption_peak(np.zeros(600000), 1e6, 0, 1000)
    assert not called


def test_experiment_stop_status_and_reservation_recovery():
    from src_v3_9.gui_experiment_panel import ExperimentPanel
    from src_v3_9.mri_overlay import AcquisitionCancelled
    def acquire(*args):
        raise AcquisitionCancelled('test cancellation')
    panel = ExperimentPanel(run_experiment_callback=acquire, avg_experiment_callback=acquire,
                            clock_div_callback=lambda: 100)
    try:
        for button in (panel.single_btn, panel.run_btn):
            button.click()
            panel._exp_thread.join(2)
            assert 'Stopped' in panel.status.value
            assert 'Error' not in panel.status.value
            assert rr.active_task() is None
    finally:
        rr.close_widget_tree(panel.widget)


def test_sequence_preview_replacement_and_hidden_controls_are_closed(monkeypatch):
    import IPython.display
    from ipywidgets.widgets.widget import _instances
    from src_v3_9.gui_sequence_panel import SequencePanel, build_fid_json
    monkeypatch.setattr(IPython.display, 'display', lambda *a, **kw: None)
    baseline = set(_instances)
    panel = SequencePanel()
    panel._current_json = build_fid_json(90, 15, 40000, 10)
    try:
        panel._refresh_timeline()
        count = len(_instances)
        for _ in range(10):
            panel._refresh_timeline()
            assert len(_instances) == count
    finally:
        panel.close()
    assert set(_instances) == baseline
