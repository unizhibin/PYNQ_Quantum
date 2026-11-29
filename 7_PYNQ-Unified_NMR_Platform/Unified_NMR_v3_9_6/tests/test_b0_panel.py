"""Host UI contract tests; a tiny deterministic engine isolates worker semantics."""
from copy import deepcopy
import json
import io
import math
from pathlib import Path
import sys
import threading
import gc
import weakref
import zipfile

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src_v3_9.gui_b0_mapping_panel import (B0MappingPanel, parse_parameter_prompt,
                                        PHASE_CONVENTION, inspect_mapping_archive)


@pytest.fixture(autouse=True)
def close_test_panels(monkeypatch):
    created = []
    original = B0MappingPanel.__init__
    def construct(self, *args, **kwargs):
        original(self, *args, **kwargs)
        created.append(self)
    monkeypatch.setattr(B0MappingPanel, '__init__', construct)
    yield
    for panel in created:
        panel.close(timeout=3)


class FakeEngine:
    DEFAULT_PARAMS = {'nx': 8, 'delta_te_ms': 4.0}
    PARAMETER_SCHEMA = {
        'nx': dict(type='int', default=8, min=4, max=64, unit='samples', help='Readout samples.'),
        'delta_te_ms': dict(type='float', default=4., min=.1, max=50, unit='ms', help='Echo separation.'),
    }

    class MappingCancelled(Exception):
        pass

    def __init__(self, block=False):
        self.block = block
        self.entered = threading.Event()
        self.calls = 0

    def validate_params(self, overrides=None):
        params = dict(self.DEFAULT_PARAMS)
        overrides = overrides or {}
        unknown = set(overrides) - params.keys()
        if unknown:
            raise ValueError('Unknown parameters: ' + ', '.join(sorted(unknown)))
        params.update(overrides)
        for key, value in params.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f'{key} must be finite numeric data')
            spec = self.PARAMETER_SCHEMA[key]
            if not spec['min'] <= value <= spec['max']:
                raise ValueError(f'{key} outside range')
        return params

    def build_mapping_plan(self, params):
        params = self.validate_params(params)
        sections = {}
        for i in range(4):
            sections[f's{i}'] = dict(section_id=i, section_type=2 if i != 2 else 1,
                delay=100, mux=int(i == 2), phase_ch0=0, phase_ch1=0,
                frequency_ch0=5, frequency_ch1=5, rstn=int(i != 0),
                x_gradient=1024 if i else 0, y_gradient=1024 if i else 0,
                z_gradient=1024 if i else 0, x_ref=1024 if i else 0,
                y_ref=1024 if i else 0, z_ref=1024 if i else 0, trigger_mode=0)
        seq = dict(ExpConfig=dict(nr_sections=4, start_repeat_pointer=1,
                   end_repeat_pointer=2, cycle_repetition_number=1,
                   experiment_repetition_number=1), SectionConfig=sections)
        return dict(params=deepcopy(params), sequences=[deepcopy(seq), deepcopy(seq)],
            kx_per_mm=np.array([-.1, .1]), ky_per_mm=np.array([-.1, .1]),
            sample_times_s=np.array([[.003, .004], [.007, .008]]),
            metadata=dict(te1_ms=4., te2_ms=4.+params['delta_te_ms'],
                delta_te_ms=params['delta_te_ms'], unambiguous_hz=500/params['delta_te_ms'],
                scope='2D non-slice-selective projection'))

    def reconstruct_b0(self, data, plan):
        result = self.simulate_mapping(plan['params'], progress=lambda _: None, cancel=threading.Event())
        result['kspace'] = np.asarray(data)
        result.pop('truth_hz')
        result.pop('truth_mask')
        return result

    def simulate_mapping(self, params, progress=None, cancel=None):
        self.calls += 1
        self.entered.set()
        if self.block:
            cancel.wait(5)
        if cancel.is_set():
            raise self.MappingCancelled()
        progress(dict(step=1, total=2, stage='Encoding'))
        field = np.array([[4., 3.], [2., np.nan]])
        return dict(plan=self.build_mapping_plan(params), field_hz=field,
            truth_hz=np.array([[4., 3.], [2., 1.]]), truth_mask=np.ones((2, 2), bool),
            mask=np.isfinite(field), magnitude=np.ones((2, 2)),
            x_mm=np.array([-1., 1.]), y_mm=np.array([-1., 1.]),
            kspace=np.ones((2, 2, 2), complex), images=np.ones((2, 2, 2), complex),
            annotations=['Projection assumption; no shim changes.'], metrics={'valid_pixels': 3})


