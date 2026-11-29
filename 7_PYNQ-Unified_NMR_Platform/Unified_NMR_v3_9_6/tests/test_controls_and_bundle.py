"""Exercise real widget bindings and numerical effects for every bundled group."""
from pathlib import Path
import sys

import numpy as np
import pytest

RELEASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RELEASE))
from src_v3_9.gui_reconstruction_panel import ReconstructionPanel, default_data_root
from src_v3_9.mri_reconstruction import discover_datasets, enhance, load_preset, reconstruct

DATASETS = discover_datasets(RELEASE / 'Data')


def test_self_contained_dataset_bundle():
    import hashlib
    import json
    assert default_data_root() == RELEASE / 'Data'
    assert len(DATASETS) == 6
    manifest = json.loads((RELEASE / 'Data/raw_data_manifest.json').read_text())
    actual = {str(p.relative_to(RELEASE)).replace('\\', '/')
              for p in (RELEASE / 'Data').rglob('*.txt')}
    assert len(actual) == 390
    assert actual == set(manifest)
    assert not list((RELEASE / 'Data').rglob('*.png'))
    assert not list((RELEASE / 'Data').rglob('*.ipynb'))
    assert not list((RELEASE / 'Data').rglob('*.zip'))
    for relative, expected in manifest.items():
        assert hashlib.sha256((RELEASE / relative).read_bytes()).hexdigest() == expected


@pytest.mark.parametrize('folder', DATASETS, ids=lambda p: p.name)
def test_every_interactive_control_affects_each_group(folder):
    panel = ReconstructionPanel()
    panel.folder.value = str(folder)
    assert panel.get_settings() == load_preset(folder)['settings']
    assert panel.filter_range.disabled
    assert panel.slice_range.disabled
    panel.start_btn.click()
    panel._thread.join(timeout=30)
    base = panel.result
    assert base is not None, panel.status.value
    assert not panel._thread.is_alive()
    assert base.kspace.shape == (65, 64)

    # Each case is driven through actual widget values, then through the same
    # get_settings()/reconstruct path as Start. Dependency cases compare against
    # the already enabled feature, so changing a range itself must have an effect.
    cases = [
        ('carrier', {'carrier': panel.carrier.value + 0.25}, {'F0_HZ': base.settings['F0_HZ'] + 250}),
        ('FE samples', {'n_fe': 36}, {'N_FE_TARGET': 36}),
        ('SNR', {'snr': 200}, {'SNR_THRESHOLD': 200}),
        ('IQ', {'use_iq': False}, {'USE_IQ': False}),
        ('demodulation', {'demod': False}, {'DEMOD_ENABLED': False}),
        ('filter', {'digital_filter': True}, {'DIGITAL_FILTER': True}),
        ('filter limits', {'digital_filter': True, 'filter_range': (78, 81)},
         {'DIGITAL_FILTER': True, 'F_LOW': 78000, 'F_HIGH': 81000}),
        ('Hann', {'hann': False}, {'APPLY_HANN': False}),
        ('Hamming', {'hamming': True}, {'APPLY_HAMMING': True}),
        ('slice', {'slice_on': True}, {'ECHO_SLICE_ON': 1}),
        ('slice limits', {'slice_on': True, 'slice_range': (4000, 16000)},
         {'ECHO_SLICE_ON': 1, 'ECHO_SLICE_START': 4000, 'ECHO_SLICE_END': 16000}),
        ('ROI', {'roi_on': False}, {'ENABLE_ROI': False}),
        ('ROI x', {'roi_x': 10}, {'ROI_MM_X': 10}),
        ('ROI y', {'roi_y': 10}, {'ROI_MM_Y': 10}),
        ('clip', {'clip': 85}, {'enhance_clip': 85}),
        ('auto FE', {'auto_fe': True}, {'N_FE_TARGET': None}),
    ]
    results = {}
    for name, changes, expected in cases:
        panel.reset_btn.click()
        if name == 'clip':
            panel.view.value = 'enhanced'
        for widget, value in changes.items():
            setattr(getattr(panel, widget), 'value', value)
        cfg = panel.get_settings()
        for key, value in expected.items():
            assert cfg[key] == value, (folder.name, name, key)
        actual = reconstruct(folder, cfg)
        results[name] = actual
        assert actual.settings == cfg
        if name == 'ROI':
            assert actual.roi is None
        elif name in ('ROI x', 'ROI y'):
            assert actual.roi.shape != base.roi.shape
        elif name == 'clip':
            assert not np.array_equal(enhance(actual.magnitude, cfg['enhance_clip']),
                                      enhance(base.magnitude, base.settings['enhance_clip']))
        else:
            reference = results['filter'] if name == 'filter limits' else (
                results['slice'] if name == 'slice limits' else base)
            assert not np.array_equal(actual.kspace, reference.kspace), (folder.name, name)
        if name == 'SNR':
            assert np.count_nonzero(np.all(actual.kspace == 0, axis=1)) > 2
        if name == 'auto FE':
            assert actual.kspace.shape == (65, 2048)
        if name == 'filter':
            assert not panel.filter_range.disabled
        if name == 'slice':
            assert not panel.slice_range.disabled
        if name == 'ROI':
            assert panel.roi_x.disabled and panel.roi_y.disabled

    # Display controls change the plot, while preserving the computed arrays.
    panel.reset_btn.click()
    panel.result = base
    for view in ('abs', 'enhanced', 'roi', 'roi_enhanced'):
        panel.view.value = view
        panel._draw_result()
        expected = base.roi if view.startswith('roi') else base.magnitude
        if view in ('enhanced', 'roi_enhanced'):
            expected = enhance(expected, base.settings['enhance_clip'])
        np.testing.assert_array_equal(panel.fig_image.data[0].z, expected)
        assert panel.result is base
    panel.log_kspace.value = True
    np.testing.assert_array_equal(panel.fig_kspace.data[0].z, np.log1p(abs(base.kspace)))
    panel.log_kspace.value = False
    np.testing.assert_array_equal(panel.fig_kspace.data[0].z, abs(base.kspace))
    panel.reset_btn.click()
    assert panel.get_settings() == load_preset(folder)['settings']
    assert panel.view.value == 'abs' and panel.log_kspace.value is False
