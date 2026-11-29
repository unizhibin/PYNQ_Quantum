"""Repeatable no-FPGA full-GUI memory/lifecycle smoke test.

Run from any directory: python verification/validate_v3_9_memory.py
The report describes this host, not a measured ZCU104 memory profile.
"""
from __future__ import annotations

import argparse
import gc
import json
from pathlib import Path
import platform
import sys
import threading
import time
from unittest.mock import patch
import weakref

import numpy as np
import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cycles', type=int, default=8)
    parser.add_argument('--output', type=Path, default=Path(__file__).with_suffix('.json'))
    args = parser.parse_args()
    if not 6 <= args.cycles <= 20:
        parser.error('--cycles must be between 6 and 20')

    from ipywidgets.widgets.widget import _instances
    from src_v3_9 import app
    from src_v3_9.b0_mapping import DEFAULT_PARAMS, estimate_peak_bytes
    from src_v3_9.runtime_resources import active_task, memory_snapshot

    assert [app._main_tab.get_title(i) for i in range(3)] == [
        'Experiment Console', 'MRI Post-processing', 'B0 Mapping']
    assert 'pynq' not in sys.modules, 'GUI import unexpectedly loaded PYNQ'
    panel = app._b0_panel
    params = panel.get_parameters()
    assert params == DEFAULT_PARAMS, 'Parameter prompt omitted or changed defaults'
    assert (params['rf_tx_mhz'], params['rf_rx_mhz'], params['demo_mixed_rms_ppm'],
            params['xy_max_gradient_ut_per_mm']) == (10., 10., 10., 50.)
    process = psutil.Process()
    report = {'host': platform.platform(), 'python': platform.python_version(),
              'hardware_access': False, 'cycles': [], 'params': params,
              'estimated_simulation_increment_bytes': estimate_peak_bytes(params),
              'memory_snapshot_before': memory_snapshot(),
              'widgets_after_app_import': len(_instances)}
    try:
        for index in range(args.cycles):
            rss_samples = [process.memory_info().rss]
            sampling_done = threading.Event()

            def sample_rss():
                while not sampling_done.wait(.02):
                    rss_samples.append(process.memory_info().rss)

            monitor = threading.Thread(target=sample_rss, daemon=True)
            monitor.start()
            started = time.monotonic()
            try:
                panel._on_run(None)
                assert panel._thread is not None, panel.last_error
                panel._thread.join(timeout=60)
                assert not panel._thread.is_alive(), 'Local simulation exceeded 60 seconds'
                assert panel.result is not None, panel.last_error
                assert panel.result['metrics']['valid_map']
                result_ref = weakref.ref(panel.result['kspace'])
                field_ref = weakref.ref(panel.result['field_hz'])
                panel.clear_results()
                gc.collect()
                assert result_ref() is None and field_ref() is None
                assert active_task() is None
            finally:
                sampling_done.set()
                monitor.join(timeout=1)
            report['cycles'].append({'cycle': index + 1,
                'elapsed_s': round(time.monotonic() - started, 3),
                'rss_start_bytes': rss_samples[0], 'rss_peak_sampled_bytes': max(rss_samples),
                'rss_after_clear_bytes': process.memory_info().rss,
                'widgets_after_clear': len(_instances), 'arrays_released': True})

        # Seed retained acquisition/reconstruction arrays to verify the public
        # application-level release path. The fake hardware allows only buffer
        # release; any DAC/register access fails immediately.
        state = app.gui_state_module.state
        retained_refs = []
        for name in ('ch0_raw', 'ch1_raw', 'last_ch0_raw', 'last_ch1_raw'):
            setattr(state, name, np.ones(1_000_000, dtype=np.int16))
            retained_refs.append(weakref.ref(getattr(state, name)))
        app._recon_panel.result = {'smoke_array': np.ones((512, 512), dtype=np.complex128)}
        retained_refs.append(weakref.ref(app._recon_panel.result['smoke_array']))
        release_calls = []

        class BufferOnlyHardware:
            def release_idle_buffer(self):
                release_calls.append('release_idle_buffer')

            def __getattr__(self, name):
                raise AssertionError(f'Unexpected hardware/DAC access: {name}')

        with patch.object(app.mri_overlay, 'get_overlay', return_value=BufferOnlyHardware()):
            app.release_idle_memory()
        gc.collect()
        assert release_calls == ['release_idle_buffer']
        assert all(ref() is None for ref in retained_refs)
        assert app._recon_panel.result is None and panel.result is None and panel.plan is None
        assert 'DAC values unchanged' in app._memory_status.value, app._memory_status.value
        assert 'pynq' not in sys.modules
        warmed = report['cycles'][2:]
        spread = max(row['rss_after_clear_bytes'] for row in warmed) - min(
            row['rss_after_clear_bytes'] for row in warmed)
        assert len({row['widgets_after_clear'] for row in report['cycles']}) == 1
        assert spread < 24 * 1024 * 1024, 'Retained RSS grew by >=24 MiB after warmup'
        report.update({'warmup_cycles': 2, 'warmed_rss_spread_bytes': spread,
            'idle_release_adc_and_recon_arrays': True, 'idle_release_dac_accesses': 0,
            'idle_release_buffer_calls': len(release_calls), 'passed': True})
    finally:
        app.close_gui()
        gc.collect()
        report['widgets_after_close_gui'] = len(_instances)
        assert len(_instances) == 0, 'Owned widgets remained after closing the app'
        report['memory_snapshot_after'] = memory_snapshot()
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps({key: report[key] for key in ('passed', 'warmed_rss_spread_bytes',
        'widgets_after_app_import', 'widgets_after_close_gui')}, indent=2))
    print(args.output.resolve())


if __name__ == '__main__':
    main()
