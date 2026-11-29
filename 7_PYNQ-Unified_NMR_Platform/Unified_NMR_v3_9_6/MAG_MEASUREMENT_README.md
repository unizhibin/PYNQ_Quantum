# Magnet Measurement notebook

Open `LAUNCH_V3_9_MainGUI_MagMeasurement.ipynb` for the complete main GUI followed by measurement API cells. `LAUNCH_V3_9_MainGUI.ipynb` provides the same GUI without these experiment cells. Both notebooks use English text and messages.

## Start a session

1. Extract the complete release into a new directory on the board. Use its PYNQ Python environment and run `python board_preflight.py --board` before modifying files.
2. Open the notebook and restart its kernel after installing an update. Run the launch cell and initialize the FPGA in the GUI. The matching target is Unified_NMR_v2.0 / PulseGen 4.1.
3. Configure sampling, RF settings and the required sequence. For FID experiments, generate an FID using Sequence / Quick Config or Auto-Shim / Load gradient-free FID. The historical `src_v3_9/Sequences/FID.txt` contains an encoding gradient and is not suitable for Larmor calibration.
4. Run **shared settings**, then only the experiment cells you need. **Do not Run All**: FID, echo and TOCSY need different sequences. Use only one kernel to control the board.

## Shared settings and units

| Parameter | Default | Meaning |
| --- | --- | --- |
| `pll_multi` | `1.0` | Actual TX/RX frequency multiplier; enter the measured/configured multiplier, not a PLL divider register. |
| `target_if_khz` | `100.0` | Positive actual IF target. TX must be above LO. |
| `channel` | `0` | ADC channel for inspection/sweeps; automatic Larmor calibration uses ADC 0. |
| `start_us` | `100.0` | Time after the first RX sample to begin FFT analysis, excluding switching transients. |
| `recovery_ms` | `5000.0` | Recovery after acquisitions and between averaged scans. Choose for the sample and pulse sequence. |
| `averages` | `1` | Exact scan count per measurement, from 1 to 128. |
| `fid_converge_retry_number` | `3` | Maximum total calibration passes, including the initial pass; 1–100. |
| `calibrate_by_avg` | `False` | If enabled, estimate IF separately from `averages` single scans per pass and take the median. With `averages = 1`, this is a single estimate. |
| `output_root` | `Data/MagMeasurement` | Output folder relative to the notebook directory. |

Sequence fields are in MHz before multiplication:

`actual TX = frequency_ch0 × pll_multi`

`actual LO = frequency_ch1 × pll_multi`

For a 100 kHz IF, set `frequency_ch1 = frequency_ch0 − 0.1 / pll_multi`. RF sweep values are actual MHz. ADC 0 and ADC 1 are independent real channels, not a complex I/Q pair. Inferring Larmor as LO + IF requires a known positive IF and no aliasing.

## Find and calibrate the FID

1. Run **Inspect the FID and current frequency**. Check the time trace and magnitude FFT. Increase `start_us` past the switching transient while retaining enough useful FID.
2. If needed, run **Find the FID with a frequency sweep**. The default sweep spans ±20 kHz about current actual TX with 21 points. TX and LO move together; automatic calibration is disabled during this sweep. Inspect candidates before choosing one.
3. Enter the chosen TX/LO field values in Quick Config and generate the FID. Run **Calibrate and verify Larmor**. Corrections are bounded to ±5 kHz and require IF convergence to the target within 50 Hz.
4. Successful calibration automatically fills Quick Config TX/RX with the corrected field values. This alone does not program or trigger a new sequence. Use **Apply calibration**, or regenerate the FID, to load the complete calibrated sequence. Apply calibration also saves a sequence file and updates the Auto-Shim multiplier. It rejects a changed source sequence or multiplier.

With `calibrate_by_avg = False`, each pass estimates frequency from an averaged waveform. With it enabled, each pass estimates every single scan separately, then uses the median IF to calculate TX and LO. Calibration samples at a pass share the same commanded TX/LO; recovery occurs between scans. Every sample must pass SNR and peak-quality checks. The pass limit does not bypass these checks or force an unconverged result to be accepted.

In median mode the calibration table reports the median IF, while the displayed trace is the final individual calibration FID. It is not an averaged trace and its individual frequency can differ from the median. Auto-Shim acquires a separate averaged scoring FID after calibration and recovery.

The common SNR definition is `(peak − background median) / background standard deviation`, after cropping and DC removal, without a Hann window. Toolbox inspection uses a default background above 150 kHz with an out-of-search-band fallback; Auto-Shim's explicit `noise_range_hz` rejects insufficient intervals instead of falling back. FWHM shown here is a magnitude-spectrum linewidth, distinct from the Auto-Shim absorption-spectrum acceptance metric.

## Other measurement cells

| Experiment | Preparation and result |
| --- | --- |
| Echo frequency sweep | Load a verified PulseGen 4.1 echo sequence with excitation and refocusing pulses. `echo_rx_index` selects one RX window by zero-based execution order. Echoes are not concatenated for FFT. |
| Nutation | Load an FID at the calibrated frequency. Sweep the first TX pulse width, default 10–300 µs over 30 points. Interpret the first maximum in the oscillation pattern; a global maximum alone does not establish a 90-degree pulse. |
| TOCSY t1 acquisition | Load the template named in the cell; verify pulses, actual recycle delay and mixing settings. Each t1 point fully programs and verifies the sequence, then writes its acquired row to disk. |
| TOCSY 2D preview | Requires a complete acquisition. Shows a magnitude FFT of real ADC data; it does not implement States/TPPI or complete phase cycling and is not a quantitative absorption spectrum. |

TOCSY saves `fid.npy`, `t1_us.npy` and `metadata.json` in a new folder. Metadata records completed rows and whether acquisition finished. Limits are 256 t1 points and a 16 MiB stored matrix. Partial acquisitions are retained for inspection but cannot be resumed by this notebook.

## Auto-Shim continuation controls

These controls are in the Auto-Shim parameter prompt, separate from the notebook's shared settings:

```text
fid_converge_retry_number = 5
calibrate_by_avg = true
averages = 3
continue = true
continue_from = 2
```

For `channels = [0, 1, 3, 2, 4, 5]`, the first round starts at Ch 3. `continue_from` is a **list position**, not a channel ID. Corresponding search ranges are selected automatically. Later rounds use the full original channel list. Golden Section follows the remaining list; Nelder–Mead and Bayesian jointly optimize the remaining channels during the first round. Earlier channels retain their current DACs during that round.

This starts a new run from current DAC commands; it does not reload a checkpoint, restore old DACs, or reuse an old optimization model. Previous SNR locks are cleared for a new run. A current baseline FID must still be valid; continuation cannot repair a presently lost signal. Existing Golden Section rollback/lock and joint-strategy stop behavior remain in effect.

If the current point has lost its FID, restore a known good setting first, for example with **Apply historical best DAC** when a valid recorded point exists. With an unchanged source sequence and multiplier, continuation seeds calibration from the latest successfully calibrated TX/RX, but always verifies the frequency again.

## Interrupt, restore and release memory

Use Jupyter **Interrupt** to stop a measurement cell. Measurement sessions restore the original sequence RAM on exit; they do not reset shim DACs. Auto-Shim **Stop** holds current shim commands, while **Reset all to 0** writes zero to all eight shim channels. B0 Mapping's interrupt has different behavior: it also zeros all gradient and shim outputs.

Run **Release measurement caches** after long experiments to drop retained arrays and release idle GUI acquisition resources. Saved files remain intact. The software has no physical shim DAC readback; displayed DACs are software-commanded values. Local simulation and host tests do not replace physical board validation.
