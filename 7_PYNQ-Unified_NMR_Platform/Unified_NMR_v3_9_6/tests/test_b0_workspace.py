"""Disk workflow and interruption/integrity tests without widgets or FPGA."""
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import sys
import zipfile

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src_v3_9 import b0_mapping
from src_v3_9.b0_workspace import MappingWorkspace, MAX_RECORD_BYTES


@pytest.fixture
def workspace(tmp_path):
    return MappingWorkspace.create(tmp_path / 'map', {'matrix_x': 8, 'matrix_y': 8})


def record_one(workspace, index=0):
    entry = workspace.entries[index]
    data = np.arange(8, dtype=np.float64).astype(np.complex128) + 1j
    workspace.record(index, data, 'simulation', entry['params'], entry['hash'])
    return data


def test_create_record_restart_and_resume_keep_each_scan_bound(workspace):
    assert len(workspace.entries) == 16
    assert workspace.next_pending() == 0
    assert len(list((workspace.directory / 'sequences').glob('*.json'))) == 16
    data = record_one(workspace)
    resumed = MappingWorkspace.load(workspace.directory)
    assert resumed.next_pending() == 1
    record = resumed.read_record(0)
    np.testing.assert_array_equal(record['samples'], np.atleast_2d(data))
    assert record['sequence'] == resumed.read_sequence(0)
    assert record['params'] == resumed.entries[0]['params']
    assert record['sequence_hash'] == resumed.entries[0]['hash']
    assert record['schedule']['echo_index'] == 0
    with pytest.raises(ValueError, match='already completed'):
        record_one(resumed)
    with pytest.raises(ValueError, match='no current completed'):
        resumed.read_record(1)


def test_single_override_preserves_every_other_file_and_archives_old_sequence(workspace):
    record_one(workspace)
    old = workspace.read_sequence(0)
    others = {entry['file']: (workspace.directory / entry['file']).read_bytes()
              for entry in workspace.entries[1:]}
    changed = deepcopy(old)
    changed['SectionConfig'][next(iter(changed['SectionConfig']))]['delay'] += 5
    workspace.save_sequence(0, changed)
    assert workspace.entries[0]['status'] == 'pending'
    assert workspace.read_sequence(0) == changed
    assert any(json.loads(path.read_text()) == old for path in
               (workspace.directory / 'history').glob('scan_0000_*.json'))
    for filename, raw in others.items():
        assert (workspace.directory / filename).read_bytes() == raw
    with pytest.raises(ValueError, match='no current completed'):
        workspace.read_record(0)


def test_external_edit_invalidates_only_its_completed_step(workspace):
    record_one(workspace, 0)
    record_one(workspace, 1)
    filename = workspace.directory / workspace.entries[1]['file']
    filename.write_text(filename.read_text() + '\n', encoding='utf-8')
    resumed = MappingWorkspace.load(workspace.directory)
    assert [entry['status'] for entry in resumed.entries[:2]] == ['completed', 'pending']
    assert resumed.next_pending() == 1


def test_regenerate_pending_preserves_completed_params_and_bytes(workspace):
    record_one(workspace)
    old_entry = deepcopy(workspace.entries[0])
    old_bytes = (workspace.directory / old_entry['file']).read_bytes()
    workspace.regenerate_remaining({'te1_ms': 2.0, 'te2_ms': 2.3})
    resumed = MappingWorkspace.load(workspace.directory)
    assert resumed.params['te1_ms'] == 2.0
    assert resumed.entries[0] == old_entry
    assert (workspace.directory / old_entry['file']).read_bytes() == old_bytes
    assert resumed.entries[1]['params']['te1_ms'] == 2.0
    assert resumed.read_record(0)['params']['te1_ms'] == 1.7
    before = (workspace.directory / 'mapping_checkpoint.json').read_bytes()
    for override in ({'matrix_x': 16}, {'matrix_y': 16}, {'acquisition_mode': 'dual_gre'}):
        with pytest.raises(ValueError, match='matrix dimensions|acquisition mode'):
            resumed.regenerate_remaining(override)
    assert (workspace.directory / 'mapping_checkpoint.json').read_bytes() == before


