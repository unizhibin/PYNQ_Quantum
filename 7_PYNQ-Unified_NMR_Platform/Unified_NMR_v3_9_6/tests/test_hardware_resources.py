"""Host-only memory/DMA lifecycle tests; no PYNQ or FPGA is required."""
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src_v3_9 import core_api, mri_overlay as hwmod, runtime_resources as resources
from src_v3_9.experiment_control import ExperimentConfig


class Buffer(np.ndarray):
    def __new__(cls, count):
        obj = np.zeros(count, dtype=np.int32).view(cls)
        obj.physical_address = 0x10000
        obj.freed = False
        obj.invalidated = False
        obj.flushed = False
        return obj

    def flush(self):
        self.flushed = True

    def invalidate(self):
        self.invalidated = True

    def freebuffer(self):
        self.freed = True


class DmaRegisters:
    """Independent model of the documented S2MM register behavior."""
    def __init__(self, complete=True, stuck_reset=False, stuck_halt=False):
        self.reg = {0x30: 0, 0x34: 1, 0x58: 0}
        self.writes = []
        self.complete = complete
        self.stuck_reset = stuck_reset
        self.stuck_halt = stuck_halt
        self.error = 0
        self.on_transfer = None

    def write(self, address, value):
        self.writes.append((address, value))
        self.reg[address] = value
        if address == 0x30:
            if value & 4:
                self.reg[0x30] = 4 if self.stuck_reset else 0
                if not self.stuck_reset:
                    self.reg[0x34] = 1
                    self.error = 0
            elif value & 1:
                self.reg[0x34] = 0
            elif not self.stuck_halt:
                self.reg[0x34] = 1
        if address == 0x58:
            self.reg[0x34] = 2 if self.complete else 0
            if self.on_transfer:
                self.on_transfer()

    def read(self, address):
        return self.reg.get(address, 0) | (self.error if address == 0x34 else 0)


def sequence(cycles=1, experiments=1):
    return {'ExpConfig': {'nr_sections': 4, 'start_repeat_pointer': 1,
                         'end_repeat_pointer': 2, 'cycle_repetition_number': cycles,
                         'experiment_repetition_number': experiments},
            'SectionConfig': {str(i): {'section_id': i, 'section_type': 1 if i in (1, 3) else 2,
                                      'delay': [10, 20, 30, 40][i]} for i in range(4)}}


@pytest.fixture(autouse=True)
def ample_host_memory(monkeypatch):
    monkeypatch.setattr(resources, 'memory_snapshot', lambda: {
        'available_bytes': 2 * 1024**3, 'cma_free_bytes': 128 * 1024**2})


def make_overlay(registers=None):
    regs = registers or DmaRegisters()
    hw = hwmod.MRIOverlay()
    hw.pulse_gen = SimpleNamespace(read=lambda address: 0, write=Mock())
    hw.osci = SimpleNamespace(write=Mock())
    hw.shim_ip = SimpleNamespace(write=Mock())
    hw.output_buffer_0 = Buffer(32)
    hw._alloc_size = 32
    hw.dma_recv = hwmod._BoundedReceiveDMA(regs, 1024, timeout_s=0.003)
    hw.dma = SimpleNamespace(recvchannel=hw.dma_recv)
    seq = SimpleNamespace(ip=hw.pulse_gen, validate_programmed=Mock(),
                          start_sequence=Mock(), stop_sequence=Mock())
    return hw, seq, regs


def test_rx_summary_matches_explicit_small_trace():
    seq = sequence(3, 2)
    windows = core_api.rx_windows_from_sequence(seq)
    result = core_api.rx_sampling_summary(seq, 100, 10)
    assert result['rx_windows'] == 8
    assert result['total_rx_us'] == sum(x['duration_us'] for x in windows) == 200
    assert result['nr_samples'] == 40
    assert result['dma_words'] == 640


def test_uint32_repeat_counts_never_expand(monkeypatch):
    seq = sequence(2**32 - 1, 2**32 - 1)
    monkeypatch.setattr(core_api, 'executed_section_ids', Mock(side_effect=AssertionError('expanded')))
    assert core_api.nr_rx_from_sequence(seq) == (2**32) * (2**32 - 1)
    with pytest.raises(MemoryError, match='DMA limit'):
        core_api.rx_sampling_summary(seq, 100, 10)


def test_explicit_trace_has_separate_cap():
    with pytest.raises(ValueError, match='100000'):
        core_api.executed_section_ids(sequence(100_000))


def test_sampling_limit_before_register_writes():
    hw = SimpleNamespace(osci_clock_step_size=Mock())
    with pytest.raises(MemoryError):
        core_api.configure_tracing_and_dma(hw, core_api.TracingConfig(1, 10**6, 10**6))
    hw.osci_clock_step_size.assert_not_called()


