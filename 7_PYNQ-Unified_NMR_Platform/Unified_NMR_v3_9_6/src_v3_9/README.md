# v3.9 package

Start with `../LAUNCH_V3_9_MainGUI.ipynb` and see `../README.md` for the complete
workflow and deployment instructions.

Public entry point: `import src_v3_9.app as gui; display(gui.GUI_total)`.
The four top-level pages are Experiment Console, MRI Post-processing, B0 Mapping
and Auto-Shim. Experiment Console contains Hardware, Sequence and Analysis;
Auto-Shim uses its own full-width workspace, with wrapping controls and responsive
DAC columns. Changing tabs preserves its parameters, progress, DAC values and
running worker. Stop and Reset all to 0 keep their existing behavior. Acquisition
APIs remain in `core_api.py`; file-only reconstruction is in `mri_reconstruction.py`.
Every preset is loaded in full from `reconstruction_presets.json`.

B0 defaults are 10 MHz / 10 ppm RMS / 50 µT/mm (XY), a 5 mm tube and no slice
selection. The B0 tab provides local simulation, complex-data import and explicit
sequence folders with per-scan records and actual-file editing/export. Every run
measures the entire selected folder from the start; no resume or multi-folder
automation is exposed. The main view shows one map and concise conclusions. It does not initiate FPGA acquisition.
Its Interrupt button commands gradient sig/ref and all eight shims to zero when
initialized hardware is connected; the standalone demo reports a simulated reset. `runtime_resources.py`
coordinates one heavy task per kernel and bounds memory admission. Use the main
Release idle memory button to discard results, or `gui.close_gui()` before an
intentional module reload. See the root README for board validation limitations.