def test_stale_or_invalid_samples_never_commit(workspace):
    entry = deepcopy(workspace.entries[0])
    for data in (np.ones(8), np.ones(9, complex), np.ones((2, 8), complex),
                 np.full(8, complex(np.nan, 1))):
        with pytest.raises(ValueError, match='finite complex'):
            workspace.record(0, data, 'simulation', entry['params'], entry['hash'])
    with pytest.raises(ValueError, match='stale samples'):
        workspace.record(0, np.ones(8, complex), 'simulation', entry['params'], 'wronghash')
    altered = dict(entry['params'], te2_ms=2.1)
    with pytest.raises(ValueError, match='stale samples'):
        workspace.record(0, np.ones(8, complex), 'simulation', altered, entry['hash'])
    assert MappingWorkspace.load(workspace.directory).entries[0]['status'] == 'pending'
    assert not (workspace.directory / 'records').exists()


def test_atomic_record_failure_leaves_uncommitted_scan_pending(workspace, monkeypatch):
    original = workspace._checkpoint
    monkeypatch.setattr(workspace, '_checkpoint', lambda: (_ for _ in ()).throw(OSError('disk failure')))
    with pytest.raises(OSError, match='disk failure'):
        record_one(workspace)
    monkeypatch.setattr(workspace, '_checkpoint', original)
    resumed = MappingWorkspace.load(workspace.directory)
    assert resumed.next_pending() == 0
    assert len(list((workspace.directory / 'records').glob('*.npz'))) == 1
    # An orphaned complete payload does not imply that acquisition committed.
    with pytest.raises(ValueError, match='no current completed'):
        resumed.read_record(0)


def test_interrupted_sequence_replacement_recovers_params_and_sequence_together(workspace, monkeypatch):
    original = workspace._checkpoint
    monkeypatch.setattr(workspace, '_checkpoint', lambda: (_ for _ in ()).throw(OSError('power lost')))
    with pytest.raises(OSError, match='power lost'):
        workspace.regenerate_remaining({'te1_ms': 2.0, 'te2_ms': 2.3})
    monkeypatch.setattr(workspace, '_checkpoint', original)
    resumed = MappingWorkspace.load(workspace.directory)
    expected = b0_mapping.build_mapping_plan(dict(resumed.params, te1_ms=2.0, te2_ms=2.3))
    assert resumed.entries[0]['params']['te1_ms'] == 2.0
    assert resumed.read_sequence(0) == expected['sequences'][0]
    assert resumed.entries[1]['params']['te1_ms'] == 1.7
    assert not (workspace.directory / 'mapping_mutation.json').exists()


def test_load_engine_manifest_and_legacy_panel_contract(tmp_path):
    plan = b0_mapping.build_mapping_plan({'matrix_x': 8, 'matrix_y': 8})
    folder = tmp_path / 'old_export'
    b0_mapping.export_mapping_plan(plan, folder)
    loaded = MappingWorkspace.load(folder)
    assert loaded.next_pending() == 0
    assert len(loaded.entries) == 16
    # Older panel contract adds display-only schedule keys.
    manifest = json.loads((folder / 'mapping_manifest.json').read_text())
    for index, item in enumerate(manifest['scan_schedule']):
        item.update(scan_index=index, sequence_file=manifest['sequence_files'][index])
    (folder / 'mapping_contract.json').write_text(json.dumps(manifest))
    assert MappingWorkspace.load(folder).entries[0]['schedule'] == plan['scan_schedule'][0]


@pytest.mark.parametrize('filename', ['../escape.json', '/absolute.json', 'C:/escape.json', 'sequences\\escape.json'])
def test_reject_path_traversal(workspace, filename):
    contract_file = workspace.directory / 'mapping_contract.json'
    contract = json.loads(contract_file.read_text())
    contract['sequence_files'][0] = filename
    contract_file.write_text(json.dumps(contract))
    with pytest.raises(ValueError):
        MappingWorkspace.load(workspace.directory)


def test_reject_symlink_without_writing_target(workspace, tmp_path):
    target = tmp_path / 'outside.json'
    target.write_text('{}')
    path = workspace.directory / workspace.entries[0]['file']
    path.unlink()
    try:
        path.symlink_to(target)
    except OSError:
        pytest.skip('Host does not permit symlink creation')
    with pytest.raises(ValueError, match='symbolic'):
        workspace.refresh()
    assert target.read_text() == '{}'


def test_record_integrity_and_zip_bomb_are_rejected_before_numpy_load(workspace, monkeypatch):
    record_one(workspace)
    entry = workspace.entries[0]
    record_file = workspace.directory / entry['record_file']
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('samples.npy', b'0' * (MAX_RECORD_BYTES + 1))
        archive.writestr('metadata_json.npy', b'0')
    record_file.write_bytes(payload.getvalue())
    entry['record_hash'] = hashlib.sha256(payload.getvalue()).hexdigest()
    workspace._checkpoint()
    monkeypatch.setattr(np, 'load', lambda *a, **k: pytest.fail('Allocated before header validation'))
    with pytest.raises(ValueError, match='uncompressed size'):
        workspace.read_record(0)
    assert MappingWorkspace.load(workspace.directory).entries[0]['status'] == 'pending'


