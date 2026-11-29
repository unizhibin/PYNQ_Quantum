# ----------------------------------------------------------------------------------
# Authors: Yitian Chen, Zhibin Zhao, Yichao Peng
# Affiliation: Institut für Intelligente Sensorik und Theoretische Elektrotechnik (IIS), University of Stuttgart, Germany
# Release date: 2026.07.01
# Software release: Unified NMR / MRI Control Software v3.9 (PulseGen 4.1)
# ----------------------------------------------------------------------------------

# ----------------------------------------------------------------------------------
# -- Company: University of Stuttgart (IIS)
# -- Engineer: Yichao Peng
# -- Description:
# --   Lazy-loading hardware singleton for the self-contained src_v3_9 overlay.
# --   All PYNQ imports happen INSIDE init() so that importing this module
# --   at notebook cell run time does NOT load any bitstream and does NOT
# --   crash the PYNQ kernel.
# --
# --   Usage:
# --       import src.mri_overlay as mri_overlay
# --       hw = mri_overlay.get_overlay()
# --       hw.init()   # called once from the "Initialise FPGA" button
# --
# --   Public API after init():
# --       hw.pulse_gen, hw.osci, hw.chip_conf, hw.adc0, hw.adc1
# --       hw.da4 (gradient DAC IP handle)
# --       hw.shim_ip (shim DAC IP handle)
# --       hw.dma, hw.dma_send, hw.dma_recv
# --       hw.spi  (MRI_spi instance)
# --       hw.output_buffer_0, hw.output_buffer_1
# --
# --       hw.da4_set(chn, value)
# --       hw.da4_setall(value)
# --       hw.shim_da4_set(chn, value)
# --       hw.shim_da4_setall(value)
# --       hw.osci_*() helpers (enable/disable, clock_step_size, …)
# --       hw.acquire(nr_rx, nr_samples, clock_div) → (ch0, ch1)
# ----------------------------------------------------------------------------------

from __future__ import annotations

import os
import time
import math
from types import SimpleNamespace
import xml.etree.ElementTree as ET
from . import fpga_mri
from .runtime_resources import guarded_task, check_dma_budget, ensure_memory_budget, MAX_DMA_BYTES


class AcquisitionCancelled(RuntimeError):
    """An incomplete DMA scan was discarded after a user Stop request."""


class MappingAbortError(RuntimeError):
    """All reset stages were attempted; result records successful commands."""

    def __init__(self, result):
        self.result = result
        super().__init__('B0 abort/reset incomplete: ' + '; '.join(result['errors']))


class _BoundedReceiveDMA:
    """AXI DMA simple-mode S2MM, without PYNQ's unbounded polling loops.

    All deadlines bound software polling only. An AXI MMIO transaction itself
    can stall on a broken hardware bus; Python cannot recover such a bus lock.
    The bundled HWH has SG disabled and a 26-bit transfer length register.
    """

    def __init__(self, mmio, max_size, address_width=64, timeout_s=0.5):
        self.mmio = mmio
        self._max_size = int(max_size)
        self.address_width = int(address_width)
        self.timeout_s = timeout_s
        self._active_buffer = None
        self._expected_bytes = 0
        self.transferred = 0

    def _poll(self, predicate, message, timeout_s=None, stop_flag=None):
        deadline = time.monotonic() + (self.timeout_s if timeout_s is None else timeout_s)
        while True:
            if stop_flag is not None and stop_flag.is_set():
                raise AcquisitionCancelled('Acquisition stopped; incomplete scan discarded.')
            if predicate():
                return
            if time.monotonic() >= deadline:
                raise TimeoutError(message)
            time.sleep(0.001)

    def reset(self):
        self.mmio.write(0x30, 4)
        self._poll(lambda: not self.mmio.read(0x30) & 4,
                   'DMA reset timed out; verify the ADC/stream clock before retrying.')
        self.stop()

    def start(self):
        self.mmio.write(0x30, 1)
        self._poll(lambda: not self.mmio.read(0x34) & 1, 'DMA start timed out.')

    def stop(self):
        self.mmio.write(0x30, 0)
        self._poll(lambda: bool(self.mmio.read(0x34) & 1), 'DMA halt timed out; buffer retained.')
        self._active_buffer = None

    def transfer(self, buffer, nbytes=None):
        size = int(buffer.nbytes if nbytes is None else nbytes)
        if size <= 0 or size > self._max_size or size > buffer.nbytes:
            raise ValueError('DMA transfer length is outside the configured bounds.')
        address = int(buffer.physical_address)
        if address % 8 or size % 8:
            raise ValueError('DMA requires an aligned 64-bit interleaved receive buffer.')
        if address + size > (1 << self.address_width):
            raise ValueError('Receive buffer is outside the DMA address range.')
        if self._active_buffer is not None:
            raise RuntimeError('DMA receive transfer is already active.')
        self.start()
        # Flush CPU dirty cache lines (e.g. a previous fill) before DMA writes.
        buffer.flush()
        self._active_buffer = buffer
        self._expected_bytes = size
        self.mmio.write(0x48, address & 0xFFFFFFFF)
        self.mmio.write(0x4C, address >> 32)
        self.mmio.write(0x58, size)

    def wait(self, *, timeout_s, stop_flag=None):
        def complete():
            status = self.mmio.read(0x34)
            if status & 0x770:
                raise RuntimeError(f'DMA receive error (status 0x{status:08x}).')
            return bool(status & 2)
        self._poll(complete, 'DMA receive timed out; check RX triggers and stream clock.',
                   timeout_s, stop_flag)
        self._active_buffer.invalidate()
        self.transferred = self.mmio.read(0x58)
        self._active_buffer = None
        if self.transferred != self._expected_bytes:
            raise RuntimeError(f'DMA received {self.transferred} bytes; expected {self._expected_bytes}.')