def test_prompt_parses_literals_and_rejects_code_or_duplicate_fields():
    assert parse_parameter_prompt('nx = 8\n# comment\ndelta_te_ms = 2.5') == {'nx': 8, 'delta_te_ms': 2.5}
    assert parse_parameter_prompt('{"nx": 8}') == {'nx': 8}
    for bad in ('import os', 'nx = __import__("os")', 'nx=4\nnx=8',
                '{"nx": 4, "nx": 8}', '{"delta_te_ms": NaN}', 'nx += 1'):
        with pytest.raises((ValueError, SyntaxError)):
            parse_parameter_prompt(bad)


def test_defaults_and_all_schema_help_are_loaded_without_running_engine():
    engine = FakeEngine()
    panel = B0MappingPanel(engine=engine)
    assert panel.get_parameters() == engine.DEFAULT_PARAMS
    for key in engine.DEFAULT_PARAMS:
        assert key in panel.parameter_help.value
    assert engine.calls == 0
    assert panel.plan is None
    assert 'no FPGA' in panel.mode.value


def test_invalid_parameters_do_not_start_worker_or_replace_preview():
    engine = FakeEngine()
    panel = B0MappingPanel(engine=engine)
    panel._on_preview(None)
    plan = panel.plan
    panel.parameter_prompt.value = 'unknown = 1'
    panel._on_run(None)
    assert engine.calls == 0
    assert panel._thread is None
    assert panel.plan is plan
    assert 'Unknown' in panel.last_error
    panel.parameter_prompt.value = 'delta_te_ms = 1e999'
    panel._on_run(None)
    assert engine.calls == 0
    assert 'finite' in panel.last_error


def test_completed_demo_renders_map_and_exports_coherent_snapshot(tmp_path):
    engine = FakeEngine()
    panel = B0MappingPanel(engine=engine)
    panel._on_run(None)
    panel._thread.join(timeout=5)
    assert not panel._thread.is_alive()
    assert panel.result is not None, panel.last_error
    assert np.asarray(panel.map_figure.data[1].z)[0, 0] == 4
    assert 'Projection assumption' in panel.annotation.value
    assert panel.progress.bar_style == 'success'
    panel.parameter_prompt.value = 'nx = 16'
    target = panel.save_outputs(tmp_path / 'result')
    report = json.loads((target / 'report.json').read_text())
    assert report['params']['nx'] == 8  # exported result belongs to actual run
    assert report['fpga_acquired_by_panel'] is False
    contract = json.loads((target / 'mapping_contract.json').read_text())
    assert contract['phase_convention'] == PHASE_CONVENTION
    assert contract['sample_times_s'][1][1] == .008
    assert len(list((target / 'sequences').glob('*.json'))) == 2
    with np.load(target / 'mapping_data.npz') as data:
        assert np.iscomplexobj(data['kspace'])
        assert data['mask'].sum() == 3
    with pytest.raises(FileExistsError):
        panel.save_outputs(target)


def test_stop_cancels_worker_without_presenting_partial_map_and_blocks_overlap():
    engine = FakeEngine(block=True)
    panel = B0MappingPanel(engine=engine)
    panel._on_run(None)
    assert engine.entered.wait(timeout=3)
    original = panel._thread
    panel._on_run(None)
    assert panel._thread is original
    panel._on_stop(None)
    original.join(timeout=3)
    assert not original.is_alive()
    assert panel.result is None
    assert panel.progress.bar_style == 'warning'
    assert panel.run_btn.disabled is False
    assert panel.stop_btn.disabled is True
    assert engine.calls == 1