def test_sequence_size_and_section_count_limits(workspace):
    sequence = workspace.read_sequence(0)
    sequence['extra'] = 'x' * (1024 * 1024)
    with pytest.raises(ValueError, match='1 MiB'):
        workspace.save_sequence(0, sequence)
    sequence = {'ExpConfig': {}, 'SectionConfig': {str(i): {'section_id': i} for i in range(2049)}}
    with pytest.raises(ValueError, match='2048 sections'):
        workspace.save_sequence(0, sequence)


def test_all_completed_resumes_without_repeating_scans(workspace):
    for index in range(len(workspace.entries)):
        record_one(workspace, index)
    assert MappingWorkspace.load(workspace.directory).next_pending() is None


def test_dual_echo_records_require_two_echoes(tmp_path):
    workspace = MappingWorkspace.create(tmp_path / 'dual', {
        'matrix_x': 8, 'matrix_y': 8, 'acquisition_mode': 'dual_gre', 'te2_ms': 4.0})
    entry = workspace.entries[0]
    assert len(workspace.entries) == 8 and entry['schedule']['echo_index'] is None
    with pytest.raises(ValueError, match='shape'):
        workspace.record(0, np.ones(8, complex), 'measured', entry['params'], entry['hash'],
                         acquisition_state={'shim_dacs': [0] * 8})
    data = np.ones((2, 8), complex)
    workspace.record(0, data, 'measured', entry['params'], entry['hash'],
                     acquisition_state={'shim_dacs': [0] * 8})
    np.testing.assert_array_equal(workspace.read_record(0)['samples'], data)


@pytest.mark.parametrize('mutation', ['schedule', 'identity', 'matrix', 'alias_path'])
def test_malformed_checkpoint_or_contract_never_mixes_scan_identity(workspace, mutation):
    if mutation == 'alias_path':
        path = workspace.directory / 'mapping_contract.json'
        payload = json.loads(path.read_text())
        payload['sequence_files'][0] = 'sequences//scan_0000.json'
    else:
        path = workspace.directory / 'mapping_checkpoint.json'
        payload = json.loads(path.read_text())
        entry = payload['entries'][0]
        if mutation == 'schedule':
            entry['schedule']['pe_index'] = 7
        elif mutation == 'identity':
            entry['id'] = '../other_scan'
        else:
            entry['params']['matrix_x'] = 16
    path.write_text(json.dumps(payload))
    with pytest.raises(ValueError):
        MappingWorkspace.load(workspace.directory)


def test_wrong_sample_header_is_rejected_before_allocation(workspace, monkeypatch):
    record_one(workspace)
    header = io.BytesIO()
    np.lib.format.write_array_header_1_0(header, dict(descr='<c16', fortran_order=False,
                                                   shape=(2, 10**9)))
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, 'w') as archive:
        archive.writestr('samples.npy', header.getvalue())
        metadata = io.BytesIO()
        np.save(metadata, np.array('{}'))
        archive.writestr('metadata_json.npy', metadata.getvalue())
    entry = workspace.entries[0]
    (workspace.directory / entry['record_file']).write_bytes(payload.getvalue())
    entry['record_hash'] = hashlib.sha256(payload.getvalue()).hexdigest()
    monkeypatch.setattr(np, 'load', lambda *a, **k: pytest.fail('Allocated invalid declared shape'))
    with pytest.raises(ValueError, match='array header'):
        workspace.read_record(0)


def test_total_sequence_json_budget_checked_before_loading_objects(workspace, monkeypatch):
    for entry in workspace.entries[:5]:
        path = workspace.directory / entry['file']
        path.write_bytes(b' ' * (900 * 1024))
    # Valid individual sizes, excessive aggregate; reject before parsing any scan.
    with pytest.raises(ValueError, match='4 MiB total'):
        workspace.refresh()


def test_single_sequence_update_cannot_exceed_total_budget(workspace):
    sequence = workspace.read_sequence(0)
    sequence['padding'] = 'x' * (900 * 1024)
    for index in range(4):
        workspace.save_sequence(index, sequence)
    before = (workspace.directory / workspace.entries[4]['file']).read_bytes()
    with pytest.raises(ValueError, match='4 MiB total'):
        workspace.save_sequence(4, sequence)
    assert (workspace.directory / workspace.entries[4]['file']).read_bytes() == before


