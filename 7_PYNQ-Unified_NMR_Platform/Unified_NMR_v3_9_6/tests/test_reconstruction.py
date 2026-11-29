"""Numerical parity with original scripts plus GUI preset/isolation regressions."""
import ast
from contextlib import redirect_stdout
from copy import deepcopy
import hashlib
import io
from pathlib import Path
import runpy
import sys

import numpy as np
import pytest

RELEASE = Path(__file__).resolve().parents[1]
ROOT = RELEASE
sys.path.insert(0, str(RELEASE))
from src_v3_9.mri_reconstruction import (crop_roi, discover_datasets, enhance,
                                        load_preset, reconstruct)

DATASETS = discover_datasets(ROOT / 'Data')


def host_reference(folder, overrides=None):
    """Execute original main's computation, without its disk export statements.

    No reconstruction arithmetic is copied into this oracle. We stop at the
    first final plotting call and inspect the actual original script's arrays.
    PLOT_ECHOS is export-only; suppress those diagnostic plots for test speed.
    """
    preset = load_preset(folder)
    source = RELEASE / 'src_v3_9' / 'reconstruction_sources' / preset['source']
    ns = runpy.run_path(str(source), run_name='host_reference')
    ns['_host_defaults'] = {key: deepcopy(ns[key]) for key in preset['settings']}
    ns['ECHO_FOLDER'] = str(folder)
    ns.update(overrides or {})
    ns['PLOT_ECHOS'] = 0
    main = next(n for n in ast.parse(source.read_text(encoding='utf-8-sig')).body
                if isinstance(n, ast.FunctionDef) and n.name == 'main')
    body = []
    for node in main.body:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            name = ast.unparse(node.value.func)
            if name == 'plt.figure':
                break
            if name == 'os.makedirs':
                continue
        body.append(node)
    with redirect_stdout(io.StringIO()):
        exec(compile(ast.Module(body=body, type_ignores=[]), str(source), 'exec'), ns)
    return ns


@pytest.mark.parametrize('folder', DATASETS, ids=lambda p: p.name)
def test_original_host_numerical_parity(folder):
    preset = load_preset(folder)
    original = RELEASE / 'src_v3_9' / 'reconstruction_sources' / preset['source']
    bundled = RELEASE / 'src_v3_9' / 'reconstruction_sources' / preset['source']
    assert original.read_bytes() == bundled.read_bytes()
    assert hashlib.sha256(original.read_bytes()).hexdigest() == preset['sha256']
    expected = host_reference(folder)
    # All host constants, including noninteractive settings, are preserved.
    assert preset['settings'] == expected['_host_defaults']
    result = reconstruct(folder)
    np.testing.assert_array_equal(result.kspace, expected['kspace'])
    np.testing.assert_array_equal(result.image, expected['img'])
    np.testing.assert_array_equal(result.snr, expected['snr_list'])
    for key, value in result.geometry.items():
        np.testing.assert_equal(value, expected[key])
    roi, bounds = expected['crop_roi'](expected['img_mag'], expected['dx'], expected['dy'],
                                      expected['ROI_MM_X'], expected['ROI_MM_Y'],
                                      expected['ROI_CENTER_PIX'])
    np.testing.assert_array_equal(result.roi, roi)
    assert result.roi_bounds == bounds
    for image in (result.magnitude, result.roi):
        level = np.percentile(image, expected['enhance_clip'])
        clipped = np.clip(image, 0, level)
        if level > 0:
            clipped /= level
        np.testing.assert_array_equal(enhance(image, expected['enhance_clip']), clipped)


@pytest.mark.parametrize('folder', DATASETS, ids=lambda p: p.name)
@pytest.mark.parametrize('overrides', [
    dict(USE_IQ=False, DIGITAL_FILTER=True, ECHO_SLICE_ON=1,
         APPLY_HANN=False, APPLY_HAMMING=True, N_FE_TARGET=36,
         SNR_THRESHOLD=20),
    dict(DEMOD_ENABLED=False, FIX_TIME_FACTOR_2X=True,
         KY_FROM_FILENAMES=False, APPLY_HANN=False, ENABLE_ROI=False),
])
def test_changed_parameters_against_original(folder, overrides):
    expected = host_reference(folder, overrides)
    cfg = deepcopy(load_preset(folder)['settings'])
    cfg.update(overrides)
    actual = reconstruct(folder, cfg)
    np.testing.assert_array_equal(actual.kspace, expected['kspace'])
    np.testing.assert_array_equal(actual.image, expected['img'])
    np.testing.assert_array_equal(actual.snr, expected['snr_list'])