def test_queued_progress_and_result_from_previous_run_cannot_overwrite_next_run():
    engine = FakeEngine()
    panel = B0MappingPanel(engine=engine)
    queue = []
    panel._dispatch = queue.append
    panel._on_run(None)
    panel._thread.join(timeout=3)
    first = list(queue)
    queue.clear()
    panel.parameter_prompt.value = 'nx = 16'
    panel._on_run(None)
    panel._thread.join(timeout=3)
    for callback in first:
        callback()
    assert panel.result is None
    for callback in queue:
        callback()
    assert panel.result['plan']['params']['nx'] == 16


def import_archive(engine, **overrides):
    plan = engine.build_mapping_plan(engine.DEFAULT_PARAMS)
    arrays = dict(format_version=1, data_source='measured', phase_convention=PHASE_CONVENTION,
                  params_json=json.dumps(plan['params']), metadata_json=json.dumps(plan['metadata']),
                  kspace=np.ones((2, 2, 2), complex),
                  **{key: plan[key] for key in ('kx_per_mm', 'ky_per_mm', 'sample_times_s')})
    arrays.update(overrides)
    stream = io.BytesIO()
    np.savez(stream, **arrays)
    return stream.getvalue()


def test_measured_import_requires_complex_metadata_contract_and_does_not_show_demo_truth():
    engine = FakeEngine()
    panel = B0MappingPanel(engine=engine)
    result = panel.load_mapping_bytes(import_archive(engine))
    assert result['data_source'] == 'measured'
    assert 'truth_hz' not in result
    assert panel.map_figure.layout.annotations[2].text == 'Valid signal mask'
    assert 'imported measured complex data' in panel.annotation.value
    prior = panel.result
    for overrides, expected in [
        ({'kspace': np.ones((2, 2, 2))}, 'complex data'),
        ({'kspace': np.full((2, 2, 2), complex(np.nan, 1))}, 'non-finite'),
        ({'phase_convention': 'unknown ADC pair'}, 'phase convention'),
        ({'sample_times_s': np.array([[.004, .005], [.007, .008]])}, 'sample_times_s'),
        ({'metadata_json': '{}'}, 'timing/encoding'),
        ({'params_json': '{}'}, 'every acquisition parameter'),
    ]:
        with pytest.raises(ValueError, match=expected):
            panel.load_mapping_bytes(import_archive(engine, **overrides))
        assert panel.result is prior


def test_new_preview_clears_old_result_and_prompt_edits_are_marked_pending():
    panel = B0MappingPanel(engine=FakeEngine())
    panel._on_run(None)
    panel._thread.join(timeout=3)
    assert panel.result is not None
    panel.parameter_prompt.value = 'nx = 16'
    assert 'not applied' in panel.parameter_state.value
    panel._on_preview(None)
    assert panel.result is None
    assert panel.plan['params']['nx'] == 16
    assert panel.annotation.value == ''
    assert np.asarray(panel.map_figure.data[1].z).shape == (1, 1)
    assert 'currently applied' in panel.parameter_state.value


def test_stop_after_worker_return_before_queued_completion_discards_map():
    panel = B0MappingPanel(engine=FakeEngine())
    queue = []
    panel._dispatch = queue.append
    panel._on_run(None)
    panel._thread.join(timeout=3)
    panel._on_stop(None)
    for callback in queue:
        callback()
    assert panel.result is None
    assert panel.progress.bar_style == 'warning'
    assert panel.run_btn.disabled is False


def test_import_invalidates_a_finished_workers_queued_completion():
    engine = FakeEngine()
    panel = B0MappingPanel(engine=engine)
    queue = []
    panel._dispatch = queue.append
    panel._on_run(None)
    panel._thread.join(timeout=3)
    imported = panel.load_mapping_bytes(import_archive(engine))
    for callback in queue:
        callback()
    assert panel.result is imported
    assert panel.result['data_source'] == 'measured'


def test_worker_no_signal_error_is_visible_without_a_completed_map():
    engine = FakeEngine()
    def fail(*args, **kwargs):
        raise ValueError('No usable signal in one or both echoes.')
    engine.simulate_mapping = fail
    panel = B0MappingPanel(engine=engine)
    panel._on_run(None)
    panel._thread.join(timeout=3)
    assert panel.result is None
    assert 'No usable signal' in panel.status.value
    assert panel.progress.bar_style == 'danger'
    assert panel.run_btn.disabled is False


