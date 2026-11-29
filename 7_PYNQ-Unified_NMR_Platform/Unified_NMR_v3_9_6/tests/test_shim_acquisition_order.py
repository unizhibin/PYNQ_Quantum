"""Regression tests for timing, scan ownership, and scoring after calibration."""
from copy import deepcopy
from pathlib import Path
import sys
import threading
import time
from unittest.mock import Mock

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src_v3_9 import fpga_mri as pg
from src_v3_9.runtime_resources import reserve_task
from test_pulsegen41 import FakeIP, obj
from test_hardware_resources import make_overlay, DmaRegisters
from test_shim_rounds import MODULES, experiment


def test_repeated_program_start_abort_waits_for_cu_reset_with_latched_busy():
    class DelayedResetIP(FakeIP):
        def __init__(self):
            super().__init__()
            self.reset_complete_at = 0

        def write(self, address, value):
            if address == pg.C_SEQUENCE_GENERATOR_EN and value == 0:
                self.reset_complete_at = time.monotonic() + 0.00005
                self.reg[pg.C_GET_BUSY] = 1  # Matches v4.1's latched BUSY on abort.
            else:
                assert time.monotonic() >= self.reset_complete_at, 'Write/start before CU reset'
            super().write(address, value)

    ip = DelayedResetIP()
    for _ in range(300):
        sequence = obj(ip).program()
        sequence.start_sequence()
        sequence.stop_sequence()
    assert len(ip.commits) == 1200
    assert ip.reg[pg.C_SEQUENCE_GENERATOR_EN] == 0


def test_changed_experiment_register_blocks_trigger():
    ip = FakeIP()
    sequence = obj(ip).program()
    ip.reg[pg.C_SET_NR_SECTIONS] += 1
    with pytest.raises(RuntimeError, match='Experiment register'):
        sequence.start_sequence()
    assert ip.reg[pg.C_SEQUENCE_GENERATOR_EN] == 0


@pytest.mark.parametrize('module', MODULES)
def test_every_strategy_settles_after_writes_before_acquiring(module):
    strategy, params, ctx, _, _, _, _ = experiment(module, metric='fid_area')
    params['settle_s'] = 1.25
    settled = False
    measured = 0
    original_write, original_acquire = ctx._write, ctx._acquire_fid

    def write(channel, value):
        nonlocal settled
        settled = False
        original_write(channel, value)

    def wait(seconds):
        nonlocal settled
        assert seconds == 1.25
        settled = True

    def acquire(averages, event):
        nonlocal measured
        assert settled, 'Calibration/acquisition started before settle time'
        measured += 1
        return original_acquire(averages, event)

    ctx._write, ctx._acquire_fid, ctx.wait = write, acquire, wait
    try:
        assert strategy.run(ctx, params) > 0
        assert measured >= 3
    finally:
        ctx._close()


def test_raw_programming_cannot_overlap_dma_scan():
    entered, release, attempted, programmed = (threading.Event() for _ in range(4))
    regs = DmaRegisters(complete=True)
    hw, _, _ = make_overlay(regs)
    hw.pulse_gen = FakeIP()
    scan_sequence = obj(hw.pulse_gen).program()
    replacement = obj(hw.pulse_gen)
    errors = []

    def pause_transfer():
        entered.set()
        assert release.wait(2)

    def scan():
        try:
            hw.acquire(scan_sequence, 1, 8, timeout_s=2)
        except BaseException as exc:
            errors.append(exc)

    def program():
        attempted.set()
        try:
            replacement.program()  # Deliberately bypass high-level task guards.
            programmed.set()
        except BaseException as exc:
            errors.append(exc)

    regs.on_transfer = pause_transfer
    scan_thread = threading.Thread(target=scan)
    program_thread = threading.Thread(target=program)
    scan_thread.start()
    try:
        assert entered.wait(2)
        program_thread.start()
        assert attempted.wait(2)
        assert not programmed.wait(.03)
        assert len(hw.pulse_gen.commits) == 4
    finally:
        release.set()
        scan_thread.join(3)
        if program_thread.ident is not None:
            program_thread.join(3)
    assert not errors
    assert not scan_thread.is_alive() and not program_thread.is_alive()
    assert programmed.is_set()


