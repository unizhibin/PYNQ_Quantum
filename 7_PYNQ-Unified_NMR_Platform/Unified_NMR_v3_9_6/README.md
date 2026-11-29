# Unified NMR / MRI v3.9.6 — explicit gradients and B0 mapping

Board deployment, environment checks and first-run notes: **DEPLOYMENT.md**.
The English measurement notebook guide is **MAG_MEASUREMENT_README.md**.
Run `python board_preflight.py --board` in the board's PYNQ environment before
launching; this checks the package without downloading an overlay or writing DACs.

This release is based on frozen v3.8 dated 2026-11-17. `VERSION.json`
records the parent archive checksum. The target hardware is now
**Unified_NMR_v2.0 / PulseGen 4.1**, using the existing matched BIT/HWH pair in
`src_v3_9`. The software version 3.9 and PulseGen IP version 4.1 are separate.

Every sequence section supplies integer `x_gradient`, `y_gradient`, `z_gradient`
and `x_ref`, `y_ref`, `z_ref` (0–4095). Hardware gradient sweeps are removed.
Repeating a section repeats the same codes. A varying per-echo gradient must be
represented by explicit section records; the hardware supports 2048 sections.
The loader stages all 15 words, commits at `0x6C`, reads every word back and
leaves execution disabled. `trigger_mode` defaults to 0; values 1/2/3 select
external/modulation/both trigger levels.

Active legacy sweeps are rejected before MMIO writes. Twenty compatible sequence
files retain their explicit values with inactive sweep fields removed. Three
incompatible files are preserved in `legacy_sequences/v3_8`, with reasons in
`verification/sequence_migration.json`. `TSE_EXPLICIT_PG41.txt` is a static
starting example, not a conversion of the archived swept TSE.

Generated and bundled sequences use section 0 as a delay with `rstn=0` and all
six gradient/reference DAC codes zero. This is a convention, not a hard input
validation rule. The current RTL does not strobe section 0 at startup, so these
stored values do not themselves constitute a physical DAC-zero command.
Per the hardware design contract, a complete gradient update is safe within
5 µs: the loader checks changed six-DAC vectors and repeat boundaries against
that limit. Unchanged-gradient RF/RX subdivisions may be shorter. The current
RTL still needs a trailing section outside the repeat window.

Sequence previews have one combined X/Y/Z gradient lane with three colored,
connected step traces. Display normalization is `(signal-reference)/reference`,
using the reference-to-zero swing for both signs. All-zero initialization is
drawn at zero; undefined or out-of-range values have explicit boundary markers.
Raw DAC numbers are not shown in the gradient preview. File exports and MMIO
still use the integer DAC codes.

The v3.8 shimming, TR/settle behavior, acceptance metrics and reconstruction
features are retained. The hardware migration also retains the v3.8 FID defaults
and tracing arm-mode setup. No FPGA download or physical acquisition was performed.
Historical v3.8 validation and HDL snapshots remain under `verification`;
the new target sources are under `verification/hdl_pulsegen41`.

Unzip the complete folder on the PYNQ board and open **LAUNCH_V3_9_MainGUI.ipynb**
in Jupyter Notebook or JupyterLab. Run its launch cell. No Voila server is used.

For the same main GUI with magnet measurement API tools below it, open
**LAUNCH_V3_9_MainGUI_MagMeasurement.ipynb**. It includes FID inspection/search,
verified Larmor calibration, FID/echo frequency sweeps, nutation and TOCSY t1
acquisition with disk output. Run the shared settings and the required experiment
block individually; the experiments require different loaded sequences, so do
not use Run All. Larmor calibration accepts a newly generated Quick Config FID
or **Load gradient-free FID**; the old bundled `FID.txt` contains encoding gradients. The original
main GUI workflow is retained, and `MagMeasureToolKit_v1_2.ipynb` remains unchanged. Notebook validation uses
simulated I/O with the real acquisition runner and PulseGen compiler; no physical
FPGA acquisition has been performed for this migration.

The main GUI has four peer tabs:

- **Experiment Console**: FPGA initialization, experiment controls, nested Hardware /
  Sequence / Analysis tabs, and live time / FFT plots.