def test_real_engine_export_import_roundtrip_and_empty_signal_rejection(tmp_path):
    from src_v3_9 import b0_mapping
    panel = B0MappingPanel(engine=b0_mapping)
    panel._on_run(None)
    panel._thread.join(timeout=60)
    assert panel.result is not None, panel.last_error
    exported = panel.save_outputs(tmp_path / 'roundtrip') / 'mapping_data.npz'
    original = panel.result['field_hz'].copy()
    imported = panel.load_mapping_bytes(exported.read_bytes())
    np.testing.assert_allclose(imported['field_hz'], original, equal_nan=True)
    assert imported['data_source'] == 'simulation'
    with np.load(exported, allow_pickle=False) as data:
        empty = {key: data[key] for key in data.files}
    empty['data_source'] = np.array('measured')
    empty['kspace'] = np.zeros_like(empty['kspace'])
    stream = io.BytesIO()
    np.savez(stream, **empty)
    with pytest.raises(ValueError, match='No usable signal'):
        panel.load_mapping_bytes(stream.getvalue())
    assert panel.result is imported


def test_paired_acquisition_title_string_schema_and_pe_echo_preview():
    class PairedEngine(FakeEngine):
        DEFAULT_PARAMS = dict(FakeEngine.DEFAULT_PARAMS, acquisition_mode='paired_gre')
        PARAMETER_SCHEMA = dict(FakeEngine.PARAMETER_SCHEMA,
            acquisition_mode=dict(type='str', choices=['paired_gre', 'dual_gre'],
                                  default='paired_gre', help='Separate or shared excitation.'))

        def validate_params(self, overrides=None):
            p = dict(self.DEFAULT_PARAMS, **(overrides or {}))
            mode = p.pop('acquisition_mode')
            if mode not in self.PARAMETER_SCHEMA['acquisition_mode']['choices']:
                raise ValueError('Unknown acquisition_mode')
            return dict(FakeEngine().validate_params(p), acquisition_mode=mode)

        def build_mapping_plan(self, params):
            plan = super().build_mapping_plan(params)
            plan['sequences'] = [deepcopy(seq) for seq in plan['sequences'] for _ in range(2)]
            plan['scan_schedule'] = [dict(pe_index=pe, echo_index=echo,
                                         te_ms=4+4*echo) for pe in range(2) for echo in range(2)]
            return plan
    panel = B0MappingPanel(engine=PairedEngine())
    assert 'paired-TE GRE' in panel.mode.value
    assert 'Two separate' in panel.mode.value
    assert 'paired_gre, dual_gre' in panel.parameter_help.value
    panel._on_preview(None)
    assert len(panel.preview_selector.options) == 4
    assert 'PE 1/2' in panel.preview_selector.options[0][0]
    assert 'Echo 2' in panel.preview_selector.options[1][0]
    assert '4 programmed scans' in panel.plan_summary.value


def test_invalid_physics_result_keeps_truth_visible_but_blocks_quantitative_shim_interpretation():
    engine = FakeEngine()
    result = engine.simulate_mapping(engine.DEFAULT_PARAMS, progress=lambda _: None,
                                    cancel=threading.Event())
    result['field_hz'][:] = np.nan
    result['mask'][:] = False
    result['truth_mask'][:] = False
    result['object_mask'] = np.array([[True, True], [True, False]])
    result['metrics'].update(valid_map=False, quality_status='failed_signal',
                             slope_x_hz_per_mm=123., std_hz=999.)
    panel = B0MappingPanel(engine=engine)
    panel._render_result(result)
    assert 'not a quantitative B0 map' in panel.annotation.value
    assert 'slope_x_hz_per_mm' not in panel.annotation.value
    assert 'std_hz' not in panel.annotation.value
    assert 'Simulator field truth' in panel.map_figure.layout.annotations[1].text
    assert np.isfinite(np.asarray(panel.map_figure.data[1].z)).sum() == 3
    assert 'no B0 map' in panel.map_figure.layout.annotations[2].text
    result['field_hz'][0, 0] = 100.
    result['metrics']['quality_status'] = 'geometry_limited'
    panel._render_result(result)
    assert 'Apparent field' in panel.map_figure.layout.annotations[2].text
    assert 'nonquantitative' in panel.map_figure.layout.annotations[2].text
    engine.simulate_mapping = lambda *args, **kwargs: result
    panel._on_run(None)
    panel._thread.join(timeout=3)
    assert panel.progress.bar_style == 'warning'
    assert 'not valid for quantitative shimming' in panel.status.value