# ── Bitstream resolution ─────────────────────────────────────────────────────────
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))


def _resolve_bitfile(bitfile: str) -> str:
    """Locate the .bit file by trying several candidate locations.

    The companion .hwh must sit next to the .bit; PYNQ finds it automatically.
    Search order:
        1. The path as given (absolute or relative to cwd).
        2. Next to this module (src_v3_9/).
    """
    if os.path.isabs(bitfile) and os.path.exists(bitfile):
        return bitfile
    name = os.path.basename(bitfile)
    candidates = [
        bitfile,
        os.path.join(_THIS_DIR, name),
    ]
    for cand in candidates:
        if os.path.exists(cand):
            return cand
    raise FileNotFoundError(f'Missing v2.0 overlay: {bitfile}. Install the matching .bit/.hwh pair.')


def _validate_hwh(bitfile: str) -> None:
    """Reject old or incompatible metadata before downloading any bitstream."""
    hwh = os.path.splitext(bitfile)[0] + '.hwh'
    if not os.path.isfile(hwh):
        raise FileNotFoundError(f'Missing hardware metadata: {hwh}')
    root = ET.parse(hwh).getroot()
    module = next((m for m in root.iter('MODULE')
                   if m.get('INSTANCE') == 'fpga_pulse_generator_0'), None)
    if module is None or module.get('VLNV') != 'uni-stuttgart.de:user:fpga_pulse_generator:4.1':
        raise RuntimeError('This GUI requires Unified_NMR_v2.0 with PulseGen 4.1, instance fpga_pulse_generator_0.')
    params = {p.get('NAME'): p.get('VALUE') for p in module.iter('PARAMETER')}
    expected = {'C_GRADIENT_DAC_WIDTH': '12', 'C_S00_AXI_ADDR_WIDTH': '7',
                'C_S00_AXI_DATA_WIDTH': '32'}
    if any(params.get(k) != v for k, v in expected.items()):
        raise RuntimeError(f'PulseGen hardware parameters do not match v2.0: expected {expected}.')


# ── Module-level singleton ───────────────────────────────────────────────────────
_overlay_instance: "MRIOverlay | None" = None


def get_overlay() -> "MRIOverlay":
    """Return the module-level singleton, creating (but NOT initialising) it if needed."""
    global _overlay_instance
    if _overlay_instance is None:
        _overlay_instance = MRIOverlay()
    return _overlay_instance