def test_sampling_edit_rejected_while_another_task_owns_hardware(monkeypatch):
    from src_v3_9 import app
    panel = app._hw_panel
    previous_display_limit = panel.time_display_points.value
    hardware = Mock(initialized=True)
    monkeypatch.setattr(panel, '_hw', lambda: hardware)
    lease = reserve_task('Auto-Shim')
    try:
        for control, new in ((panel.clock_div, 99), (panel.nr_samples, 9000),
                             (panel.auto_rx_samples, False), (panel.dig_ris, False),
                             (panel.dig_fal, True), (panel.mixer_btn, True),
                             (panel.pll_btn, True), (panel.if_amp_btn, True)):
            previous = control.value
            control.value = new
            assert control.value == previous
        assert not hardware.mock_calls
        assert 'Auto-Shim is still running' in panel.rx_info.value
        panel.time_display_points.value = 4000  # Display-only control remains usable.
        assert panel.time_display_points.value == 4000
    finally:
        lease.release()
        panel.time_display_points.value = previous_display_limit


def test_quick_fid_calibration_and_fresh_scoring_order(monkeypatch):
    from src_v3_9 import app
    from src_v3_9.gui_sequence_panel import build_fid_json
    from src_v3_9.shim_strategy import ShimContext
    from src_v3_9.shim_strategies._t2star import FidObjective
    source = build_fid_json(60, 100, 20000, 1.25, 1.2375)
    original = deepcopy(source)
    panel = app._shim_panel
    params = dict(pll_multi=8, frequency_calibration=True, start_us=100,
                  objective_metric='fid_area', target_ms=0, averages=1)
    monkeypatch.setattr(panel, '_active_params', params)
    monkeypatch.setattr(panel, '_frequency_run_id', 9876)
    monkeypatch.setattr(app, '_shim_frequency_cache', {})
    monkeypatch.setattr(app._seq_panel, 'get_current_sequence', lambda: source)
    previous_frequencies = app._seq_panel.qc_f_tx.value, app._seq_panel.qc_f_rx.value
    events, signals = [], []
    dacs = {channel: 0 for channel in range(8)}
    t = np.arange(20000) / 1e6

    class Stop:
        def is_set(self):
            return False
        def wait(self, seconds):
            events.append(('wait', seconds))
            return False

    def acquire(averages, stop_flag, sequence=None, **kwargs):
        tx = next(s['frequency_ch0'] for s in sequence['SectionConfig'].values() if s['section_type'] == 0) * 8e6
        lo = next(s['frequency_ch1'] for s in sequence['SectionConfig'].values() if s['section_type'] == 1) * 8e6
        # Off-resonance excitation loses area even though the IF peak is detectable.
        amplitude = np.exp(-((tx - 10003000) / 2000)**2)
        signal = amplitude * np.exp(-t/.004) * np.cos(2*np.pi*(10003000 - lo)*t)
        events.append(('scan', tx, lo))
        signals.append(signal)
        return signal, signal.copy(), 1e6

    def write(channel, value):
        dacs[channel] = value
        events.append(('dac', channel, value))

    monkeypatch.setattr(app, '_run_experiment_for_shim', acquire)
    ctx = ShimContext(Stop(), lambda: dacs.copy(), write, None, app._run_fid_for_shim,
                      lambda *args: None, tr_ms=2000)
    try:
        ctx.set_dac(0, 50)
        ctx.wait(1.25)
        score = FidObjective(ctx, params).measure((0,))
        assert [entry[0] for entry in events] == ['dac', 'wait', 'scan', 'wait', 'scan', 'wait', 'scan', 'wait']
        assert events[1] == ('wait', 1.25)
        assert all(events[i] == ('wait', 2.0) for i in (3, 5, 7))
        assert len(signals) == 3  # Initial calibration, corrected verification, fresh scoring.
        from src_v3_9.shim_algorithms import measure_fid_area
        assert score == pytest.approx(measure_fid_area(signals[-1], 1e6, 100))
        assert score > 5 * measure_fid_area(signals[0], 1e6, 100)
        assert app._seq_panel.qc_f_tx.value == pytest.approx(10.003 / 8, abs=50 / 8e6)
        assert (app._seq_panel.qc_f_tx.value-app._seq_panel.qc_f_rx.value)*8e6 == pytest.approx(100000)
        assert source == original
    finally:
        ctx._close()
        app._seq_panel.qc_f_tx.value, app._seq_panel.qc_f_rx.value = previous_frequencies