def test_all_controls_and_hidden_settings_reset_on_each_folder():
    from src_v3_9.gui_reconstruction_panel import ReconstructionPanel
    panel = ReconstructionPanel(ROOT / 'Data')
    assert len(panel.folder.options) == 6
    for folder in DATASETS + [DATASETS[0]]:
        # Dirty every exposed reconstruction control and display setting.
        panel.carrier.value = 81.25
        panel.n_fe.value = 36
        panel.auto_fe.value = True
        panel.snr.value = 27
        for check in (panel.use_iq, panel.demod, panel.digital_filter, panel.hann,
                      panel.hamming, panel.slice_on, panel.roi_on):
            check.value = not check.value
        panel.slice_range.value = (3000, 15000)
        panel.filter_range.value = (60, 95)
        panel.roi_x.value = 22
        panel.roi_y.value = 28
        panel.clip.value = 85
        panel.view.value = 'roi_enhanced'
        panel.log_kspace.value = True
        if panel.folder.value == str(folder):
            panel.reset_btn.click()
        else:
            panel.folder.value = str(folder)
        assert panel.get_settings() == load_preset(folder)['settings']
        assert panel.view.value == 'abs'
        assert panel.log_kspace.value is False
        assert panel.result is None
        assert not panel.start_btn.disabled
        assert not panel.n_fe.disabled
    panel._preset['settings']['GY_UNITS_PER_STEP'] = 999
    panel.reset_btn.click()
    assert panel.get_settings()['GY_UNITS_PER_STEP'] == 32
    # Clicking Start follows the real worker path and populates both figures.
    panel.start_btn.click()
    panel._thread.join(timeout=30)
    assert not panel._thread.is_alive()
    assert panel.result is not None, panel.status.value
    assert not panel.start_btn.disabled
    assert panel.progress.value == 65
    np.testing.assert_array_equal(panel.fig_kspace.data[0].z, abs(panel.result.kspace))
    np.testing.assert_array_equal(panel.fig_image.data[0].z, panel.result.magnitude)
    for view in ('enhanced', 'roi', 'roi_enhanced', 'abs'):
        panel.view.value = view
        expected = panel.result.roi if view.startswith('roi') else panel.result.magnitude
        if 'enhanced' in view:
            expected = enhance(expected, panel.result.settings['enhance_clip'])
        np.testing.assert_array_equal(panel.fig_image.data[0].z, expected)
    panel.reset_btn.click()
    assert panel.result is None
    assert len(panel.fig_image.data[0].z) == 0
    panel.roi_on.value = False
    panel.view.value = 'roi'
    panel.start_btn.click()
    panel._thread.join(timeout=30)
    assert panel.result is not None, panel.status.value
    assert len(panel.fig_kspace.data[0].z) == 65
    assert len(panel.fig_image.data[0].z) == 0
    panel.log_kspace.value = True
    np.testing.assert_array_equal(panel.fig_kspace.data[0].z,
                                  np.log1p(abs(panel.result.kspace)))
    panel.view.value = 'abs'
    np.testing.assert_array_equal(panel.fig_image.data[0].z, panel.result.magnitude)


def test_gui_has_no_hardware_dependency_or_shared_acquisition_changes():
    from src_v3_9 import app, gui_state
    assert 'pynq' not in sys.modules
    assert [app._main_tab.get_title(i) for i in range(4)] == ['Experiment Console', 'MRI Post-processing', 'B0 Mapping', 'Auto-Shim']
    assert len(app._main_tab.children) == 4
    assert app._main_tab.children[0] is app._experiment_console
    assert app._main_tab.children[1] is app._recon_panel.widget
    assert app._main_tab.children[2] is app._b0_panel.widget
    assert app._main_tab.children[3] is app._shim_panel.widget
    before = deepcopy(vars(gui_state.state))
    app._main_tab.selected_index = 1
    assert app._plot_panel.widget in app._experiment_console.children
    app._recon_panel.start_btn.click()
    app._recon_panel._thread.join(timeout=30)
    assert app._recon_panel.result is not None, app._recon_panel.status.value
    assert vars(gui_state.state) == before
    assert 'pynq' not in sys.modules
    app._main_tab.selected_index = 0
    assert app._plot_panel.widget.layout.display in (None, '')
    import json
    manifest = json.loads((RELEASE / 'overlay_manifest.json').read_text())
    assert app._BITFILE == 'Unified_NMR_v2.0.bit'
    for ext, record in manifest['artifacts'].items():
        artifact = RELEASE / 'src_v3_9' / f'Unified_NMR_v2.0.{ext}'
        assert hashlib.sha256(artifact.read_bytes()).hexdigest() == record['sha256']