# ────────────────────────────────────────────────────────────────────────────────
# MRI_spi — HV NMR chip SPI controller
# Faithful replication of the MRI_spi class defined in MRI_V5_TypeTSE_3_0.ipynb
# ────────────────────────────────────────────────────────────────────────────────
class MRI_spi:
    """SPI configuration controller for Heiko's HV NMR chip."""

    def __init__(self, ip):
        self.ip = ip
        self.Address_register_SPI_data = tuple(x * 4 for x in (0, 2))  # (0, 8)
        self.Address_register_start    = 1 * 4   # 4
        self.Address_register_done     = 3 * 4   # 12
        self.register_width = 32

        # Bit positions of each SPI sub-field within the 54-bit SPI word
        self.sub_addr_array = [
            0,   # Sub_Address_SPI_pll_en
            1,   # Sub_Address_SPI_gain
            2,   # Sub_Address_SPI_skip_mixer
            3,   # Sub_Address_SPI_prescaler_pll (2 bits)
            5,   # Sub_Address_SPI_N_divider_pll (5 bits)
            10,  # Sub_Address_SPI_prescaler_tx_logic (2 bits)
            12,  # Sub_Address_SPI_tx_shortening_counter (8 bits)
            20,  # Sub_Address_SPI_deadtime_hs_p (4 bits, spans reg boundary)
            24,  # Sub_Address_SPI_deadtime_ls_p
            28,  # Sub_Address_SPI_deadtime_hs_n
            32,  # Sub_Address_SPI_deadtime_ls_n
            36,  # Sub_Address_SPI_deadtime_comp_p
            40,  # Sub_Address_SPI_deadtime_comp_n
            44,  # Sub_Address_SPI_delay_p
            48,  # Sub_Address_SPI_delay_n
            52,  # Sub_Address_SPI_amplifier_reset
            53,  # Sub_Address_SPI_pll_or_spi_output
            54,  # Sub_Address_SPI_ls
        ]

        # Named sub-address indices
        self.Sub_Address_SPI_pll_en                = 0
        self.Sub_Address_SPI_gain                  = 1
        self.Sub_Address_SPI_skip_mixer            = 2
        self.Sub_Address_SPI_prescaler_pll         = 3
        self.Sub_Address_SPI_N_divider_pll         = 4
        self.Sub_Address_SPI_prescaler_tx_logic    = 5
        self.Sub_Address_SPI_tx_shortening_counter = 6
        self.Sub_Address_SPI_deadtime_hs_p         = 7
        self.Sub_Address_SPI_deadtime_ls_p         = 8
        self.Sub_Address_SPI_deadtime_hs_n         = 9
        self.Sub_Address_SPI_deadtime_ls_n         = 10
        self.Sub_Address_SPI_deadtime_comp_p       = 11
        self.Sub_Address_SPI_deadtime_comp_n       = 12
        self.Sub_Address_SPI_delay_p               = 13
        self.Sub_Address_SPI_delay_n               = 14
        self.Sub_Address_SPI_amplifier_reset       = 15
        self.Sub_Address_SPI_pll_or_spi_output     = 16
        self.Sub_Address_SPI_ls                    = 17

        # Default SPI parameters (spi_init_cmd defaults)
        self.pll_flag              = 1
        self.gain_flag             = 0    # 0 = gain on
        self.mixer_flag            = 0    # 0 = mixer on
        self.pll_prescaler         = 2
        self.N_divider             = 0
        self.prescaler_tx_logic    = 3
        self.tx_shortening_counter = 250
        self.deadtime_hs_p         = 12
        self.deadtime_ls_p         = 12
        self.deadtime_hs_n         = 12
        self.deadtime_ls_n         = 12
        self.deadtime_comp_p       = 12
        self.deadtime_comp_n       = 12
        self.delay_p               = 1
        self.delay_n               = 1

    # ── Register helpers ──────────────────────────────────────────────────────
    def read_register(self, address):
        return self.ip.read(address)

    def write_register(self, address, val):
        return self.ip.write(address, val)

    def clear_register(self):
        self.ip.write(self.Address_register_SPI_data[0], 0)
        self.ip.write(self.Address_register_SPI_data[1], 0)
        self.ip.write(self.Address_register_start, 0)
        self.ip.write(self.Address_register_done, 0)

    # ── Sub-address read/write ─────────────────────────────────────────────────
    def read_spi_sub_address(self, sub_address):
        cur = (self.ip.read(self.Address_register_SPI_data[1])
               + 2 ** 32 * self.ip.read(self.Address_register_SPI_data[0]))
        length = 1 if sub_address == 17 else (
            self.sub_addr_array[sub_address + 1] - self.sub_addr_array[sub_address])
        return (cur >> (9 + self.sub_addr_array[sub_address])) % (2 ** length)

    def write_spi_sub_address(self, sub_address, set_val):
        address = (self.Address_register_SPI_data[0]
                   if self.sub_addr_array[sub_address] > 22
                   else self.Address_register_SPI_data[1])
        cur_0 = self.read_register(self.Address_register_SPI_data[0])
        cur_2 = self.read_register(self.Address_register_SPI_data[1])

        if sub_address == self.Sub_Address_SPI_deadtime_hs_p:
            # Special: spans register 0 and register 2
            if set_val >= 8:
                masked    = cur_0 & (2 ** self.register_width - 2)
                result_0  = masked | 1
                set_val  -= 8
            else:
                result_0  = cur_0 & (2 ** self.register_width - 2)
            self.ip.write(self.Address_register_SPI_data[0], result_0)
            max_val  = 7
            set_val  = min(set_val, max_val)
            masked   = cur_2 & (2 ** self.register_width - 1 - (max_val << 29))
            self.ip.write(self.Address_register_SPI_data[1], masked | (set_val << 29))
        else:
            length  = 1 if sub_address == 17 else (
                self.sub_addr_array[sub_address + 1] - self.sub_addr_array[sub_address])
            max_val = 2 ** length - 1
            set_val = min(set_val, max_val)
            if address == self.Address_register_SPI_data[1]:
                masked   = cur_2 & (2 ** self.register_width - 1
                                    - (max_val << (self.sub_addr_array[sub_address] + 9)))
                self.ip.write(address, masked | (set_val << (self.sub_addr_array[sub_address] + 9)))
            else:
                masked   = cur_0 & (2 ** self.register_width - 1
                                    - (max_val << (self.sub_addr_array[sub_address] - 23)))
                self.ip.write(address, masked | (set_val << (self.sub_addr_array[sub_address] - 23)))

    # ── Register 1: start trigger ─────────────────────────────────────────────
    def spi_write_start(self, val):
        self.ip.write(self.Address_register_start, val)

    # ── Per-field write helpers ───────────────────────────────────────────────
    def spi_write_pll_en(self, val):
        self.write_spi_sub_address(self.Sub_Address_SPI_pll_en, val)

    def spi_write_gain(self, val):
        self.write_spi_sub_address(self.Sub_Address_SPI_gain, val)

    def spi_write_skip_mixer(self, val):
        self.write_spi_sub_address(self.Sub_Address_SPI_skip_mixer, val)

    def spi_write_prescaler_pll(self, val):
        self.write_spi_sub_address(self.Sub_Address_SPI_prescaler_pll, val)

    def spi_write_N_divider_pll(self, val):
        self.write_spi_sub_address(self.Sub_Address_SPI_N_divider_pll, val)

    def spi_write_prescaler_tx_logic(self, val):
        self.write_spi_sub_address(self.Sub_Address_SPI_prescaler_tx_logic, val)

    def spi_write_tx_shortening_counter(self, val):
        self.write_spi_sub_address(self.Sub_Address_SPI_tx_shortening_counter, val)

    def spi_write_deadtime_hs_p(self, val):
        self.write_spi_sub_address(self.Sub_Address_SPI_deadtime_hs_p, val)

    def spi_write_deadtime_ls_p(self, val):
        self.write_spi_sub_address(self.Sub_Address_SPI_deadtime_ls_p, val)

    def spi_write_deadtime_hs_n(self, val):
        self.write_spi_sub_address(self.Sub_Address_SPI_deadtime_hs_n, val)

    def spi_write_deadtime_ls_n(self, val):
        self.write_spi_sub_address(self.Sub_Address_SPI_deadtime_ls_n, val)

    def spi_write_deadtime_comp_p(self, val):
        self.write_spi_sub_address(self.Sub_Address_SPI_deadtime_comp_p, val)

    def spi_write_deadtime_comp_n(self, val):
        self.write_spi_sub_address(self.Sub_Address_SPI_deadtime_comp_n, val)

    def spi_write_delay_p(self, val):
        self.write_spi_sub_address(self.Sub_Address_SPI_delay_p, val)

    def spi_write_delay_n(self, val):
        self.write_spi_sub_address(self.Sub_Address_SPI_delay_n, val)

    def spi_write_amplifier_reset(self, val):
        self.write_spi_sub_address(self.Sub_Address_SPI_amplifier_reset, val)

    # ── Per-field read helpers ────────────────────────────────────────────────
    def spi_read_pll_en(self):        return self.read_spi_sub_address(self.Sub_Address_SPI_pll_en)
    def spi_read_gain(self):          return self.read_spi_sub_address(self.Sub_Address_SPI_gain)
    def spi_read_skip_mixer(self):    return self.read_spi_sub_address(self.Sub_Address_SPI_skip_mixer)
    def spi_read_prescaler_pll(self): return self.read_spi_sub_address(self.Sub_Address_SPI_prescaler_pll)
    def spi_read_N_divider_pll(self): return self.read_spi_sub_address(self.Sub_Address_SPI_N_divider_pll)
    def spi_read_prescaler_tx_logic(self):     return self.read_spi_sub_address(self.Sub_Address_SPI_prescaler_tx_logic)
    def spi_read_tx_shortening_counter(self):  return self.read_spi_sub_address(self.Sub_Address_SPI_tx_shortening_counter)
    def spi_read_deadtime_hs_p(self):  return self.read_spi_sub_address(self.Sub_Address_SPI_deadtime_hs_p)
    def spi_read_deadtime_ls_p(self):  return self.read_spi_sub_address(self.Sub_Address_SPI_deadtime_ls_p)
    def spi_read_deadtime_hs_n(self):  return self.read_spi_sub_address(self.Sub_Address_SPI_deadtime_hs_n)
    def spi_read_deadtime_ls_n(self):  return self.read_spi_sub_address(self.Sub_Address_SPI_deadtime_ls_n)
    def spi_read_deadtime_comp_p(self): return self.read_spi_sub_address(self.Sub_Address_SPI_deadtime_comp_p)
    def spi_read_deadtime_comp_n(self): return self.read_spi_sub_address(self.Sub_Address_SPI_deadtime_comp_n)
    def spi_read_delay_p(self):   return self.read_spi_sub_address(self.Sub_Address_SPI_delay_p)
    def spi_read_delay_n(self):   return self.read_spi_sub_address(self.Sub_Address_SPI_delay_n)
    def spi_read_amplifier_reset(self): return self.read_spi_sub_address(self.Sub_Address_SPI_amplifier_reset)

    # ── Three-phase SPI initialisation ────────────────────────────────────────
    def spi_init_cmd(self):
        """Send three-phase SPI init sequence to Heiko's HV chip."""
        import time

        def _send(reset_val):
            self.clear_register()
            self.spi_write_pll_en(self.pll_flag)
            self.spi_write_gain(self.gain_flag)
            self.spi_write_skip_mixer(self.mixer_flag)
            self.spi_write_prescaler_pll(self.pll_prescaler)
            self.spi_write_N_divider_pll(self.N_divider)
            self.spi_write_prescaler_tx_logic(self.prescaler_tx_logic)
            self.spi_write_tx_shortening_counter(self.tx_shortening_counter)
            self.spi_write_deadtime_hs_p(self.deadtime_hs_p)
            self.spi_write_deadtime_ls_p(self.deadtime_ls_p)
            self.spi_write_deadtime_hs_n(self.deadtime_hs_n)
            self.spi_write_deadtime_ls_n(self.deadtime_ls_n)
            self.spi_write_deadtime_comp_p(self.deadtime_comp_p)
            self.spi_write_deadtime_comp_n(self.deadtime_comp_n)
            self.spi_write_delay_p(self.delay_p)
            self.spi_write_delay_n(self.delay_n)
            self.spi_write_amplifier_reset(reset_val)
            self.spi_write_start(1)
            time.sleep(1)

        _send(1)   # First: amplifier_reset = 1
        _send(0)   # Second: amplifier_reset = 0
        _send(0)   # Third: amplifier_reset = 0


