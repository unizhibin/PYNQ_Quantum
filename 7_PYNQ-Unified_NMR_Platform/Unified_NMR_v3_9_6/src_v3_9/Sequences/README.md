# PulseGen 4.1 sequence format

Files contain JSON even with a `.txt` extension. Top-level objects are exactly
`ExpConfig` and `SectionConfig`. Section names are labels; `section_id` defines
execution order. IDs must be unique and contiguous from 0 to `nr_sections - 1`.
Input is copied and sorted before programming.

## Experiment fields

| Field | Meaning |
|---|---|
| `nr_sections` | Number of records; hardware capacity 2048 |
| `start_repeat_pointer` | First repeated section ID, inclusive |
| `end_repeat_pointer` | Last repeated section ID, inclusive |
| `cycle_repetition_number` | Executions of repeat window, integer ≥1 |
| `experiment_repetition_number` | Executions of full experiment, integer ≥1 |

Counts must fit unsigned 32-bit registers. Require `0 <= start <= end < nr_sections`.
Current RTL also needs `end < nr_sections - 1`: append a trailing delay outside
the repeat window. One-section sequences are therefore rejected. Large repetition
counts may produce impractical buffers and expanded timing lists in the inherited
experiment API; choose counts appropriate to memory and capture settings.

## Section fields and exact RAM layout

Every record also has `section_id`, which selects RAM and is not a RAM word.

| Word | JSON field | Units / accepted values | Staging offset |
|---:|---|---|---:|
| 0 | `section_type` | 0 TX, 1 RX, 2 delay | `0x0C` |
| 1 | `delay` | µs; `int(delay * 100)` clocks | `0x10` |
| 2 | `mux` | 0 or 1 | `0x14` |
| 3 | `phase_ch0` | Degrees modulo 360 | `0x28` |
| 4 | `frequency_ch0` | MHz, with ASIC divider compensation | `0x2C` |
| 5 | `phase_ch1` | Degrees modulo 360 | `0x30` |
| 6 | `frequency_ch1` | MHz, with ASIC divider compensation | `0x34` |
| 7 | `rstn` | DDS reset: 0 asserted, 1 released | `0x38` |
| 8 | `x_gradient` | Integer DAC code 0..4095 | `0x54` |
| 9 | `y_gradient` | Integer DAC code 0..4095 | `0x58` |
| 10 | `z_gradient` | Integer DAC code 0..4095 | `0x5C` |
| 11 | `x_ref` | Integer DAC code 0..4095 | `0x60` |
| 12 | `y_ref` | Integer DAC code 0..4095 | `0x64` |
| 13 | `z_ref` | Integer DAC code 0..4095 | `0x68` |
| 14 | `trigger_mode` | 0 none, 1 external, 2 modulation, 3 both | `0x7C` |

Only `trigger_mode` may be omitted; it defaults to 0. All fields must be finite
numbers; integer fields cannot be fractional or booleans. Unknown fields fail
except explicitly recognized inactive legacy sweep fields.

PulseGen runs at 100 MHz (10 ns). Fractional clocks are truncated. Accepted delay
range is 5..4294967295 clocks. Five clocks passed a focused RTL test; three clocks
provably outrun the cache. This bound does not guarantee downstream gradient-DAC
settling or minimum RF pulse widths.

DDS phase is `int((degrees % 360) * 2**32 / 360)`. Frequency is the retained
calibration `int(MHz * 100 * 171798 * 2)` and must fit unsigned 32 bits. **The ×2
is intentional: the ASIC IQ divider divides by two.** For example, 7.5 MHz gives
257697000. Do not remove ×2 because the DDS is clocked at 250 MHz; the historical
rounded constant is preserved as well.

Generated and bundled sequences use section 0 as a delay, `rstn=0`, and all six
gradient/reference DAC codes zero. This is not a hard validation requirement.
Its DDS/gradient/mux/reset configuration is not strobed by the current startup
state, so the stored zeros do not constitute a physical DAC-zero transaction.
Trigger bits are levels during a section. Consecutive asserted sections can
form a continuous high interval.

The user-specified gradient hardware contract is 5 µs per full update. A section
whose six-DAC vector changes must last at least 500 clocks, including changes
across repeat-window and experiment-repeat boundaries. The first executed
nonzero-ID section is treated as an update because startup DAC contents are
unknown. Same-vector RF/RX subdivisions retain the 5-clock PulseGen minimum.
These checks run before MMIO writes and do not clamp or repair user input.

`verification/gradient_startup_convention_migration.json` (from the release
root) records the bundled-file changes. In FID and the explicit TOCSY v2 file,
the first reference-setting delay increased from 2 to 5 µs; RF pulse durations
were preserved. No active gradient sweep is converted into a static substitute.

## Programming pipeline

1. Parse with duplicate-key detection and validate all fields and records.
2. Check HWH at initialization and live capabilities before programming.
3. Disable at `0x00` and confirm readback; write experiment registers at
   `0x04`, `0x18`, `0x1C`, `0x20`, `0x24`.
4. Select a section at `0x08`, write all 15 staging fields, and write 1 once to
   `0x6C`. Any write generates commit; a following zero write is unnecessary.
5. Select section/word at `0x70`/`0x74`, read the word selector as an MMIO
   round-trip barrier, and compare `0x78` with the expected raw word.
6. Mark programmed only after every record passes. Starting later toggles
   enable 0→1. Failed readback leaves it disabled and requires a full reload.

This programs timing, DDS settings and gradient outputs. It is not a sampled RF
waveform upload; DDS generates RF waveforms.

## Legacy migration in software v3.9

Active gradient sweeps are rejected before hardware writes. Inactive sweep
fields have been removed from 20 compatible files without changing explicit
DAC values. Three incompatible originals are preserved under
`../../legacy_sequences/v3_8`; exact reasons are recorded in
`../../verification/sequence_migration.json`.

`TSE_EXPLICIT_PG41.txt` is a static starting example imported from the PG4.1
software branch. It is not an equivalent conversion of the old per-echo sweep.
Different gradient values per echo require explicit section expansion within
the 2048-section limit. The encoding schedule is a sequence-design decision.
