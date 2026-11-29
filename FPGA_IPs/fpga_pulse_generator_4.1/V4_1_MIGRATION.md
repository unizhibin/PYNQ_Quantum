# FPGA Pulse Generator v4.1 migration

Version 4.1 is intentionally not bitstream- or register-map-compatible with
v4.0. Rebuild the Vivado block design output products and update software to
the offsets in `drivers/fpga_pulse_generator_v1_0/src/fpga_pulse_generator.h`.

## Section format

Each of the 2048 distributed-RAM sections contains 15 32-bit words (480 bits):

| Word | Field |
|---:|---|
| 0 | section type |
| 1 | delay |
| 2 | mux |
| 3 | DDS channel 0 phase |
| 4 | DDS channel 0 frequency |
| 5 | DDS channel 1 phase |
| 6 | DDS channel 1 frequency |
| 7 | DDS resetn |
| 8 | gradient X |
| 9 | gradient Y |
| 10 | gradient Z |
| 11 | gradient X reference |
| 12 | gradient Y reference |
| 13 | gradient Z reference |
| 14 | trigger mode |

The X/Y/Z sweep offsets, sweep-mode word, and three global sweep-step
registers no longer exist. Software must write the required gradient values
explicitly into every section.

## AXI4-Lite map

The interface is 32 words (128 bytes), so `C_S00_AXI_ADDR_WIDTH` is 7.
Registers 15, 16, 17, 18, 19, and 30 are read-only. Register 27 generates the
one-clock section-commit pulse when written.

| Register | Byte offset | Purpose |
|---:|---:|---|
| 0 | 0x00 | enable |
| 1 | 0x04 | number of sections |
| 2 | 0x08 | section write index |
| 3 | 0x0C | section type |
| 4 | 0x10 | delay |
| 5 | 0x14 | mux |
| 6 | 0x18 | repeat start |
| 7 | 0x1C | repeat end |
| 8 | 0x20 | cycle repetitions |
| 9 | 0x24 | experiment repetitions |
| 10 | 0x28 | DDS channel 0 phase |
| 11 | 0x2C | DDS channel 0 frequency |
| 12 | 0x30 | DDS channel 1 phase |
| 13 | 0x34 | DDS channel 1 frequency |
| 14 | 0x38 | DDS resetn |
| 15 | 0x3C | busy (read-only) |
| 16 | 0x40 | data ready (read-only) |
| 17 | 0x44 | DDS channel count (read-only) |
| 18 | 0x48 | section depth (read-only) |
| 19 | 0x4C | activity count = 15 (read-only) |
| 20 | 0x50 | LED |
| 21 | 0x54 | gradient X |
| 22 | 0x58 | gradient Y |
| 23 | 0x5C | gradient Z |
| 24 | 0x60 | gradient X reference |
| 25 | 0x64 | gradient Y reference |
| 26 | 0x68 | gradient Z reference |
| 27 | 0x6C | section commit |
| 28 | 0x70 | readback section index |
| 29 | 0x74 | readback word index |
| 30 | 0x78 | readback data (read-only) |
| 31 | 0x7C | trigger mode |

## Timing intent

The three-entry section cache remains register-based. A distributed-RAM
address and its valid bit first cross a narrow register boundary, then the
address is held for three complete clock cycles before the addressed 480-bit
section is committed to a cache slot. Section indices are 11 bits and the
section count is 12 bits, matching the 2048-section capacity. The packaged
implementation-only XDC declares the matching setup-3/hold-2 LUTRAM-read
relationship. Board clocks and I/O delays remain constraints of the enclosing
design.

Vivado 2023.1 routed the standalone IP for `xczu7ev-ffvc1156-2-e` at
300.030 MHz (3.333 ns) with WNS = 0.000 ns, TNS = 0.000 ns, WHS =
+0.010 ns, and no failing endpoints. This is a pass, but it has no reported
setup margin. The limiting path is the optional AXI software-readback path
from the section-index register through the 2048-entry LUTRAM read mux; it is
not the cache-to-CU pulse-output path. No false-path or readback multicycle
exception is used to conceal that result. Use the enclosing-design timing
report as sign-off, particularly if operation above 300 MHz is required.

The standalone DRC reports only the expected missing package-pin and I/O
standard constraints. Those board-specific constraints belong to the
enclosing block design/top-level XDC, not this reusable IP package.

## Packaged interfaces and VHDL library

The public Vivado interface identities are preserved for block-design
compatibility:

- `S00_AXI`: AXI4-Lite slave, 32 registers over a 128-byte address range.
- `M_AXIS_CONFIG_CH0`: AXI4-Stream master (`TDATA` + `TVALID`).
- `M_AXIS_CONFIG_CH1`: AXI4-Stream master (`TDATA` + `TVALID`).
- `M_AXIS_GRADIENT`: AXI4-Stream master (`TDATA` + `TVALID`).

For compatibility with the established block design, `S00_AXI_CLK` is
associated only with `S00_AXI` and `s00_axi_aresetn`. The three master streams
do not declare a clock domain. Their downstream `FREQ_HZ` metadata is instead
configured independently in the customization GUI. Defaults are 250 MHz for
both DDS configuration streams and 100 MHz for the gradient stream. These
values are interface metadata only: they do not create a clock, change the
100 MHz PulseGen RTL clock, or implement clock-domain crossing.

Every packaged VHDL source and testbench has logical library `work`;
`fpga_pulse_gen_pkg.vhd` is first in the synthesis and simulation file sets.
The logical library assignment does not require or create a duplicate physical
`src/work` directory.

## Verification

The packaged testbench set contains:

- `fpga_pulse_gen_if_top_tb_w5_watergate_config.vhd` for the full 90-event
  pulse/cache/trigger sequence.
- `fpga_pulse_generator_v4_1_axi_tb.vhd` for the compact AXI register map,
  section commit, gradient readback, and trigger-mode readback.