- **MRI Post-processing**: select one of the six bundled groups and click
  **Start reconstruction**. K-space is on the left, the reconstructed image on the
  right. Defaults reload whenever a folder is selected or **Reload defaults** is
  clicked. The page owns its worker and arrays; it does not read acquisition buffers,
  call the live experiment API, or initialize the FPGA.
- **B0 Mapping**: independent paired-TE GRE sequence parameters, gradient preview,
  local physics simulation, complex-data reconstruction, maps and annotations.
  Its acquisition defaults to local simulation; its interrupt callback commands
  all gradient and shim outputs to zero when hardware is initialized. Start the standalone demo
  with `LAUNCH_Local_B0_Demo.ipynb`; all defaults and parameter ranges are included.

- **Auto-Shim**: a full-width independent tab with manual DAC controls, complete
  strategy parameters, optimization progress and an eight-channel final DAC table.
  Normal completion identifies the final applied commands. Interrupted runs show
  the current commands without claiming they were the best point.

### B0: one complete folder per run

1. Enter a sequence-folder path and click **Load folder**, or **Create new folder**
   using the defaults/full prompt under **Parameters for a new folder**.
2. Click **Run folder**. Every run starts at the first sequence and acquires the
   entire PE/TE set, including files measured in earlier runs.
3. Inspect the single B0 plot and short result summary. Edit the sequence files,
   or create a new folder with adjusted parameters, then explicitly load and run it.

There is no resume, Next or Run all mode. Load one map folder, not a parent holding
multiple map folders. Parameters create new folders; Run uses the actual loaded
files. A changed path must be loaded before running. Sequence preview/editing,
readouts, k-space, full diagnostics, DAC values and import/export are collapsed.
The main result keeps simulation/measurement source, XY projection/no slice
selection and quantitative-validity limitations visible.

**Interrupt + zero all coils** first cancels scan progression, then commands all
XYZ gradient signal/reference outputs and all eight independent shim DACs to zero.
On the explicit-gradient hardware the gradient SPI mux switches from stream to
manual before the zero broadcast. The next deliberate acquisition restores stream
mode after verifying the pulse generator is stopped. Partial failures are reported;
the UI does not claim physical readback. The standalone local demo reports a
simulated reset. This behavior is specific to the B0 interrupt button; the separate
Auto-Shim Stop retains current DACs, and its Reset all to 0 zeros all eight shims.

Each complete scan is saved as an immutable record before its checkpoint is
committed. These records support file inspection and export, not GUI resumption.
Starting a new run archives the old checkpoint in `history/`, retains old records,
and marks every sequence unmeasured. Incomplete runs are explicitly marked in
`map_summary.json`; their data are never combined with the next run. A completed
run writes its metrics and annotations there. **Overwrite selected file** keeps a
backup. **Load folder** also reloads externally edited files. Export copies actual
sequence files and current records. Only one kernel may write a folder at a time.

The local simulator integrates the actual supplied sections. Complete-map assembly
checks every actual timing/encoding trajectory against a common reconstruction
contract. Mixed acquisition sources, incompatible TE/gradients, missing rows and
changed measured shim DAC states are rejected. In particular, after an interrupt
zeros shims, measured scans at an earlier nonzero shim state cannot be merged with
new zero-shim scans. Reacquire a complete consistent map or deliberately restore
and verify a consistent acquisition state before starting a new full run.

B0 acquisition remains local simulation by default. An optional injected calibrated
complex receiver callback must supply per-scan complex samples and the eight known
commanded shim DAC values; ADC0/ADC1 are not assumed to be I/Q. No live receiver
callback is installed by the main GUI. B0 DAC recommendations remain **Not calculated**
until a measured shim response matrix exists; current commanded values are displayed
separately. The completed non-B0 Auto-Shim strategy does show its final eight DACs.

Folder sequence JSON is limited to 1 MiB/file and 4 MiB/group, with at most 128 scans.
Folder editing and assembly reserve a conservative 128 MiB task budget. Checkpoint
and upload checks precede array allocation, and pending UI callbacks retain at most
one terminal result. Earlier v3.8, v3.9.0 and v3.9.1 release archives are preserved.

### B0 mapping: calibrated local demo