def test_dma_reset_missing_clock_is_bounded():
    channel = hwmod._BoundedReceiveDMA(DmaRegisters(stuck_reset=True), 1024, timeout_s=0.002)
    before = time.monotonic()
    with pytest.raises(TimeoutError, match='reset'):
        channel.reset()
    assert time.monotonic() - before < 0.5


def test_dma_exact_length_and_cache_invalidation():
    regs = DmaRegisters()
    channel = hwmod._BoundedReceiveDMA(regs, 1024, timeout_s=0.002)
    buf = Buffer(32)
    channel.transfer(buf, nbytes=64)
    channel.wait(timeout_s=0.002)
    assert (0x58, 64) in regs.writes
    assert buf.flushed and buf.invalidated
    assert channel._active_buffer is None


def test_dma_short_transfer_is_rejected():
    regs = DmaRegisters()
    channel = hwmod._BoundedReceiveDMA(regs, 1024)
    channel.transfer(Buffer(32), nbytes=64)
    regs.reg[0x58] = 32
    with pytest.raises(RuntimeError, match='expected 64'):
        channel.wait(timeout_s=0.01)


@pytest.mark.parametrize('failure', ['cancel', 'timeout', 'dma_error'])
def test_failed_acquisition_stops_engines_and_preserves_shim(failure):
    regs = DmaRegisters(complete=False)
    hw, seq, _ = make_overlay(regs)
    flag = threading.Event()
    if failure == 'cancel':
        regs.on_transfer = flag.set
        error = hwmod.AcquisitionCancelled
    elif failure == 'dma_error':
        regs.error = 0x20
        error = RuntimeError
    else:
        error = TimeoutError
    with pytest.raises(error):
        hw.acquire(seq, 1, 8, stop_flag=flag, timeout_s=0.003)
    seq.stop_sequence.assert_called_once()
    hw.shim_ip.write.assert_not_called()
    assert regs.read(0x34) & 1
    assert hw.dma_recv._active_buffer is None
    assert not hw.output_buffer_0.freed


def test_success_waits_for_gradient_tail_and_returns_owned_arrays():
    hw, seq, regs = make_overlay()
    busy = iter([1, 1, 0])
    hw.pulse_gen.read = lambda address: next(busy)
    a, b = hw.acquire(seq, 1, 8, timeout_s=0.1)
    assert len(a) == len(b) == 8
    assert not np.shares_memory(a, hw.output_buffer_0)
    assert (0x58, 64) in regs.writes  # capacity is 128, transfer is 64 bytes.
    seq.stop_sequence.assert_called_once()
    hw.shim_ip.write.assert_not_called()


def test_next_acquisition_reenables_gradient_stream_only_after_verified_stop():
    hw, seq, _ = make_overlay()
    events = []
    hw.da4 = SimpleNamespace(write=lambda addr, value: events.append(('gradient', addr, value)))
    hw.pulse_gen.write = lambda addr, value: events.append(('PG', addr, value))
    seq.start_sequence = lambda: events.append(('start',))
    hw._gradient_stream_suspended = True
    hw.acquire(seq, 1, 8, timeout_s=0.1)
    assert events.index(('PG', 0, 0)) < events.index(('gradient', 16, 1)) < events.index(('start',))
    assert not hw._gradient_stream_suspended


def test_failed_halt_and_reset_retain_cma_and_block_reuse():
    regs = DmaRegisters(complete=False, stuck_halt=True, stuck_reset=True)
    hw, seq, _ = make_overlay(regs)
    with pytest.raises(TimeoutError):
        hw.acquire(seq, 1, 8, timeout_s=0.002)
    buf = hw.output_buffer_0
    assert hw._dma_faulted and not buf.freed
    with pytest.raises(RuntimeError, match='faulted'):
        hw.ensure_buffers(16)
    with pytest.raises(TimeoutError):
        hw.close()
    assert hw.output_buffer_0 is buf and not buf.freed


def test_close_halts_then_frees_and_invalidates_old_handles():
    hw, _, regs = make_overlay()
    buf, shim = hw.output_buffer_0, hw.shim_ip
    hw.close()
    assert buf.freed and regs.read(0x34) & 1
    assert hw.dma is hw.dma_recv is hw.ol is hw.pulse_gen is None
    assert hw.output_buffer_0 is hw.output_buffer_1 is None
    shim.write.assert_not_called()
    hw.close()  # Idempotent.


def test_release_idle_buffer_keeps_overlay_and_dac_values():
    hw, _, _ = make_overlay()
    old_ip, old_dma, buf = hw.pulse_gen, hw.dma_recv, hw.output_buffer_0
    hw.release_idle_buffer()
    assert buf.freed and hw.output_buffer_0 is None
    assert hw.pulse_gen is old_ip and hw.dma_recv is old_dma
    hw.pulse_gen.write.assert_not_called()
    hw.shim_ip.write.assert_not_called()