def test_b0_preview_focuses_encoding_but_can_show_full_tr():
    engine = FakeEngine()
    panel = B0MappingPanel(engine=engine)
    plan = engine.build_mapping_plan(engine.DEFAULT_PARAMS)
    for seq in plan['sequences']:
        trailing = seq['SectionConfig'].pop('s3')
        trailing['delay'] = 100_000.
        seq['SectionConfig']['TRRecovery'] = trailing
    panel._install_plan(plan)
    figure = panel.preview_box.children[0]
    assert figure.layout.xaxis.range[1] < 1000
    panel.show_full_tr.value = True
    assert figure.layout.xaxis.range[1] == 100300


def test_export_contract_maps_each_paired_scan_to_the_correct_sequence_and_te(tmp_path):
    from src_v3_9 import b0_mapping
    panel = B0MappingPanel(engine=b0_mapping)
    panel._on_preview(None)
    assert panel.plan is not None, panel.last_error
    target = panel.save_outputs(tmp_path / 'paired_plan')
    contract = json.loads((target / 'mapping_contract.json').read_text())
    assert len(contract['sequence_files']) == 2 * panel.plan['params']['matrix_y']
    for i, record in enumerate(contract['scan_schedule']):
        expected = panel.plan['scan_schedule'][i]
        assert record['scan_index'] == i
        assert record['sequence_file'] == contract['sequence_files'][i]
        assert record['pe_index'] == expected['pe_index']
        assert record['echo_index'] == expected['echo_index']
        assert record['te_ms'] == expected['te_ms']
        assert f'_pe_{record["pe_index"]:03d}_echo_{record["echo_index"]+1}.json' in record['sequence_file']
        exported = json.loads((target / record['sequence_file']).read_text())
        assert exported == panel.plan['sequences'][i]
        trajectory = b0_mapping.sequence_trajectory(exported, panel.plan['params'])
        actual_te_ms = np.interp(0, trajectory['k_per_mm'][0, :, 0],
                                 trajectory['sample_times_s'][0]) * 1000
        assert actual_te_ms == pytest.approx(record['te_ms'], abs=1e-9)