The default is non-slice-selective XY encoding of a **5 mm tube at 10 MHz**,
with **10 ppm RMS = 100 Hz RMS** mixed spatial inhomogeneity. X/Y full scale is
**50 µT/mm at +2047 DAC difference**; the 2x Z calibration remains unused.
Every default is populated in the parameter prompt. FOV is 8 x 8 mm, matrix
16 x 16, dwell 64 µs, PE duration 500 µs, paired TE 1.7/1.9 ms, and TR 100 ms.
Each PE line uses two separate coherent excitations with the same readout polarity,
for 32 explicit scan tables. These are paired-TE GRE acquisitions, not two echoes
following a single RF pulse.

The quantized read gradient is 45.872 µT/mm (1878 DAC difference). Readout encoding
is 1953.114 Hz/mm; 100 Hz RMS corresponds to 0.0512 mm apparent displacement.
The principal phase interval is ±2500 Hz, distinct from ADC Nyquist ±7812.5 Hz.
A differential phase error of 1 degree between echoes would bias B0 by 13.89 Hz.
There is no slice selection: the measured signal is a projection along Z, and the
local model assumes a Z-uniform object and field. The simulation explicitly
integrates off-resonance during readout and subvoxel cancellation.

The default local result has 98.88% valid tube coverage and 7.77 Hz (0.777 ppm)
map RMSE against simulated truth. This is a map-estimation error, not a post-shim
residual or hardware accuracy certification. Signal-valid maps retain the
`signal_valid_geometry_unverified` qualification. The historical 40 MHz / 40 ppm
severe-field failure cases remain in tests and verification artifacts.

Run `python b0_demo.py --output verification/b0_my_run --log b0_demo.log` from
this folder with a new output directory, or use `LAUNCH_Local_B0_Demo.ipynb`.
The scenario-named `LAUNCH_Local_B0_10MHz_10ppm_50uTmm.ipynb` uses the same defaults.
Exports include explicit sequence tables, acquisition contract, complex data,
report and interactive map. Local simulation does not acquire from the FPGA;
the main GUI's interrupt button does command hardware zeroing when initialized.
physical acquisition of the exported schedule still needs the coherent complex
RX acquisition contract to be implemented and verified on the board.

### ZCU104 memory and task lifetime

**Hardware → Sampling → Time display points** sets the maximum rendered points
per time trace, default **8000**, range **2–100000**. Changing it redraws retained
time-domain data immediately and preserves the full time range. It does not change
ADC sampling, FFT processing or saved data; traces shorter than the limit show all
their samples. The upper bound limits browser payload and plotting memory.

The PS has 2 GB DDR4; Linux `MemAvailable` and `CmaFree` govern admission, not
hypothetical PL memory capacity. The resource controller reserves **384 MiB** of
available system RAM and rejects estimated incremental work over **256 MiB**.
If available RAM cannot be determined, large work is refused. Acquisition,
Auto-Shim, B0 simulation and MRI reconstruction share one heavy-task reservation
per Python kernel. This does not coordinate separate notebooks/kernels or constrain
arbitrary uploaded Python strategy code.

- B0 simulation integrates blocks of at most 32768 cells, preserving float64 /
  complex128 and all 1,048,576 default isochromats. Default conservative working
  estimate is 40.02 MiB; Windows measured RSS increment was 8.77 MiB (9.19 MB).
- MRI reconstruction reads one bounded trace at a time, with cancellation between
  files, up to 262144 samples/file, 16 MiB/file, 1024 PE files and 262144 image pixels.
- DMA uses one reusable contiguous RX buffer, capped at 32 MiB. Transfers use the
  requested length even when capacity is larger. Stop, receive, reset and halt
  polling have deadlines. Normal completion waits for trailing sequence sections.
  Faulted buffers are retained until hardware ownership can be safely ended.
- B0 uploads inspect ZIP sizes and NPY shapes before decompression; total
  uncompressed input is capped at 8 MiB. Progress callbacks coalesce, old results
  and replaced FigureWidgets are closed, FFT/T2 displays use at most 8000 points,
  and file saving writes bounded chunks. Auto-Shim limits retained progress to
  10000 measurements; large FFT/GP work also passes the memory budget check.
- **Release idle memory** clears retained ADC, B0, reconstruction and plot results,
  and explicitly releases idle CMA, while retaining parameters and DAC values.
  It refuses while work is active. Each mapping/reconstruction tab also has Stop
  and Clear controls. `app.close_gui()` disposes owned widgets while idle.