def test_release_idle_buffer_refuses_active_transfer():
    hw, _, _ = make_overlay(DmaRegisters(complete=False))
    hw.dma_recv.transfer(hw.output_buffer_0)
    with pytest.raises(RuntimeError, match='active or faulted'):
        hw.release_idle_buffer()
    assert not hw.output_buffer_0.freed


def test_capacity_reuse_and_one_allocation(monkeypatch):
    allocated = []
    def allocate(*, shape, dtype):
        buf = Buffer(shape[0])
        allocated.append(buf)
        return buf
    monkeypatch.setitem(sys.modules, 'pynq', SimpleNamespace(allocate=allocate))
    hw = hwmod.MRIOverlay()
    hw.ensure_buffers(32)
    hw.ensure_buffers(16)
    assert len(allocated) == 1 and hw.output_buffer_1 is None
    hw.ensure_buffers(64)
    assert len(allocated) == 2 and allocated[0].freed


def test_failed_reallocation_keeps_consistent_empty_state(monkeypatch):
    hw, _, _ = make_overlay()
    old = hw.output_buffer_0
    monkeypatch.setitem(sys.modules, 'pynq', SimpleNamespace(allocate=Mock(side_effect=MemoryError)))
    with pytest.raises(MemoryError):
        hw.ensure_buffers(64)
    assert old.freed and hw.output_buffer_0 is None and hw._alloc_size == 0


def test_raw_mmio_path_never_accesses_pynq_dma_driver(monkeypatch):
    regs = DmaRegisters()
    monkeypatch.setitem(sys.modules, 'pynq', SimpleNamespace(MMIO=lambda *args: regs))
    class Overlay:
        ip_dict = {'axi_dma_0': {'phys_addr': 0, 'parameters': {
            'C_INCLUDE_SG': '0', 'C_SG_LENGTH_WIDTH': '26',
            'C_M_AXI_S2MM_ADDR_WIDTH': '32'}}}
        @property
        def axi_dma_0(self):
            raise AssertionError('Unbounded PYNQ driver was instantiated')
    hw = hwmod.MRIOverlay()
    hw.ol = Overlay()
    hw._ensure_dma()
    assert hw.dma_recv.address_width == 32 and hw.dma_send is None


def test_repeated_init_frees_previous_cma_and_builds_fresh_dma(monkeypatch):
    overlays, registers, buffers = [], [], []
    def overlay(_):
        obj = SimpleNamespace(ip_dict={'axi_dma_0': {'phys_addr': 0, 'parameters': {}}})
        for name in ('fpga_pulse_generator_0', 'fpga_tracing_0', 'fpga_nmr_chip_config_0',
                     'fpga_ADC_AD7960_0', 'fpga_ADC_AD7960_1',
                     'fpga_mri_gradient_co_0', 'fpga_pmod_da4_a1_0'):
            setattr(obj, name, SimpleNamespace(write=Mock(), read=lambda address: 0))
        overlays.append(obj)
        return obj
    def mmio(*_):
        regs = DmaRegisters()
        registers.append(regs)
        return regs
    def allocate(*, shape, dtype):
        buf = Buffer(shape[0])
        buffers.append(buf)
        return buf
    monkeypatch.setitem(sys.modules, 'pynq', SimpleNamespace(Overlay=overlay, MMIO=mmio, allocate=allocate))
    monkeypatch.setattr(hwmod, '_resolve_bitfile', lambda path: path)
    monkeypatch.setattr(hwmod, '_validate_hwh', lambda path: None)
    monkeypatch.setattr(hwmod.fpga_mri, 'validate_hardware', lambda ip: None)
    hw = hwmod.MRIOverlay()
    hw.nr_samples = 8
    hw.init('mock.bit')
    old_dma = hw.dma_recv
    hw.init('mock.bit')
    assert len(overlays) == len(registers) == len(buffers) == 2
    assert hw.initialized and hw.dma_recv is not old_dma
    assert buffers[0].freed and not buffers[1].freed
    hw.close()


def test_core_cancel_does_not_emit_incomplete_scan(monkeypatch):
    hw = SimpleNamespace(acquire=Mock(side_effect=hwmod.AcquisitionCancelled))
    monkeypatch.setattr(core_api, 'configure_tracing_and_dma', lambda *args: None)
    callback = Mock()
    result = core_api.AdvancedExperimentRunner(hw, '').run_sequence(
        sequence(), ExperimentConfig(), fallback_samples=10,
        preprogrammed_sequence_obj=object(), scan_callback=callback,
        stop_flag=threading.Event())
    assert result == (None, None)
    callback.assert_not_called()


def test_reinitialization_is_excluded_while_another_worker_holds_task():
    errors = []
    with resources.exclusive_task('Acquisition test'):
        def initialise():
            try:
                hwmod.MRIOverlay().init('not_downloaded.bit')
            except Exception as exc:
                errors.append(exc)
        thread = threading.Thread(target=initialise)
        thread.start()
        thread.join(timeout=1)
    assert len(errors) == 1 and 'still running' in str(errors[0])