def test_legacy_one_dimensional_samples_are_normalized_on_read(workspace):
    data = record_one(workspace)
    entry = workspace.entries[0]
    path = workspace.directory / entry['record_file']
    with np.load(path, allow_pickle=False) as archive:
        metadata = archive['metadata_json'].copy()
    np.savez_compressed(path, samples=data, metadata_json=metadata)
    entry['record_hash'] = hashlib.sha256(path.read_bytes()).hexdigest()
    workspace._checkpoint()
    assert MappingWorkspace.load(workspace.directory).read_record(0)['samples'].shape == (1, 8)


def test_export_copy_preserves_actual_edits_and_only_current_complete_records(workspace, tmp_path):
    sequence = workspace.read_sequence(0)
    sequence['SectionConfig']['TRRecovery']['delay'] += 10
    workspace.save_sequence(0, sequence)
    record_one(workspace)
    record_one(workspace, 1)
    workspace.save_sequence(1, workspace.read_sequence(1))
    (workspace.directory / 'unrelated.txt').write_text('do not export')
    copied = workspace.export_copy(tmp_path / 'copy')
    assert copied.read_sequence(0) == sequence
    assert copied.read_record(0)['sequence'] == sequence
    assert copied.entries[1]['status'] == 'pending'
    assert 'record_file' not in copied.entries[1]
    assert not (copied.directory / 'history').exists()
    assert not (copied.directory / 'unrelated.txt').exists()
    assert len(list((copied.directory / 'records').glob('*.npz'))) == 1
    assert MappingWorkspace.load(copied.directory).next_pending() == 1
    with pytest.raises(FileExistsError):
        workspace.export_copy(copied.directory)
    with pytest.raises(ValueError, match='outside'):
        workspace.export_copy(workspace.directory / 'nested')


def test_measured_acquisition_state_persists_with_commanded_shims(workspace):
    entry = workspace.entries[0]
    state = {'shim_dacs': [0, 12, 2048, 4095, 4, 5, 6, 7],
             'source': 'software-commanded; not hardware readback'}
    workspace.record(0, np.ones(8, complex), 'measured', entry['params'], entry['hash'],
                     acquisition_state=state)
    state['shim_dacs'][0] = 123  # Caller mutation cannot alter the durable record.
    resumed = MappingWorkspace.load(workspace.directory)
    assert resumed.entries[0]['status'] == 'completed'
    result = resumed.read_record(0)
    assert result['acquisition_state']['shim_dacs'] == [0, 12, 2048, 4095, 4, 5, 6, 7]
    assert result['acquisition_state']['source'].startswith('software-commanded')


@pytest.mark.parametrize('state', [None, {}, {'shim_dacs': [0] * 7},
    {'shim_dacs': [0] * 7 + [True]}, {'shim_dacs': [0] * 7 + [1.0]},
    {'shim_dacs': [0] * 7 + [-1]}, {'shim_dacs': [0] * 7 + [4096]},
    {'shim_dacs': [0] * 8, 'note': 'x' * 257},
    {'shim_dacs': [0] * 8, 'timestamp': float('nan')},
    {'shim_dacs': [0] * 8, 'nested': {'a': {'b': {'c': 1}}}}])
def test_invalid_measured_context_never_commits(workspace, state):
    entry = workspace.entries[0]
    with pytest.raises(ValueError, match='acquisition_state'):
        workspace.record(0, np.ones(8, complex), 'measured', entry['params'], entry['hash'],
                         acquisition_state=state)
    assert MappingWorkspace.load(workspace.directory).entries[0]['status'] == 'pending'
    assert not (workspace.directory / 'records').exists()


def test_legacy_measured_without_context_remains_completed_and_returns_none(workspace):
    entry = workspace.entries[0]
    workspace.record(0, np.ones(8, complex), 'measured', entry['params'], entry['hash'],
                     acquisition_state={'shim_dacs': [24] * 8})
    entry = workspace.entries[0]
    path = workspace.directory / entry['record_file']
    with np.load(path, allow_pickle=False) as archive:
        samples = archive['samples'].copy()
        metadata = json.loads(archive['metadata_json'].item())
    metadata.pop('acquisition_state')
    np.savez_compressed(path, samples=samples, metadata_json=json.dumps(metadata))
    entry['record_hash'] = hashlib.sha256(path.read_bytes()).hexdigest()
    workspace._checkpoint()
    resumed = MappingWorkspace.load(workspace.directory)
    assert resumed.entries[0]['status'] == 'completed'
    assert resumed.read_record(0)['acquisition_state'] is None