The bounded simple-mode S2MM adapter is validated against the bundled HWH and
mock MMIO, not on FPGA. Python deadlines cannot interrupt a hardware AXI bus
transaction that itself hangs. Shared RAM checks cannot guarantee against another
process exhausting memory. Board validation of DMA timing, clocks, cache coherency,
CMA reuse and sustained acquisition remains required before unattended operation.
See `verification/b0_memory_validation.json` and the release validation reports.
Hardware references: [AMD UG1267](https://docs.amd.com/v/u/en-US/ug1267-zcu104-eval-bd),
[PYNQ DMA source](https://pynq.readthedocs.io/en/latest/_modules/pynq/lib/dma.html),
[PYNQ buffer lifecycle](https://pynq.readthedocs.io/en/v2.6.1/pynq_package/pynq.buffer.html).

The GUI is sized for a 1920 x 1080 browser notebook page. Main plots and common
controls remain visible together. Less common MRI settings are under **More options**;
long console configuration pages scroll inside their pane. The launcher input can
be collapsed with the notebook's normal input-collapse control. Browser sidebars
may be collapsed to give the notebook more width.

## Included data

`Data/` contains only 390 original numbered echo text files (65 per group), plus a
SHA-256 manifest. It contains no old PNG/SVG plots, acquisition notebooks, duplicate
ZIPs, or old processed exports. Paths are resolved relative to this release folder,
so the package can be relocated and no Windows path edits are required.

| Group | Dataset directory | Demodulation | FE samples | PE step |
|---|---|---:|---:|---:|
| 1 | group1/10v3exp | 79.3 kHz | 64 | 32 DAC |
| 2 | group2/24v3exp | 79.3 kHz | 64 | 32 DAC |
| 3 | group3/11v3expType5C | 80 kHz | 64 | 64 DAC |
| 4 | group4/30v3exp | 79.8 kHz | 64 | 32 DAC |
| 5 | group5/34v3exp | 79 kHz | 64 | 32 DAC |
| 6 | group6/16v3exp | 80 kHz | 64 | 32 DAC |

`src_v3_9/reconstruction_presets.json` contains every reference configuration
constant, including unexposed geometry, time correction, ky order, and ROI center.
The six unchanged reference scripts are in `src_v3_9/reconstruction_sources/`.
All original export flags are retained as provenance; the GUI renders its plots
in memory rather than generating the host scripts' per-echo files.

## Controls

Change reconstruction settings, then press **Start reconstruction**. Demodulation,
FE samples, SNR rejection, IQ/Hilbert mode, bandpass, Hann/Hamming, echo slicing,
ROI enable and dimensions, and automatic FE selection all affect their corresponding
calculation. Slice and filter limits become editable when their feature is enabled.
ROI sizes become editable when ROI is enabled. Enhancement percentile is editable
in an enhanced image view and is applied on reconstruction. Image-view selection and
log k-space update the displayed plots immediately without rereading the data.

The reference defaults use IQ, demodulation and Hann; no Hamming, filter or slice;
SNR threshold 0; a 15 x 15 mm ROI; and 99.5th-percentile enhancement. Older saved PNGs
from other parameter runs are not bundled. Validation uses the supplied reference
scripts, including their exact bin averaging and FFT shift conventions.

## Auto-Shim strategies

In the top-level **Auto-Shim** tab, choose a built-in strategy or use
**Load Python strategy** to select a `.py` file. The panel lists each parameter's
type, unit, bounds and default or required status. Selecting or uploading a
strategy prefills the prompt with all its fields. Previously edited values are
retained when switching strategies, and required fields without defaults appear
as `null`. Edit values in **Parameter prompt**, as one `name = value`
per line or as a JSON object. Omit parameters to use their defaults. For example, with the
Golden Section strategy, paste:

```text
start_us = 150
averages = 3
channels = [0, 1, 5]
search_range = [(0, 4095), (200, 1800), (600, 1200)]
```

Load Python files you trust. Selecting the file executes its module-level code
in the notebook kernel. Put experiment and DAC operations inside `run`.
After updating the source files, restart the notebook kernel and rerun the
launch cell so strategy imports use the updated modules.

### Strategy API v1

The host loads the file, reads `STRATEGY`, validates the parameter text, then calls
`run(ctx, params)` once on the Auto-Shim worker. A strategy can optionally define
`parse_prompt(text)` to translate its own free-text syntax into a parameter
dictionary. JSON objects and blank input still use the standard parser. All
parsed values go through the same validation before acquisition or DAC writes.
Describe custom prompt syntax in the parameter `help` so operators see it.

```python
from src_v3_9.shim_algorithms import measure_t2star_ms

STRATEGY = {
    'api_version': 1,
    'name': 'Measure current shim',
    'metric': 'T2*',
    'unit': 'ms',
    'parameters': {
        'start_us': {'type': 'float', 'min': 0, 'default': 100,
                     'unit': 'µs', 'help': 'Time from the first RX sample.'},
        'averages': {'type': 'int', 'min': 1, 'default': 1},
    },
}

def run(ctx, params):
    ch0, _, fs_hz = ctx.acquire_fid(averages=params['averages'])
    score = measure_t2star_ms(ch0, fs_hz, params['start_us'])
    ctx.report(1, 1, score)
    return score
```

Parameter types are `int`, `float`, `bool`, `str`, `int_list` and `dac_ranges`. Numeric
`min` and `max` are inclusive and apply to each item for `int_list`.
`unique=True` requires distinct list entries. Omit `default` to require input.
An optional `unit` or `help` is displayed in the guide. A `search_range` declared
as `dac_ranges` requires one inclusive integer pair per entry in `channels`.
Use `[(low, high), ...]` in assignments or `[[low, high], ...]` in JSON.

| Context method | Behavior |
|---|---|
| `ctx.acquire_fid(averages=1, tr_ms=None)` | Acquires the currently loaded single-RX-window FID and returns `(ch0, ch1, fs_hz)`. |
| `ctx.run_experiment(sequence=None, averages=1, tr_ms=None)` | Runs a supplied sequence dictionary or the loaded sequence. Returns the averaged raw channel arrays and actual sample rate, including data from all RX windows for a multi-window sequence. |
| `ctx.read_dac()` | Returns a copy of the host's last commanded DAC values, keyed by channel. |
| `ctx.set_dac(channel, value)` | Writes a channel from 0 through 7 with an integer setting from 0 through 4095. |
| `ctx.wait(seconds)` | Waits for settling and wakes on Stop or Reset. |
| `ctx.check_stop()` | Checks cancellation during a strategy's own loops. |
| `ctx.report(step, total, score)` | Updates progress and plots the reported score in the declared units. |
| `ctx.report_measurement(score, channels=[...])` | Records one measured candidate with a snapshot of all eight DAC values. Pass `None` for an unresolved fit. |

Return a finite score to show it on completion, or return `None`. The strategy
applies its chosen final DAC settings through `ctx.set_dac` before returning.
Keep hardware operations on the strategy worker through the context so Stop
can hold the last written settings and Reset can write all eight channels to
zero. The built-in files in `src_v3_9/shim_strategies/` are working strategy examples.

Every strategy has a `tr_ms` parameter, defaulting to 1000 ms. In the built-in
strategies, each candidate is written, then `settle_s` elapses before acquisition.
For multiple averages, the receiver waits `tr_ms` after each scan before the
next scan. The host waits the same TR after the final scan before the strategy
can write the next candidate or the best settings. TR is a post-acquisition
delay, so the elapsed time between triggers also includes the scan duration
and, when changing shim settings, the settling delay. Both waits honor Stop.
Passing `tr_ms` to a context acquisition method overrides the run value for
that acquisition. Use 0 to disable the extra delay.

The built-in progress plot uses cumulative measurement steps and the individual
scores in the selected units. Dashed lines separate channel intervals, labelled above the plot.
Hover over a point or click it to inspect the eight DAC values from that
measurement. Unresolved fits consume a step and leave a gap in the plot.

### Repeated Auto-Shim searches

All three built-in strategies expose `rounds = 1` in their full parameter prompt
(integer 1–100). Set e.g. `rounds = 3` to perform three full searches with the same
sequence, starting each round from the preceding round's applied best integer
DAC values. `max_iter` remains a **per-round** budget, and for Golden Section a
per-channel budget within each round. Every new round remeasures its starting
point. A nonzero `target_ms` stops all remaining rounds once the T2* goal is met;
it does not stop FWHM or integrated-area optimization.

Golden Section repeats the channel sweep. Nelder–Mead rebuilds its simplex around
the previous optimum. Bayesian optimization starts from that optimum with fresh
observations and uses `seed + round_index - 1`, so later rounds do not reuse the
same random stream. Per-round optimizer state is released between searches;
the existing 10,000-measurement limit covers the entire run. TR, settling and
frequency tracking continue across rounds, and Stop holds the current DACs even
at a round boundary. Before/after acceptance is acquired once for the entire run.

Progress shows the current round and cumulative measurement steps. Channel
annotations include the round number after the second round starts. Backend logs
record each round's starting/final DACs. Uploaded copies of these built-ins also
include `rounds`; a custom strategy can opt in using `run_rounds` from
`shim_strategies._t2star` and `ctx.begin_round(index, total)` for progress metadata.

Local example: `python shim_demo.py --strategy "Golden Section" --rounds 3 --evaluations 5`.

### Search bounds

All three built-in strategies default to `(0, 4095)` for each selected channel.
Set `search_range` in `channels` order, including a pair for each selected channel.
Use equal bounds to fix a channel at that DAC code. Before searching, selected DACs
outside their bounds start at the nearest allowed code. The algorithms search in
normalized 0–1 coordinates and round candidates to integer DAC codes for acquisition.
The prompt, progress plot, and log use DAC codes. Nelder–Mead initializes its simplex
using one-quarter of the normalized range, with a minimum displacement of one DAC count.

### Auto-Shim frequency calibration and user multiplier

The **pll_multi** input defines both paths explicitly:

- Actual TX (MHz) = `frequency_ch0 * pll_multi`.
- Actual LO (MHz) = `frequency_ch1 * pll_multi`.
- TX is above LO; a 100 kHz target means `frequency_ch1 = frequency_ch0 - 0.1 / pll_multi`.

This is the user-specified effective multiplier relative to the existing sequence
frequency fields. No PLL register decoding or divider inference is performed, and
the existing DDS compiler scaling is unchanged. The input must be finite and
positive, defaults to 1, and is frozen for the duration of an optimization run.

**Calibrate actual IF to 100 kHz** is enabled by default in the main app. Each FID
measurement (including the before/after acceptance FIDs) first aligns RX with the
requested positive 100 kHz difference, estimates the actual FID carrier after
`start_us`, and synchronizes TX and RX to the observed resonance. Calibration
must verify an IF within 50 Hz of 100000 Hz; its FID is then discarded for scoring.
After TR, a separate FID acquisition at those calibrated fields supplies the
objective and passes the SNR gate. Each candidate is applied before settle time
and calibration; the context also waits TR after scoring. `fid_converge_retry_number`
sets the total calibration pass limit (default 3, range 1–100), including the first
pass. The cumulative TX correction remains limited to 5000 Hz per measurement.
Calibration and the extra recovery wait respect Stop throughout.
`calibrate_by_avg = true` estimates frequency independently from `averages`
single-scan FIDs per pass and uses their median to update TX/RX. Scoring still
averages waveforms. This mode permits 1–128 samples per pass and retains only
scalar frequency estimates, not a stack of raw FIDs. Every sample must pass the
existing quality checks; neither option forces a failed calibration to succeed.

`continue = true` and `continue_from = N` select the zero-based position N in
`channels` for the first round of a new run. Corresponding `search_range` pairs
are sliced together; later rounds use the full original list. Golden Section
uses the remaining ordered channels; joint strategies optimize that remaining
subspace. The original prompt is unchanged, current DACs are retained and a valid
baseline is still required. With an unchanged source sequence and multiplier,
continuation starts calibration from the latest successful cached TX/RX fields;
it always measures again. A changed sequence/multiplier starts fresh.
Low-SNR, invalid/missing data, inadequate Nyquist margin, excessive correction and
non-convergence stop the optimization instead of being treated as poor shim scores.

The toolbox and Auto-Shim now share `src_v3_9/fid_metrics.py`: crop at `start_us`,
remove the median DC level, and compute a rectangular (no Hann window) native-bin
FFT. Both report `SNR = (peak - median(background)) / std(background)` with the
toolbox's 60–140 kHz peak search at the default 100 kHz target and >=150 kHz
background. The toolbox's omitted noise-range argument retains its automatic
fallback when fewer than 16 background bins exist. Auto-Shim uses its explicit
`noise_range_hz` prompt parameter and never silently substitutes another band.
The default `snr_threshold` is 8.
Frequency refinement alone uses padding; it does not change the reported SNR.

Calibration additionally verifies local IF peak prominence to reject filtered
noise with an artificially quiet out-of-band background. A broad FID whose wings
occupy that local background must instead show strong decay (early/late quarter
power ratio >=9) and a smooth resolved central peak. Broad peaks are fitted using
native FFT bins; narrow peaks retain log-parabolic refinement. These are separate
reliability checks, not alternative definitions of SNR. Restart the notebook
kernel after installing this update so cached Python modules are replaced.
The host-only tests in `tests/test_unified_fid_snr.py` cover shared numeric results,
short exponential/Gaussian FIDs, PLL=8 feedback and noise-only trials. They do not
establish immunity to arbitrary coherent interference or replace FPGA validation.

All built-in strategy dropdowns and uploaded strategy prompts include:

```text
snr_threshold = 8.0
noise_range_hz = [150000.0, null]
```

The range is actual ADC frequency in Hz, independent of the PLL multiplier.
`null` means Nyquist; for example `[200000.0, 300000.0]` selects a fixed band.
The interval must exclude the measured FID peak and contain at least 16 native
FFT bins. An invalid interval is a configuration error, not a low-SNR event.
The configurable threshold applies to the shared reported SNR; independent
carrier reliability checks remain active. SNR protection also runs when Larmor
calibration is unchecked, and on the before/after acceptance acquisitions.

For Golden Section, a low-SNR candidate ends that channel's search immediately.
After TR, only that channel is restored to its most recently SNR-valid measured
DAC (which can differ from its best objective value), locked for the remaining
rounds, and remeasured after settle time, including Larmor calibration if enabled.
Recovery failure stops the run. A missing valid starting baseline also stops;
the software never guesses a recovery value or zeros the channels. The current
DAC table marks SNR locks, and a new run starts with no locks. User Stop always
takes priority: it holds current values and suppresses further recovery writes.

Nelder–Mead and Bayesian stop on low SNR without attributing the failure to an
individual channel, locking channels, or applying final-best/zero commands.
Their current command values remain in the DAC table. Frequency, DMA and other
non-SNR errors stop all strategies; they are not converted into channel locks.

Starting **Run Auto-Shim** retains the currently commanded DAC values; it clears
the prior run's plots, result snapshot and SNR locks, not the coils. **Apply
historical best DAC** explicitly restores the best valid recorded measurement
from the latest run, across all of its rounds. It minimizes FWHM and maximizes
T2* / FID integrated area, and applies the complete eight-channel vector from
that single measurement. No automatic historical-best restoration occurs on
completion, Stop, or failure. The button is disabled during a run or without a
valid measurement; only one eight-DAC best snapshot is retained in memory.

Applying the snapshot writes all eight DACs and updates the sliders, Current DAC,
Final applied DAC snapshot and recorded score. It clears old SNR lock labels and
invalidates prior acceptance/frequency displays: this action does not acquire or
recalibrate a new FID. A partial write failure reports the last successful commands
and does not claim the complete best vector was applied. Historical data are not
persisted across kernel restarts; starting a new run or changing the strategy/metric
clears the previous best record. Manual DAC edits leave the latest best available
for explicit restoration. Normal completion is labelled **Final**, since the
last-round result is not necessarily the global best recorded score.

Quick Config now generates an unencoded FID. **Load gradient-free FID** also uses
its RF frequency and timing. The old bundled FID example has
an X readout gradient; frequency calibration rejects it rather than silently
altering a user-loaded sequence. The calibration requires a continuous, unencoded
single-pass FID. RF pulse flip angle itself still requires hardware calibration.

Frequency adjustments use a working copy and carry forward across candidate DACs;
the original Sequence JSON remains unchanged. Successful calibration in Auto-Shim
or the measurement notebook automatically copies the DDS field values to Quick
Config TX/RX; this display/configuration update does not program or trigger a scan.
A single compact Larmor line shows
the initial TX setting and latest FID-derived Larmor estimate, plus calibration
status. It never grows with the iteration count. Detailed IF/TX/RX events remain
in the backend log; the eight final DAC commands remain available. Frequency targets are software commands,
not a physical RF-frequency readback. The target is a measured ADC carrier, not an
FFT display anchor. Real-signal alias/sign ambiguities still require correct
receiver filtering and the user-specified lower-side LO/near-resonance setup.

The standalone synthetic shim demo has no programmable frequency callback, so
its calibration controls are disabled and explicitly marked unavailable. Local
physics and integration tests exercise the actual frequency helper with simulated
TX detuning, receiver LO and field shifts for multipliers 1, 2 and 4.
`verification/autoshim_frequency_audit_100khz.json` records the historical audit
**before** this feature was implemented; its missing-tracking conclusions are not
a description of the current main-app calibration path.

### Optimization metrics

Choose a metric from the **Metric** dropdown for any built-in strategy. All
three metrics exclude samples before `start_us`.

- **T2* Fit** maximizes the fitted effective T2* in ms. `target_ms` applies to this metric.
- **FWHM** minimizes the half-height width of a phased absorption peak in Hz.
  With multiple peaks, set `peak_hz` and `peak_span_hz` to track the same
  reference resonance throughout the run. Keep the acquisition window fixed.
- **FID Integrated Area** maximizes the integral of the DC-corrected FID
  magnitude envelope in mV·ms. Keep the RX gain, acquisition window and
  excitation settings fixed across candidates, since they affect the area.
  The magnitude noise floor contributes to this integral.

Uploaded strategies use their declared metric unless they opt in with
`selectable_metric=True` and handle the injected `objective_metric` value
(`t2star`, `fwhm` or `fid_area`).

### Before / after acceptance

On normal completion, Auto-Shim shows FWHM, linewidths at 0.55% and 0.11% of
peak height, and effective T2* before and after optimization. A separate FID
is collected at the original DACs and at the final applied DACs, using the
same acquisition parameters. These two acquisitions do not count toward the
search budget or appear in the progress trace. The final spectrum tracks the
initial reference resonance using `peak_span_hz`.

The low-height widths are marked **Unresolved** if their crossing level is
within five estimated spectral noise standard deviations or if either crossing
cannot be located. The noise estimate uses the late FID, so an acquisition that
ends while signal is still present may also leave these widths unresolved.
The local demo uses a 120 ms, high-SNR synthetic FID to exercise all four rows.

### Bounded Bayesian Optimization

Set `max_iter` to cap the number of FID measurements, including
the starting point. After `warmup`, a Gaussian process uses valid measurements to rank
unmeasured DAC settings by upper confidence bound. `exploration` controls the
weight of uncertainty. The settings with the best measured score are applied
on normal completion.

### Local Auto-Shim demo

Open `LAUNCH_Local_Shim_Demo.ipynb` and run its launch cell, then click
**Run Auto-Shim**. This uses the same panel and T2* fitter with simulated DACs
and synthetic FIDs that include noise and a switching spike. No FPGA is needed.
The notebook appends the backend trace to `shim_demo.log`.

To run the demo from a terminal instead, from this release directory run:

```powershell
python shim_demo.py --evaluations 32 --log-file shim_demo.log
```

The terminal shows the live trace as well. To follow the notebook log from a
separate PowerShell window, run `Get-Content shim_demo.log -Tail 15 -Wait`.
The trace includes each candidate, its fitted T2*, the best score so far, and
the final DAC settings or interruption. For a hardware notebook, the strategy
emits the same events through Python's `autoshim` logger at INFO level.

## Runtime

Use the same PYNQ/Jupyter environment as the v3.6 GUI. The Python environment needs
NumPy, SciPy, pandas, ipywidgets and Plotly with its notebook widget frontend.
Host demos on Windows also need psutil for memory admission; Linux uses /proc.
The package uses the matching `Unified_NMR_v2.0.bit` and companion `.hwh` with
PulseGen 4.1; artifact hashes and provenance are in `overlay_manifest.json`.
Reconstruction runs in the board's Python kernel; hardware acquisition still uses
PYNQ and DMA. No hardware acquisition was exercised during host QA.

The copied `MagMeasureToolKit_v1_2.ipynb` launches the same combined v3.9 GUI.

## Verification

From this folder: `python -m pytest tests -q`. Tests compare all six groups against
their reference scripts, check default resets and hidden settings, exercise each
interactive parameter on each group, and validate the 390 bundled raw-file hashes.
