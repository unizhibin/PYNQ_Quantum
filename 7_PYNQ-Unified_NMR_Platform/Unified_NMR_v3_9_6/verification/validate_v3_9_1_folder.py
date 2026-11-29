"""Actual default-physics folder workflow: stop, resume, edit, export, cleanup."""
from pathlib import Path
import gc
import json
import sys
import threading
import time
import weakref

import numpy as np
import psutil
from ipywidgets.widgets.widget import _instances

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src_v3_9 import app
from src_v3_9 import gui_b0_workflow_panel as workflow
from src_v3_9.b0_workspace import MappingWorkspace
from src_v3_9.runtime_resources import active_task


def main():
    target = ROOT/'verification/v3_9_1_folder_demo'
    if target.exists():
        raise SystemExit('Choose a new evidence folder; refusing to overwrite existing scan records.')
    panel = app._b0_panel
    report = dict(board_tested=False, hardware_access=False, parameters=panel.get_parameters())
    process = psutil.Process()
    samples = [process.memory_info().rss]
    done = threading.Event()
    monitor = threading.Thread(target=lambda: monitor_rss(process, samples, done), daemon=True)
    monitor.start()
    original = workflow.simulate_scan
    entered = threading.Event()
    calls = [0]

    def intercept(sequence, params, *, cancel=None):
        calls[0] += 1
        if calls[0] == 3:
            entered.set()
            cancel.wait(10)
            panel.engine._check_cancel(cancel)
        return original(sequence, params, cancel=cancel)

    def finish():
        panel._thread.join(120)
        assert not panel._thread.is_alive(), 'worker did not finish'
        assert active_task() is None

    started = time.monotonic()
    try:
        titles = [app._main_tab.get_title(i) for i in range(len(app._main_tab.children))]
        assert titles == ['Experiment Console','MRI Post-processing','B0 Mapping','Auto-Shim']
        panel.folder_path.value = str(target)
        panel.create_folder_btn.click()
        assert panel.workspace is not None, panel.last_error
        workflow.simulate_scan = intercept
        panel.map_btn.click()
        assert entered.wait(60), panel.last_error
        panel.abort_btn.click()
        finish()
        ws = MappingWorkspace.load(target)
        assert sum(e['status']=='completed' for e in ws.entries) == 2
        assert 'no hardware write' in panel.status.value.lower(), panel.status.value
        report['stop_checkpointed_scans'] = 2
        report['interrupt_status'] = panel.status.value
        workflow.simulate_scan = original
        panel.map_btn.click()
        finish()
        assert panel.result is not None, panel.last_error
        assert panel.workspace.next_pending() is None
        report['completed_scans'] = len(panel.workspace.entries)
        report['metrics'] = panel.result['metrics']
        before = panel.result['kspace'].copy()
        ref = weakref.ref(panel.result['field_hz'])
        # A recovery-delay-only edit must affect the actual saved file while
        # keeping noiseless encoding unchanged (noise is sequence-keyed).
        panel.preview_selector.value = 0
        seq = json.loads(panel.sequence_editor.value)
        seq['SectionConfig']['TRRecovery']['delay'] += 100
        panel.sequence_editor.value = json.dumps(seq)
        panel.save_sequence_btn.click()
        assert panel.workspace.next_pending() == 0
        panel.map_btn.click()
        finish()
        assert panel.result is not None, panel.last_error
        unchanged = np.ones(before.shape[:2], bool)
        unchanged[0,0] = False
        np.testing.assert_array_equal(before[unchanged], panel.result['kspace'][unchanged])
        gc.collect()
        assert ref() is None
        report['single_file_rerun_preserved_other_rows'] = True
        exported = panel.save_outputs(target.with_name(target.name+'_export'))
        copy = MappingWorkspace.load(exported)
        assert copy.read_sequence(0) == seq
        report['export_preserved_actual_edited_sequence'] = True
        panel.clear_results()
        gc.collect()
        report['rss_after_clear_bytes'] = process.memory_info().rss
        assert 'pynq' not in sys.modules
        report['passed'] = True
    finally:
        workflow.simulate_scan = original
        done.set()
        monitor.join(1)
        app.close_gui()
        gc.collect()
        report.update(elapsed_s=time.monotonic()-started, peak_rss_bytes=max(samples),
                      starting_rss_bytes=samples[0], widgets_after_close=len(_instances))
        (ROOT/'verification/v3_9_1_folder_validation.json').write_text(
            json.dumps(report, indent=2), encoding='utf-8')
    assert report['widgets_after_close'] == 0
    print(json.dumps(report, indent=2))


def monitor_rss(process, samples, done):
    while not done.wait(.02):
        samples.append(process.memory_info().rss)


if __name__ == '__main__':
    main()