# ────────────────────────────────────────────────────────────────────────────────
# MRIOverlay — lazy-loading overlay singleton
# ────────────────────────────────────────────────────────────────────────────────
class MRIOverlay:
    """
    Lazy-loading wrapper around pynq.Overlay for the local MRI bitstream.

    Call init() once (from the notebook or the GUI 'Initialise FPGA' button).
    After that, all attributes are safe to use.
    """

    DEFAULT_BITFILE = 'Unified_NMR_v2.0.bit'
    ADC_MODE        = 9
    DEFAULT_CLOCK_DIV = 100   # 100 MHz / 100 = 1 MHz sampling

    # ── Tracing (osci) register offsets ──────────────────────────────────────
    C_ENABLE_CMD                        = 0  * 4
    C_SINGLE_SHOT_CMD                   = 1  * 4
    C_SELECT_ANALOG_TRIGGER_CHANNEL_CMD = 2  * 4
    C_SET_ANALOG_TRIGGER_RISING_EDGE    = 3  * 4
    C_SET_ANALOG_TRIGGER_FALLING_EDGE   = 4  * 4
    C_BIN_CH_RE_TRIG_EN_CMD             = 5  * 4
    C_BIN_CH_FE_TRIG_EN_CMD             = 6  * 4
    C_ARM_CMD                           = 7  * 4
    C_SET_NR_SAMPLES_CMD                = 8  * 4
    C_CLOCK_STEP_SIZE_CMD               = 9  * 4
    C_SET_TRIGGER_DELAY_CMD             = 10 * 4
    C_SELECT_READ_MEMORY_CMD            = 11 * 4
    C_SET_CURRENT_READ_ADDRESS_CMD      = 12 * 4
    C_READ_DATA                         = 13 * 4
    C_READ_BUSY_SIGNAL_CMD              = 19 * 4
    C_READ_READY_SIGNAL_CMD             = 20 * 4
    C_SET_STREAM_NR_RX_PULSE            = 25 * 4
    C_START_STREAM                      = 26 * 4
    C_TYPE_STREAM                       = 27 * 4
    C_REST_SAMPLES                      = 28 * 4
    C_READ_STREAM_BUSY                  = 29 * 4

    def __init__(self):
        self._initialized = False
        # IP handles — set by init()
        self.ol        = None
        self.pulse_gen = None   # fpga_pulse_generator_0
        self.osci      = None   # fpga_tracing_0
        self.chip_conf = None   # fpga_nmr_chip_config_0
        self.adc0      = None   # fpga_ADC_AD7960_0
        self.adc1      = None   # fpga_ADC_AD7960_1
        self.da4       = None   # fpga_mri_gradient_co_0
        self.shim_ip   = None   # fpga_pmod_da4_a1_0
        self.dma       = None   # axi_dma_0
        self.dma_send  = None
        self.dma_recv  = None
        self.spi       = None   # MRI_spi instance
        self.output_buffer_0 = None
        self.output_buffer_1 = None
        self._alloc_size: int = 0
        self._dma_faulted = False
        self._gradient_stream_suspended = False
        # Tracing config (updated by GUI)
        self.clock_div  = self.DEFAULT_CLOCK_DIV
        self.nr_samples = 200000

    @property
    def initialized(self) -> bool:
        return self._initialized

    # ── Main init ─────────────────────────────────────────────────────────────
    @guarded_task('Initialise FPGA')
    def init(self, bitfile: str = None) -> None:
        """
        Load overlay and initialise all IPs.
        Must be called once before any experiment.
        All pynq imports happen here so the module is safe to import on non-PYNQ hosts.
        """
        bf = bitfile or self.DEFAULT_BITFILE
        bf = _resolve_bitfile(bf)
        _validate_hwh(bf)
        # Quiesce the old IP before downloading, and drop stale MMIO drivers.
        self.close()
        from pynq import Overlay
        print(f"[mri_overlay] Loading overlay: {bf}")
        self.ol = Overlay(bf)
        print("[mri_overlay] Overlay loaded.")

        # ── IP handles ──────────────────────────────────────────────────────
        self.pulse_gen = self.ol.fpga_pulse_generator_0
        fpga_mri.validate_hardware(self.pulse_gen)
        fpga_mri._disable(self.pulse_gen)
        self.osci      = self.ol.fpga_tracing_0
        self.chip_conf = self.ol.fpga_nmr_chip_config_0
        self.adc0      = self.ol.fpga_ADC_AD7960_0
        self.adc1      = self.ol.fpga_ADC_AD7960_1
        self.da4       = self.ol.fpga_mri_gradient_co_0
        self.shim_ip   = self.ol.fpga_pmod_da4_a1_0
        # DMA MMIO bring-up is last. Its reset needs the stream clock; our
        # adapter has a finite deadline and never instantiates PYNQ's DMA driver.
        
        
        # ── ADC configuration ────────────────────────────────────────────────
        self.adc0.write(0x0, self.ADC_MODE)
        self.adc1.write(0x0, self.ADC_MODE)
        print("[mri_overlay] ADCs configured (mode 9).")
        
        
        # ── Gradient DAC ─────────────────────────────────────────────────────
        self.da4.write(16,0)
        self._da4_reset()
        self._da4_init_internal_ref()
        self.da4_setall(0)
        
        self.da4.write(16,1)
        print("[mri_overlay] Gradient DAC initialised.")

        # ── Shim DAC ─────────────────────────────────────────────────────────
        self._shim_da4_reset()
        self._shim_da4_init_internal_ref()
        self.shim_da4_setall(0)
        print("[mri_overlay] Shim DAC initialised.")
        # raise ValueError("DEBUG HALT")

        # ── Tracing (osci) default config ────────────────────────────────────
        self.osci_trigger_delay(4292870144)
        # self.osci_trigger_delay( -2**(26-1)+ 1 )
        # self.osci_trigger_delay(0)
        self.osci.write(self.C_BIN_CH_RE_TRIG_EN_CMD, 1)
        self.osci_clock_step_size(self.clock_div)
        self.osci_set_nr_samples(self.nr_samples)
        self.osci_set_stream_nr_rx_pulse(1)
        
        self.osci_type_stream(0)       # 0 arm mode, 1 single-shot mode
        # self.osci_enable()
        print("[mri_overlay] Tracing (osci) configured.")

        # ── SPI / HV chip init ───────────────────────────────────────────────
        # Done BEFORE the DMA is brought up: spi_init_cmd() configures the
        # analog chip / PLL that generates the ADC sampling (AXI4-Stream) clock.
        # The DMA reset can only complete once this clock is running.
        self.spi = MRI_spi(self.chip_conf)
        # self.spi.spi_init_cmd()
        # time.sleep(1)
        print("[mri_overlay] SPI handle ready; automatic PLL programming remains disabled.")
        
        # raise ValueError("DEBUG HALT")
        # ── DMA bring-up (LAST — stream clock must be alive) ──────────────────
        self._ensure_dma()

        # ── Allocate default buffers ──────────────────────────────────────────
        default_alloc = self.nr_samples * 2   # 2 channels interleaved
        self._alloc_buffers(default_alloc)
        print(f"[mri_overlay] Buffers allocated: {default_alloc} × int32.")

        self._initialized = True
        print("[mri_overlay] ✔ Hardware fully initialised.")

    # ── DMA management ────────────────────────────────────────────────────────
    def _ensure_dma(self) -> None:
        """Obtain raw MMIO only, then bounded reset after stream-clock setup."""
        if self._dma_faulted:
            raise RuntimeError('DMA did not halt safely; close/reinitialise hardware before acquisition.')
        if self.dma is not None:
            return
        from pynq import MMIO
        info = self.ol.ip_dict['axi_dma_0']
        params = {key.lower(): value for key, value in info.get('parameters', {}).items()}
        if int(params.get('c_include_sg', 0)) != 0:
            raise RuntimeError('Only simple-mode AXI DMA is supported by this acquisition path.')
        bits = int(params.get('c_sg_length_width', 26))
        address_width = int(params.get('c_m_axi_s2mm_addr_width', 32))
        if (int(params.get('c_micro_dma', 0)) != 0 or
                int(params.get('c_m_axi_s2mm_data_width', 64)) != 64):
            raise RuntimeError('Expected a standard 64-bit S2MM DMA datapath.')
        mmio = MMIO(info['phys_addr'], info.get('addr_range', 65536))
        receiver = _BoundedReceiveDMA(mmio, min((1 << bits) - 1, MAX_DMA_BYTES), address_width)
        receiver.reset()
        self.dma_recv = receiver
        self.dma_send = None
        self.dma = SimpleNamespace(mmio=mmio, recvchannel=receiver)
        print('[mri_overlay] Bounded receive DMA ready.')

    def _halt_dma(self):
        if self.dma_recv is None:
            return
        try:
            self.dma_recv.stop()
            if self.dma_recv.mmio.read(0x34) & 0x770:
                # DMA error flags survive a run/stop toggle; reset before reuse.
                self.dma_recv.reset()
        except Exception:
            try:
                self.dma_recv.reset()
            except Exception:
                self._dma_faulted = True
                raise
        self._dma_faulted = False

    def _release_buffers(self):
        if self._dma_faulted or (self.dma_recv is not None and
                                self.dma_recv._active_buffer is not None):
            raise RuntimeError('Cannot release a buffer while DMA may still own it.')
        if self.output_buffer_0 is not None:
            self.output_buffer_0.freebuffer()
        self.output_buffer_0 = None
        self.output_buffer_1 = None  # Compatibility attribute; never allocated.
        self._alloc_size = 0

    @guarded_task('Release idle DMA buffer')
    def release_idle_buffer(self):
        """Release CMA without unloading the overlay or changing DAC outputs."""
        if self._dma_faulted or (self.dma_recv is not None and
                                self.dma_recv._active_buffer is not None):
            raise RuntimeError('DMA is active or faulted; idle buffer release refused.')
        self._halt_dma()
        self._release_buffers()

    @guarded_task('Close FPGA resources')
    def close(self):
        """Halt before freeing CMA. Does not write any shim/gradient DAC value."""
        self._initialized = False
        if self.pulse_gen is not None:
            fpga_mri._disable(self.pulse_gen)
        if self.osci is not None:
            self.osci_terminate_stream()
        self._halt_dma()  # Failure deliberately retains buffer and old handles.
        self._release_buffers()
        self.dma = self.dma_recv = self.dma_send = None
        self.ol = self.pulse_gen = self.osci = self.chip_conf = None
        self.adc0 = self.adc1 = self.da4 = self.shim_ip = self.spi = None
        self._gradient_stream_suspended = False

    @guarded_task('Stop B0 mapping and zero all outputs')
    def abort_mapping_zero_outputs(self):
        """Explicit B0 abort: command all gradient and shim DAC outputs to zero.

        The six XYZ signal/reference outputs use gradient DAC addresses 0..5;
        broadcast address 15 also zeros its two unused outputs. A separate
        broadcast resets all eight shim DACs. No physical DAC readback exists.
        Manual SPI mode remains selected until the next deliberate acquisition.
        Each cleanup stage is attempted even if another stage reports failure.
        """
        if not self.initialized:
            return {'status': 'simulated', 'gradient_zero_commanded': False,
                    'shim_zero_commanded': False,
                    'hardware_readback': False, 'errors': [],
                    'message': 'Local simulation reset; no FPGA DAC write was performed.'}
        errors = []

        def attempt(label, function):
            try:
                function()
                return True
            except Exception as exc:
                errors.append(f'{label}: {exc}')
                return False

        attempt('Stop pulse generator', lambda: fpga_mri._disable(self.pulse_gen))
        attempt('Terminate RX stream', self.osci_terminate_stream)
        attempt('Halt DMA', self._halt_dma)

        def zero_outputs():
            if self.da4 is None:
                raise RuntimeError('Gradient DAC IP is unavailable.')
            # The FPGA serial engines have no busy/readback AXI register.
            # Let the last full stream update drain before changing the SPI mux.
            time.sleep(5e-6)
            self._gradient_stream_suspended = True
            self.da4.write(0x10, 0)  # Stream SPI is disconnected from output pins.
            time.sleep(5e-6)
            self.da4_setall(0)      # Command 3, broadcast address F, voltage 0.
            time.sleep(5e-6)

        zero_commanded = attempt('Command gradient zero', zero_outputs)

        def zero_shims():
            if self.shim_ip is None:
                raise RuntimeError('Shim DAC IP is unavailable.')
            self.shim_da4_setall(0)
            time.sleep(5e-6)

        shim_zero_commanded = attempt('Command shim zero', zero_shims)
        result = {'status': 'partial_failure' if errors else 'commanded',
                'gradient_zero_commanded': zero_commanded,
                'shim_zero_commanded': shim_zero_commanded,
                'hardware_readback': False, 'errors': errors,
                'message': ('Gradient and shim zero commands sent; no hardware readback.'
                            if zero_commanded and shim_zero_commanded else
                            'Some zero commands could not be completed; inspect errors.')}
        if errors:
            raise MappingAbortError(result)
        return result

    # ── Buffer management ─────────────────────────────────────────────────────
    def _alloc_buffers(self, alloc_size: int) -> None:
        """Allocate a single bounded receive buffer, after verified DMA halt."""
        import numpy as np
        from pynq import allocate
        alloc_size = int(alloc_size)
        if alloc_size <= 0 or alloc_size * 4 > MAX_DMA_BYTES:
            raise MemoryError('DMA receive allocation exceeds the 32 MiB limit.')
        self._halt_dma()
        self._release_buffers()
        check_dma_budget(alloc_size * 4)
        self.output_buffer_0 = allocate(shape=(alloc_size,), dtype=np.int32)
        self._alloc_size = alloc_size

    @guarded_task('Allocate DMA buffer')
    def ensure_buffers(self, alloc_size: int) -> None:
        """Reuse capacity; exact transfer length is set separately for each scan."""
        alloc_size = int(alloc_size)
        if alloc_size <= 0 or alloc_size * 4 > MAX_DMA_BYTES:
            raise MemoryError('DMA receive allocation exceeds the 32 MiB limit.')
        if self._dma_faulted:
            raise RuntimeError('DMA is faulted; buffer cannot be reused.')
        if alloc_size > self._alloc_size or self.output_buffer_0 is None:
            self._alloc_buffers(alloc_size)

    # ── Tracing (osci) helpers ────────────────────────────────────────────────
    def osci_enable(self):
        self.osci.write(self.C_ENABLE_CMD, 1)

    def osci_disable(self):
        self.osci.write(self.C_ENABLE_CMD, 0)

    def osci_trigger_delay(self, val: int):
        self.osci.write(self.C_SET_TRIGGER_DELAY_CMD, val)

    def osci_clock_step_size(self, val: int):
        """Set clock divider (100 MHz / val = sampling rate)."""
        self.clock_div = val
        self.osci.write(self.C_CLOCK_STEP_SIZE_CMD, val)

    def osci_set_nr_samples(self, val: int):
        self.nr_samples = val
        self.osci.write(self.C_SET_NR_SAMPLES_CMD, val)

    def osci_set_stream_nr_rx_pulse(self, val: int):
        self.osci.write(self.C_SET_STREAM_NR_RX_PULSE, val)

    def osci_start_stream(self):
        self.osci.write(self.C_START_STREAM, 1)

    def osci_terminate_stream(self):
        self.osci.write(self.C_START_STREAM, 0)

    def osci_type_stream(self, val: int):
        """Set stream trigger mode: 0 arm, 1 single-shot."""
        self.osci.write(self.C_TYPE_STREAM, val)

    def osci_dig_trigger_ris(self, val: int):
        self.osci.write(self.C_BIN_CH_RE_TRIG_EN_CMD, val)

    def osci_dig_trigger_fal(self, val: int):
        self.osci.write(self.C_BIN_CH_FE_TRIG_EN_CMD, val)
        


    # ── Gradient DAC (da4 = fpga_mri_gradient_co_0) ───────────────────────────
    def _da4_reset(self):
        da4 = self.da4
        da4.write(16, 0b0000)
        da4.write(4,  0b0111)   # reset command
        da4.write(8,  0b0000)
        da4.write(12, 0b0000)
        da4.write(20, 0b0000)
        da4.write(0,  0b0001)

    def _da4_init_internal_ref(self):
        da4 = self.da4
        da4.write(4,  0b1000)   # internal reference command
        da4.write(8,  0b0000)
        da4.write(12, 0b0000)
        da4.write(20, 0b0001)
        da4.write(0,  0b0001)

    def da4_set(self, chn: int, value: int):
        """Write a 12-bit value to one gradient DAC channel."""
        da4 = self.da4
        da4.write(4,  0b0011)
        da4.write(8,  chn)
        da4.write(12, value)
        da4.write(20, 0)
        da4.write(0,  1)

    def da4_setall(self, value: int):
        """Write the same 12-bit value to all gradient DAC channels."""
        da4 = self.da4
        da4.write(4,  0b0011)
        da4.write(8,  0b1111)
        da4.write(12, value)
        da4.write(20, 0)
        da4.write(0,  1)

    # ── Shim DAC (shim_ip = fpga_pmod_da4_a1_0) ──────────────────────────────
    def _shim_da4_reset(self):
        shim = self.shim_ip
        shim.write(4,  0b0111)   # reset command
        shim.write(16, 0b0001)
        shim.write(0,  0b0001)

    def _shim_da4_init_internal_ref(self):
        shim = self.shim_ip
        shim.write(4,  0b1000)   # internal reference command
        shim.write(16, 0b0001)
        shim.write(0,  0b0001)

    def shim_da4_set(self, chn: int, value: int):
        """Write a 12-bit value to one shim DAC channel."""
        shim = self.shim_ip
        shim.write(4,  0b0011)
        shim.write(8,  chn)
        shim.write(12, value)
        shim.write(16, 0)
        shim.write(0,  1)

    def shim_da4_setall(self, value: int):
        """Write the same 12-bit value to all shim DAC channels."""
        shim = self.shim_ip
        shim.write(4,  0b0011)
        shim.write(8,  0b1111)
        shim.write(12, value)
        shim.write(16, 0)
        shim.write(0,  1)

    # ── Experiment acquire ────────────────────────────────────────────────────
    @guarded_task('Acquire hardware scan')
    def acquire(self, sequence_obj, nr_rx: int, nr_samples: int,
                clock_div: int = None, *, stop_flag=None, timeout_s=30.0) -> tuple:
        # Include RAM validation, DMA arming, execution and cleanup in the same
        # lock used by direct MRI_Sequence/MRI_Section programming APIs.
        with fpga_mri.PROGRAM_LOCK:
            return self._acquire_locked(sequence_obj, nr_rx, nr_samples, clock_div,
                                        stop_flag=stop_flag, timeout_s=timeout_s)

    def _acquire_locked(self, sequence_obj, nr_rx: int, nr_samples: int,
                        clock_div: int = None, *, stop_flag=None, timeout_s=30.0) -> tuple:
        """
        Run one DMA transfer + sequence start and return deinterleaved channels.

        Parameters
        ----------
        sequence_obj : fpga_mri.MRI_Sequence  (already written to pulse_gen)
        nr_rx        : int  — number of RX pulses (packages)
        nr_samples   : int  — samples per RX pulse
        clock_div    : int  — optional clock divider override

        Returns
        -------
        (ch0, ch1) : tuple of float64 numpy arrays in mV
        """
        import numpy as np

        if stop_flag is not None and stop_flag.is_set():
            raise AcquisitionCancelled('Acquisition stopped before arming DMA.')
        if not math.isfinite(float(timeout_s)) or not 0 < timeout_s <= 3600:
            raise ValueError('DMA timeout must be finite, positive and at most 3600 s.')
        if sequence_obj.ip is not self.pulse_gen:
            raise RuntimeError('Sequence belongs to a different overlay; program it again.')
        sequence_obj.validate_programmed()
        self._ensure_dma()

        if clock_div is not None and clock_div != self.clock_div:
            self.osci_clock_step_size(clock_div)

        nr_rx, nr_samples = int(nr_rx), int(nr_samples)
        if nr_rx <= 0 or nr_samples <= 0:
            raise ValueError('RX count and sample count must be positive.')
        alloc_size = nr_rx * nr_samples * 2   # 2 channels interleaved
        ensure_memory_budget(nr_rx * nr_samples * 64, label='Acquisition pipeline')
        self.ensure_buffers(alloc_size)

        self.osci_set_nr_samples(nr_samples)
        self.osci_set_stream_nr_rx_pulse(nr_rx)
        self.osci_type_stream(0)    # Preserve v3.8 acquisition arm mode 
        # DMA transfer
        deadline = time.monotonic() + timeout_s
        try:
            self.output_buffer_0[:alloc_size].fill(0)
            self.osci_terminate_stream()
            self.dma_recv.transfer(self.output_buffer_0, nbytes=alloc_size * 4)
            self.osci_start_stream()
            if stop_flag is not None and stop_flag.is_set():
                raise AcquisitionCancelled('Acquisition stopped before sequence start.')
            if self._gradient_stream_suspended:
                # Do not reconnect a possibly still-active stream source after
                # a previous abort reported a pulse-generator stop failure.
                fpga_mri._disable(self.pulse_gen)
                time.sleep(5e-6)
                self.da4.write(0x10, 1)
                self._gradient_stream_suspended = False
            sequence_obj.start_sequence()
            self.dma_recv.wait(timeout_s=max(0, deadline - time.monotonic()), stop_flag=stop_flag)
            # RX may finish before the gradient rewind/tail. Let the complete
            # sequence run on success; cancellation interrupts it immediately.
            self.dma_recv._poll(
                lambda: not sequence_obj.ip.read(fpga_mri.C_GET_BUSY) & 1,
                'Sequence did not finish after RX.',
                max(0, deadline - time.monotonic()), stop_flag)
        finally:
            try:
                sequence_obj.stop_sequence()
            finally:
                try:
                    self.osci_terminate_stream()
                finally:
                    # Never free CMA until hardware halt is confirmed. A failed
                    # halt/reset marks the handle faulted and retains its buffer.
                    self._halt_dma()

        # Deinterleave (even = ch0, odd = ch1)
        n = nr_rx * nr_samples
        raw_ch0 = np.array(self.output_buffer_0[0:n * 2:2], dtype=np.float64)
        raw_ch1 = np.array(self.output_buffer_0[1:n * 2:2], dtype=np.float64)

        # ADC → mV conversion (18-bit ADC, ±2.5 V range, gain correction)
        adc_scale_0 = 5.11 / (2 ** 18) * 1000 / 1.263
        adc_scale_1 = 5.11 / (2 ** 18) * 1000 / 1.218
        raw_ch0 *= adc_scale_0
        raw_ch1 *= adc_scale_1
        return raw_ch0, raw_ch1
