"""Resumable per-scan B0 folders. No widgets, FPGA access or implicit acquisition.

Callers serialize mutations with the application resource guard. A checkpoint is
committed only after a complete immutable record exists. Per-entry parameters,
not the current global defaults, describe previously acquired scans.
Concurrent writers from multiple kernels/processes are not supported: the GUI
guard serializes one kernel only. Close other writers before resuming a folder.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import io
import json
import math
import os
from pathlib import Path, PurePosixPath
import uuid
import zipfile

import numpy as np

from . import b0_mapping as engine

MAX_SEQUENCE_BYTES = 1024 * 1024
MAX_TOTAL_SEQUENCE_BYTES = 4 * 1024 * 1024
MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_RECORD_BYTES = 5 * 1024 * 1024
MAX_STEPS = 128
CHECKPOINT = 'mapping_checkpoint.json'


def _json_bytes(value):
    return (json.dumps(value, indent=2, allow_nan=False) + '\n').encode('utf-8')


def _decode(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f'Duplicate JSON key: {key}')
            result[key] = value
        return result
    def invalid(value):
        raise ValueError(f'Non-finite JSON value: {value}')
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid)


def _hash(raw):
    return hashlib.sha256(raw).hexdigest()


def _is_link(path):
    return path.is_symlink() or getattr(path, 'is_junction', lambda: False)()


def _schedule(schedule, params, index):
    if not isinstance(schedule, dict):
        raise ValueError('Scan schedule must be an object.')
    paired = params['acquisition_mode'] == 'paired_gre'
    pe = index // 2 if paired else index
    echo = index % 2 if paired else None
    if (type(schedule.get('pe_index')) is not int or schedule['pe_index'] != pe
            or schedule.get('echo_index') != echo
            or paired and type(schedule.get('echo_index')) is not int):
        raise ValueError('Scan schedule does not match the ordered acquisition schema.')
    te = schedule.get('te_ms')
    if isinstance(te, bool) or not isinstance(te, (int, float)) or not math.isfinite(te) or te <= 0:
        raise ValueError('Scan schedule requires a finite positive programmed TE.')
    return deepcopy(schedule)


def _acquisition_state(value, *, required=False):
    """Validate software-known commanded state; this does not certify readback."""
    if value is None:
        if required:
            raise ValueError('Measured scans require acquisition_state with eight commanded shim_dacs.')
        return None
    if not isinstance(value, dict) or not 1 <= len(value) <= 16:
        raise ValueError('acquisition_state must be a small object with at most 16 fields.')
    shims = value.get('shim_dacs')
    if (not isinstance(shims, list) or len(shims) != 8
            or any(type(item) is not int or not 0 <= item <= 4095 for item in shims)):
        raise ValueError('acquisition_state.shim_dacs must contain eight integers from 0 to 4095.')

    def bounded(item, depth=0):
        if depth > 3:
            raise ValueError('acquisition_state is too deeply nested.')
        if isinstance(item, dict):
            if len(item) > 16 or any(not isinstance(key, str) or not 1 <= len(key) <= 64 for key in item):
                raise ValueError('acquisition_state contains too many or oversized fields.')
            for child in item.values():
                bounded(child, depth + 1)
        elif isinstance(item, list):
            if len(item) > 64:
                raise ValueError('acquisition_state lists must contain at most 64 items.')
            for child in item:
                bounded(child, depth + 1)
        elif isinstance(item, str):
            if len(item) > 256:
                raise ValueError('acquisition_state strings must be at most 256 characters.')
        elif item is None or type(item) is bool:
            pass
        elif type(item) in (int, float):
            if type(item) is int and item.bit_length() > 64:
                raise ValueError('acquisition_state integers must fit within 64 bits.')
            if not math.isfinite(item):
                raise ValueError('acquisition_state numeric values must be finite.')
        else:
            raise ValueError('acquisition_state must contain bounded JSON values.')

    bounded(value)
    if len(_json_bytes(value)) > 4096:
        raise ValueError('acquisition_state exceeds the 4 KiB metadata limit.')
    return deepcopy(value)


def _sequence_bytes(sequence):
    if not isinstance(sequence, dict) or not isinstance(sequence.get('ExpConfig'), dict):
        raise ValueError('Sequence requires ExpConfig and SectionConfig objects.')
    sections = sequence.get('SectionConfig')
    if not isinstance(sections, dict) or not 1 <= len(sections) <= 2048:
        raise ValueError('Sequence must have 1–2048 sections.')
    ids = []
    for section in sections.values():
        if not isinstance(section, dict):
            raise ValueError('Every section must be an object.')
        identifier = section.get('section_id')
        if type(identifier) is not int or not 0 <= identifier < 2048:
            raise ValueError('Section IDs must be integers from 0 to 2047.')
        ids.append(identifier)
    if len(set(ids)) != len(ids):
        raise ValueError('Section IDs must be unique.')
    raw = _json_bytes(sequence)
    if len(raw) > MAX_SEQUENCE_BYTES:
        raise ValueError('Sequence exceeds 1 MiB.')
    return raw


class MappingWorkspace:
    def __init__(self, directory):
        original = Path(directory).expanduser().absolute()
        if _is_link(original):
            raise ValueError('Workspace root must not be a symbolic link.')
        self.directory = original.resolve()
        self.params = {}
        self.entries = []
        self._contract = {}
        self._verified_records = {}

    def _path(self, relative):
        if not isinstance(relative, str) or not relative or '\\' in relative or ':' in relative:
            raise ValueError('Workspace filenames must be relative POSIX paths.')
        rel = PurePosixPath(relative)
        if (rel.is_absolute() or not rel.parts or str(rel) != relative
                or any(part in ('..', '.') or part.rstrip(' .') != part for part in rel.parts)):
            raise ValueError('Path traversal is not allowed.')
        reserved = {'CON', 'PRN', 'AUX', 'NUL'} | {f'{prefix}{n}' for prefix in ('COM', 'LPT') for n in range(1, 10)}
        if any(part.split('.')[0].upper() in reserved for part in rel.parts):
            raise ValueError('Reserved device filenames are not allowed.')
        path = self.directory.joinpath(*rel.parts)
        current = self.directory
        if _is_link(current):
            raise ValueError('Workspace root became a symbolic link.')
        for part in rel.parts:
            current = current / part
            if _is_link(current):
                raise ValueError('Workspace symbolic links are not allowed.')
        if not path.resolve().is_relative_to(self.directory):
            raise ValueError('Path escapes the workspace.')
        return path

    def _read(self, relative, limit=MAX_JSON_BYTES):
        path = self._path(relative)
        if path.stat().st_size > limit:
            raise ValueError(f'{relative} exceeds its size limit.')
        with path.open('rb') as stream:
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ValueError(f'{relative} exceeds its size limit.')
        return raw

    def _check_sequence_budget(self, files, replacements=None):
        replacements = replacements or {}
        total = 0
        for filename in files:
            if (not isinstance(filename, str) or not filename.lower().endswith('.json')
                    or filename.lower() in {CHECKPOINT, 'mapping_contract.json',
                        'mapping_manifest.json', 'mapping_mutation.json'}
                    or filename.split('/')[0].lower() in {'records', 'history'}):
                raise ValueError('Sequence filename conflicts with workspace metadata/history.')
            size = (len(replacements[filename]) if filename in replacements
                    else self._path(filename).stat().st_size)
            if size > MAX_SEQUENCE_BYTES:
                raise ValueError('A sequence exceeds 1 MiB.')
            total += size
        if total > MAX_TOTAL_SEQUENCE_BYTES:
            raise ValueError('Workspace sequences exceed the 4 MiB total JSON limit.')

    def _write(self, relative, raw):
        path = self._path(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
        try:
            with temporary.open('xb') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            self._path(relative)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    @classmethod
    def create(cls, directory, params=None):
        plan = engine.build_mapping_plan(params)
        payloads = [_sequence_bytes(sequence) for sequence in plan['sequences']]
        if sum(map(len, payloads)) > MAX_TOTAL_SEQUENCE_BYTES:
            raise ValueError('Workspace sequences exceed the 4 MiB total JSON limit.')
        workspace = cls(directory)
        workspace.directory.mkdir(parents=True, exist_ok=False)
        workspace.params = deepcopy(plan['params'])
        for index, (raw, schedule) in enumerate(zip(payloads, plan['scan_schedule'])):
            name = f'sequences/scan_{index:04d}.json'
            workspace._write(name, raw)
            workspace.entries.append(dict(id=f'scan_{index:04d}', index=index, file=name,
                schedule=deepcopy(schedule), status='pending', hash=_hash(raw),
                params=deepcopy(plan['params'])))
        workspace._update_contract(plan)
        workspace._checkpoint()
        return workspace

    @classmethod
    def load(cls, directory):
        workspace = cls(directory)
        workspace.refresh()
        return workspace

    def _entry(self, index):
        if type(index) is not int or not 0 <= index < len(self.entries):
            raise IndexError('Scan index is outside this workspace.')
        return self.entries[index]

    def _checkpoint(self):
        self._write(CHECKPOINT, _json_bytes(dict(format_version=1, params=self.params,
            entries=self.entries)))

    def _update_contract(self, plan):
        self._contract = dict(format_version=1, params=deepcopy(self.params),
            metadata=deepcopy(plan['metadata']),
            metadata_scope='Nominal global parameters; individual sequences and records are authoritative.',
            sequence_files=[entry['file'] for entry in self.entries],
            scan_schedule=[deepcopy(entry['schedule']) for entry in self.entries],
            per_step_parameters_required=True,
            **{key: plan[key].tolist() for key in ('kx_per_mm', 'ky_per_mm', 'sample_times_s')})
        self._write('mapping_contract.json', _json_bytes(self._contract))

    def refresh(self):
        self._recover_mutation()
        contract_name = ('mapping_contract.json' if self._path('mapping_contract.json').exists()
                         else 'mapping_manifest.json')
        contract = _decode(self._read(contract_name))
        params = engine.validate_params(contract['params'])
        files, schedules = contract['sequence_files'], contract['scan_schedule']
        if (not isinstance(files, list) or not 1 <= len(files) <= MAX_STEPS
                or not all(isinstance(name, str) for name in files)
                or len({name.casefold() for name in files}) != len(files)):
            raise ValueError('Workspace requires 1–128 unique sequence files.')
        expected_count = params['matrix_y'] * (2 if params['acquisition_mode'] == 'paired_gre' else 1)
        if not isinstance(schedules, list) or len(files) != expected_count or len(schedules) != len(files):
            raise ValueError('Sequence count does not match the acquisition schema.')
        self._check_sequence_budget(files)
        checkpoint = None
        if self._path(CHECKPOINT).exists():
            checkpoint = _decode(self._read(CHECKPOINT))
            if checkpoint.get('format_version') != 1 or len(checkpoint.get('entries', [])) != len(files):
                raise ValueError('Invalid mapping checkpoint schema.')
            params = engine.validate_params(checkpoint['params'])
        entries = []
        sequences = []
        changed = checkpoint is None
        for index, filename in enumerate(files):
            raw = self._read(filename, MAX_SEQUENCE_BYTES)
            sequence = _decode(raw)
            _sequence_bytes(sequence)
            sequences.append(sequence)
            digest = _hash(raw)
            schedule = _schedule(schedules[index], params, index)
            schedule = {key: value for key, value in schedule.items()
                        if key not in ('scan_index', 'sequence_file')}
            if checkpoint is None:
                entry = dict(id=f'scan_{index:04d}', index=index, file=filename,
                             schedule=schedule, status='pending', hash=digest, params=deepcopy(params))
            else:
                entry = deepcopy(checkpoint['entries'][index])
                if (entry.get('index') != index or entry.get('file') != filename
                        or entry.get('id') != f'scan_{index:04d}'
                        or entry.get('status') not in ('pending', 'completed')):
                    raise ValueError('Checkpoint entry identity/status mismatch.')
                entry['params'] = engine.validate_params(entry['params'])
                for key in ('matrix_x', 'matrix_y', 'acquisition_mode'):
                    if entry['params'][key] != params[key]:
                        raise ValueError('Checkpoint changes the acquisition matrix or mode.')
                entry['schedule'] = _schedule(entry['schedule'], entry['params'], index)
                if digest != entry.get('hash'):
                    entry.update(hash=digest, status='pending')
                    changed = True
            entries.append(entry)
        self.params, self.entries, self._contract = params, entries, contract
        for entry in self.entries:
            if entry['status'] == 'completed':
                try:
                    raw = self._record_bytes(entry)
                    binding = self._record_binding(entry)
                    if self._verified_records.get(entry['index']) != binding:
                        self._decode_record(entry['index'], raw, sequences[entry['index']])
                        self._verified_records[entry['index']] = binding
                except (ValueError, KeyError, OSError, zipfile.BadZipFile):
                    entry['status'] = 'pending'
                    changed = True
            if entry['status'] != 'completed':
                self._verified_records.pop(entry['index'], None)
        if changed:
            self._checkpoint()
        return self

    def next_pending(self):
        self.refresh()
        return next((entry['index'] for entry in self.entries if entry['status'] == 'pending'), None)

    def begin_measurement(self):
        """Start a full fresh acquisition; old records remain available on disk.

        One atomic checkpoint prevents records from an earlier run being used
        after interruption. Sequence files and their per-file parameters stay
        authoritative, including manual edits.
        """
        self.refresh()
        run_id = uuid.uuid4().hex
        if any(entry['status'] == 'completed' for entry in self.entries):
            self._write(f'history/measurement_{run_id}.json', self._read(CHECKPOINT))
        if self._path('map_summary.json').is_file():
            self._write(f'history/map_summary_{run_id}.json', self._read('map_summary.json'))
        for entry in self.entries:
            entry['status'] = 'pending'
            for key in ('record_file', 'record_hash'):
                entry.pop(key, None)
        self._verified_records.clear()
        self._checkpoint()
        self._write('map_summary.json', _json_bytes({'status': 'running', 'complete': False}))

    def read_sequence(self, index):
        entry = self._entry(index)
        sequence = _decode(self._read(entry['file'], MAX_SEQUENCE_BYTES))
        _sequence_bytes(sequence)
        return sequence

    def _recover_mutation(self):
        """Roll one interrupted sequence replacement forward before resuming."""
        if not self._path('mapping_mutation.json').exists():
            return
        mutation = _decode(self._read('mapping_mutation.json'))
        checkpoint = _decode(self._read(CHECKPOINT))
        index = mutation['index']
        if type(index) is not int or not 0 <= index < len(checkpoint['entries']):
            raise ValueError('Invalid mutation scan index.')
        old, new = checkpoint['entries'][index], mutation['entry']
        if (new.get('file') != old['file'] or new.get('id') != old['id']
                or new.get('index') != index or new.get('status') != 'pending'):
            raise ValueError('Invalid mutation entry identity.')
        new['params'] = engine.validate_params(new['params'])
        new['schedule'] = _schedule(new['schedule'], new['params'], index)
        for key in ('matrix_x', 'matrix_y', 'acquisition_mode'):
            if new['params'][key] != checkpoint['params'][key]:
                raise ValueError('Mutation changes the acquisition schema.')
        raw = self._read(mutation['staged_file'], MAX_SEQUENCE_BYTES)
        _sequence_bytes(_decode(raw))
        if _hash(raw) != new['hash']:
            raise ValueError('Staged mutation checksum mismatch.')
        self._check_sequence_budget([entry['file'] for entry in checkpoint['entries']],
                                    {new['file']: raw})
        self._write(new['file'], raw)
        checkpoint['entries'][index] = new
        self._write(CHECKPOINT, _json_bytes(checkpoint))
        self._path('mapping_mutation.json').unlink()
        self._path(mutation['staged_file']).unlink(missing_ok=True)

    def _replace_sequence(self, entry, raw, params=None, schedule=None):
        self._check_sequence_budget([item['file'] for item in self.entries], {entry['file']: raw})
        previous = self._read(entry['file'], MAX_SEQUENCE_BYTES)
        self._write(f'history/{entry["id"]}_{uuid.uuid4().hex}.json', previous)
        new = deepcopy(entry)
        new.update(hash=_hash(raw), status='pending')
        if params is not None:
            new['params'] = deepcopy(params)
        if schedule is not None:
            new['schedule'] = deepcopy(schedule)
        staged = f'history/staged_{uuid.uuid4().hex}.json'
        self._write(staged, raw)
        self._write('mapping_mutation.json', _json_bytes(dict(index=entry['index'],
            entry=new, staged_file=staged)))
        self._write(entry['file'], raw)
        entry.clear()
        entry.update(new)
        self._checkpoint()
        self._path('mapping_mutation.json').unlink()
        self._path(staged).unlink(missing_ok=True)

    def save_sequence(self, index, sequence):
        raw = _sequence_bytes(sequence)
        self.refresh()
        self._replace_sequence(self._entry(index), raw)
        self._checkpoint()

    def regenerate_remaining(self, params):
        self.refresh()
        merged = engine.validate_params(dict(self.params, **params))
        for key in ('matrix_x', 'matrix_y', 'acquisition_mode'):
            if merged[key] != self.params[key]:
                raise ValueError('Regeneration must keep matrix dimensions and acquisition mode unchanged.')
        plan = engine.build_mapping_plan(merged)
        if len(plan['sequences']) != len(self.entries):
            raise ValueError('Regeneration must preserve the acquisition step count.')
        prepared = [(entry, _sequence_bytes(plan['sequences'][entry['index']]))
                    for entry in self.entries if entry['status'] == 'pending']
        self._check_sequence_budget([entry['file'] for entry in self.entries],
                                    {entry['file']: raw for entry, raw in prepared})
        for entry, raw in prepared:
            self._replace_sequence(entry, raw, params=plan['params'],
                schedule=plan['scan_schedule'][entry['index']])
        self.params = deepcopy(plan['params'])
        self._checkpoint()
        self._update_contract(plan)

    @staticmethod
    def _samples(samples, entry):
        data = np.asarray(samples)
        echoes = 2 if entry['params']['acquisition_mode'] == 'dual_gre' else 1
        shape = (echoes, entry['params']['matrix_x'])
        if (data.shape not in (shape, shape[1:] if echoes == 1 else shape)
                or data.dtype.kind != 'c' or data.dtype.itemsize not in (8, 16)
                or not np.all(np.isfinite(data))):
            raise ValueError('Samples must be finite complex64/128 data matching this scan echo/readout shape.')
        return np.atleast_2d(data)

    def record(self, index, samples, data_source, params, sequence_hash, *, acquisition_state=None):
        self.refresh()
        entry = self._entry(index)
        if entry['status'] != 'pending':
            raise ValueError('Scan already completed; explicitly edit/invalidate it before recording again.')
        if data_source not in ('simulation', 'measured'):
            raise ValueError('data_source must be simulation or measured.')
        acquisition_state = _acquisition_state(acquisition_state, required=data_source == 'measured')
        params = engine.validate_params(params)
        if params != entry['params'] or sequence_hash != entry['hash']:
            raise ValueError('Acquisition parameters or sequence hash changed; refusing stale samples.')
        samples = self._samples(samples, entry)
        sequence = self.read_sequence(index)
        metadata = dict(format_version=1, index=index, sequence=sequence, params=params,
            schedule=entry['schedule'], sequence_hash=sequence_hash, data_source=data_source,
            acquisition_state=acquisition_state)
        payload = io.BytesIO()
        np.savez_compressed(payload, samples=samples, metadata_json=_json_bytes(metadata).decode('utf-8'))
        raw = payload.getvalue()
        if len(raw) > MAX_RECORD_BYTES:
            raise ValueError('Record exceeds size limit.')
        filename = f'records/{entry["id"]}_{uuid.uuid4().hex}.npz'
        self._write(filename, raw)
        entry.update(record_file=filename, record_hash=_hash(raw), status='completed')
        self._checkpoint()

    def read_record(self, index):
        entry = self._entry(index)
        if entry['status'] != 'completed':
            raise ValueError('Scan has no current completed record.')
        result = self._decode_record(index, self._record_bytes(entry), self.read_sequence(index))
        self._verified_records[index] = self._record_binding(entry)
        return result

    @staticmethod
    def _record_binding(entry):
        return (entry['record_hash'], entry['hash'], _json_bytes(entry['params']),
                _json_bytes(entry['schedule']))

    def _record_bytes(self, entry):
        raw = self._read(entry['record_file'], MAX_RECORD_BYTES)
        if _hash(raw) != entry['record_hash']:
            raise ValueError('Record checksum mismatch.')
        return raw

    def _decode_record(self, index, raw, sequence):
        entry = self._entry(index)
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            items = archive.infolist()
            if len(items) != 2 or {item.filename for item in items} != {'samples.npy', 'metadata_json.npy'}:
                raise ValueError('Invalid record members.')
            if sum(item.file_size for item in items) > MAX_RECORD_BYTES:
                raise ValueError('Record exceeds uncompressed size limit.')
            for item in items:
                if item.flag_bits & 1 or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise ValueError('Unsupported record compression.')
                with archive.open(item) as stream:
                    version = np.lib.format.read_magic(stream)
                    reader = {(1, 0): np.lib.format.read_array_header_1_0,
                              (2, 0): np.lib.format.read_array_header_2_0}.get(version)
                    if reader is None:
                        raise ValueError('Unsupported NPY header.')
                    shape, _, dtype = reader(stream, max_header_size=4096)
                    offset = stream.tell()
                if dtype.hasobject or dtype.fields is not None or math.prod(shape) * dtype.itemsize + offset != item.file_size:
                    raise ValueError('Invalid record array header.')
                if item.filename == 'metadata_json.npy':
                    if shape != () or dtype.kind not in 'US' or dtype.itemsize > MAX_RECORD_BYTES - 8192:
                        raise ValueError('Invalid record metadata.')
                elif (len(shape) not in (1, 2) or any(n < 1 or n > 64 for n in shape)
                      or len(shape) == 2 and shape[0] > 2 or dtype.kind != 'c' or dtype.itemsize not in (8, 16)):
                    raise ValueError('Invalid record samples shape/type.')
        with np.load(io.BytesIO(raw), allow_pickle=False, max_header_size=4096) as data:
            metadata = _decode(str(data['metadata_json'].item()))
            samples = self._samples(data['samples'], entry)
        if (metadata.get('format_version') != 1 or metadata.get('index') != index
                or metadata.get('params') != entry['params'] or metadata.get('schedule') != entry['schedule']
                or metadata.get('sequence_hash') != entry['hash']
                or metadata.get('sequence') != sequence
                or metadata.get('data_source') not in ('simulation', 'measured')):
            raise ValueError('Record no longer matches this scan configuration.')
        # Older measured records remain completed and readable; the assembler
        # must reject their unknown shim context instead of silently mixing it.
        metadata['acquisition_state'] = _acquisition_state(metadata.get('acquisition_state'))
        return dict(metadata, samples=samples)

    def export_copy(self, directory):
        """Copy actual scan files and current records; exclude unrelated/history files."""
        self.refresh()
        target = type(self)(directory)
        if target.directory == self.directory or target.directory.is_relative_to(self.directory):
            raise ValueError('Export into a new folder outside the source workspace.')
        plan = engine.build_mapping_plan(self.params)
        target.directory.mkdir(parents=True, exist_ok=False)
        target.params = deepcopy(self.params)
        target.entries = deepcopy(self.entries)
        for entry in target.entries:
            raw = self._read(entry['file'], MAX_SEQUENCE_BYTES)
            if _hash(raw) != entry['hash']:
                raise ValueError('Sequence changed during export; refresh and retry.')
            target._write(entry['file'], raw)
            if entry['status'] == 'completed':
                raw = self._read(entry['record_file'], MAX_RECORD_BYTES)
                if _hash(raw) != entry['record_hash']:
                    raise ValueError('Record changed during export; refresh and retry.')
                target._write(entry['record_file'], raw)
            else:
                entry.pop('record_file', None)
                entry.pop('record_hash', None)
        target._update_contract(plan)
        target._checkpoint()
        return target