def _replace_npz_member(payload, name, replacement):
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(payload)) as source, zipfile.ZipFile(
            output, 'w', compression=zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            target.writestr(item.filename, replacement if item.filename == name else source.read(item))
    return output.getvalue()


def test_npz_preflight_rejects_compression_bomb_and_huge_declared_shapes_before_numpy_load(monkeypatch):
    panel = B0MappingPanel(engine=FakeEngine())
    payload = import_archive(panel.engine)
    bomb = _replace_npz_member(payload, 'kspace.npy', bytes(9 * 1024 * 1024))
    assert len(bomb) < 32_000
    header = io.BytesIO()
    np.lib.format.write_array_header_1_0(header, dict(descr='<c16', fortran_order=False,
                                                   shape=(2, 10**9, 10**9)))
    huge_shape = _replace_npz_member(payload, 'kspace.npy', header.getvalue())
    def unexpected(*args, **kwargs):
        raise AssertionError('Unsafe NPZ reached NumPy allocation')
    monkeypatch.setattr(np, 'load', unexpected)
    with pytest.raises(ValueError, match='uncompressed'):
        panel.load_mapping_bytes(bomb)
    with pytest.raises(ValueError, match='payload length|oversized'):
        panel.load_mapping_bytes(huge_shape)


def test_npz_preflight_rejects_object_duplicate_unknown_and_wrong_matrix_contract():
    engine = FakeEngine()
    panel = B0MappingPanel(engine=engine)
    with pytest.raises(ValueError, match='Object'):
        panel.load_mapping_bytes(import_archive(engine, kspace=np.array([object()], dtype=object)))
    with pytest.raises(ValueError, match='shape differs'):
        panel.load_mapping_bytes(import_archive(engine, kspace=np.ones((2, 3, 3), complex)))
    for name in ('../unexpected.npy', 'kspace.npy'):
        stream = io.BytesIO(import_archive(engine))
        with zipfile.ZipFile(stream, 'a') as archive:
            archive.writestr(name, b'not a numpy array')
        with pytest.raises(ValueError, match='duplicate or unsupported'):
            panel.load_mapping_bytes(stream.getvalue())


def test_upload_releases_file_content_after_success_and_failure():
    from datetime import datetime, timezone
    panel = B0MappingPanel(engine=FakeEngine())
    for content in (import_archive(panel.engine), b'not an NPZ'):
        panel.data_upload.value = (dict(name='data.npz', type='application/octet-stream',
            size=len(content), content=memoryview(content),
            last_modified=datetime(2026, 11, 17, tzinfo=timezone.utc)),)
        assert len(panel.data_upload.value) == 0
    assert 'ZIP' in panel.import_status.value or 'zip' in panel.import_status.value


def test_progress_is_coalesced_and_clear_releases_queued_result_arrays():
    engine = FakeEngine()
    original = engine.simulate_mapping
    def many_events(params, progress, cancel):
        for index in range(5000):
            progress(dict(step=index+1, total=5000, stage='Bounded progress'))
        return original(params, progress, cancel)
    engine.simulate_mapping = many_events
    panel = B0MappingPanel(engine=engine)
    queue = []
    panel._dispatch = queue.append
    panel._on_run(None)
    panel._thread.join(timeout=5)
    assert len(queue) == 2  # one progress callback and one terminal callback
    array_ref = weakref.ref(panel._pending_terminal[1][1]['field_hz'])
    prompt = panel.parameter_prompt.value
    panel.clear_results()
    gc.collect()
    assert array_ref() is None
    assert panel.plan is panel.result is None
    assert panel.parameter_prompt.value == prompt
    for callback in queue:
        callback()
    assert panel.result is None


def test_repeated_preview_clear_close_returns_widget_registry_to_baseline():
    import ipywidgets as widgets
    from ipywidgets.widgets import widget as registry
    foreign = widgets.Text(value='another panel')
    baseline = set(registry._instances)
    panel = B0MappingPanel(engine=FakeEngine())
    panel._on_preview(None)
    preview_count = len(registry._instances)
    for _ in range(15):
        panel._refresh_preview()
    assert len(registry._instances) == preview_count
    panel.clear_results()
    assert panel.preview_box.children == ()
    panel.close()
    gc.collect()
    assert set(registry._instances) == baseline
    assert foreign.comm is not None
    foreign.layout.close()
    foreign.style.close()
    foreign.close()


def test_close_refuses_to_destroy_widgets_while_noncooperative_worker_runs():
    engine = FakeEngine()
    entered, release = threading.Event(), threading.Event()
    def blocked(*args, **kwargs):
        entered.set()
        release.wait(3)
        raise engine.MappingCancelled()
    engine.simulate_mapping = blocked
    panel = B0MappingPanel(engine=engine)
    panel._on_run(None)
    assert entered.wait(timeout=3)
    try:
        with pytest.raises(RuntimeError, match='still stopping'):
            panel.close(timeout=.01)
        assert not panel._closed
        assert panel.widget.comm is not None
        with pytest.raises(RuntimeError, match='Stop and wait'):
            panel.clear_results()
    finally:
        release.set()
        panel._thread.join(timeout=3)
    panel.close()
    assert panel._closed
    assert panel.widget.comm is None
    panel._on_run(None)
    with pytest.raises(RuntimeError, match='closed'):
        panel.load_mapping_bytes(b'')


def test_resource_reservation_rejects_overlapping_system_task_and_releases_after_start_error(monkeypatch):
    from src_v3_9.runtime_resources import reserve_task, active_task
    engine = FakeEngine()
    panel = B0MappingPanel(engine=engine)
    with reserve_task('another system task'):
        panel._on_run(None)
        assert engine.calls == 0
        assert 'another system task' in panel.last_error
    def fail_start(self):
        raise RuntimeError('thread creation failed')
    monkeypatch.setattr(threading.Thread, 'start', fail_start)
    panel._on_run(None)
    assert active_task() is None
    assert panel._thread is None
    assert 'thread creation failed' in panel.last_error

