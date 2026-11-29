"""Independent, host-only B0 mapping workflow for the explicit-gradient sequence.

The panel deliberately has no overlay, DMA or shim-writing dependency. Exported
plans describe requested settings; physical use additionally needs calibrated
gradients and a validated complex receive-data path.
"""
from __future__ import annotations

import ast
from copy import deepcopy
from datetime import datetime
from functools import partial
from html import escape
import json
import io
import logging
import math
from pathlib import Path
import threading
import time
import zipfile

import ipywidgets as widgets
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from .gui_sequence_panel import build_timeline_figure
from .runtime_resources import reserve_task, exclusive_task


LOG = logging.getLogger('b0mapping.panel')
PHASE_CONVENTION = 'positive_offresonance_positive_phase'
DATA_FORMAT_VERSION = 1
MAX_UPLOAD_BYTES = 32 * 1024 * 1024
MAX_NPZ_UNCOMPRESSED_BYTES = 8 * 1024 * 1024
MAX_MATRIX_SIDE = 64
_CONTRACT_KEYS = {'format_version', 'data_source', 'phase_convention', 'params_json',
                  'metadata_json', 'kspace', 'kx_per_mm', 'ky_per_mm', 'sample_times_s'}
_OPTIONAL_ARRAY_KEYS = {'images', 'field_hz', 'magnitude', 'mask', 'x_mm', 'y_mm',
                        'truth_hz', 'truth_mask', 'object_mask'}


def inspect_mapping_archive(stream):
    """Read only bounded ZIP/NPY headers before NumPy may allocate any array."""
    headers = {}
    with zipfile.ZipFile(stream) as archive:
        members = archive.infolist()
        names = [item.filename for item in members]
        allowed = {key + '.npy' for key in _CONTRACT_KEYS | _OPTIONAL_ARRAY_KEYS}
        if len(names) != len(set(names)) or not set(names) <= allowed:
            raise ValueError('Mapping archive contains duplicate or unsupported members.')
        missing = {key + '.npy' for key in _CONTRACT_KEYS} - set(names)
        if missing:
            raise ValueError('Missing mapping contract fields: ' + ', '.join(sorted(missing)))
        if sum(item.file_size for item in members) > MAX_NPZ_UNCOMPRESSED_BYTES:
            raise ValueError('Mapping archive exceeds the 8 MiB uncompressed-data limit.')
        for item in members:
            if item.flag_bits & 1 or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise ValueError('Encrypted or unsupported ZIP compression is not accepted.')
            key = item.filename[:-4]
            with archive.open(item) as member:
                version = np.lib.format.read_magic(member)
                reader = {(1, 0): np.lib.format.read_array_header_1_0,
                          (2, 0): np.lib.format.read_array_header_2_0}.get(version)
                if reader is None:
                    raise ValueError('Unsupported NPY header version.')
                shape, _, dtype = reader(member, max_header_size=4096)
                offset = member.tell()
            if dtype.hasobject or dtype.fields is not None:
                raise ValueError('Object and structured arrays are not accepted.')
            if not all(isinstance(n, int) and n >= 0 for n in shape):
                raise ValueError('Invalid array dimensions.')
            size = math.prod(shape) * dtype.itemsize
            if size + offset != item.file_size:
                raise ValueError('NPY payload length does not match its declared shape.')
            if key in {'data_source', 'phase_convention', 'params_json', 'metadata_json'}:
                limit = 262144 if key.endswith('_json') else 512
                if shape != () or dtype.kind not in 'US' or not 0 < dtype.itemsize <= limit:
                    raise ValueError(f'{key} must be a bounded scalar string.')
            elif key == 'format_version':
                if shape != () or dtype.kind not in 'iu' or dtype.itemsize > 8:
                    raise ValueError('format_version must be an integer scalar.')
            else:
                expected_ndim = (3 if key in {'kspace', 'images'} else
                                 1 if key in {'kx_per_mm', 'ky_per_mm', 'x_mm', 'y_mm'} else 2)
                if (len(shape) != expected_ndim or any(n < 1 or n > MAX_MATRIX_SIDE for n in shape)
                        or expected_ndim == 3 and shape[0] != 2
                        or key == 'sample_times_s' and shape[0] != 2):
                    raise ValueError(f'{key} has an unsupported or oversized array shape.')
                if key in {'kspace', 'images'}:
                    if dtype.kind != 'c' or dtype.itemsize not in (8, 16):
                        raise ValueError(f'{key} must be complex data (complex64 or complex128).')
                elif dtype.kind not in 'fiub' or dtype.itemsize > 8:
                    raise ValueError(f'{key} must use a numeric/bool dtype of at most eight bytes.')
            headers[key] = (shape, dtype)
    stream.seek(0)
    return headers


def _close_owned_widget(widget, seen=None):
    """Close only this panel's tree, including its owned Layout/Style comms."""
    seen = set() if seen is None else seen
    if not isinstance(widget, widgets.Widget) or id(widget) in seen:
        return
    seen.add(id(widget))
    for child in getattr(widget, 'children', ()):
        _close_owned_widget(child, seen)
    for name in ('layout', 'style'):
        _close_owned_widget(getattr(widget, name, None), seen)
    widget.close()


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'Duplicate parameter: {key}')
        result[key] = value
    return result


def parse_parameter_prompt(text: str) -> dict:
    """Parse only JSON or literal ``name = value`` assignments, never execute code."""
    text = text.strip()
    if not text:
        return {}
    if text.startswith('{'):
        def invalid_constant(value):
            raise ValueError(f'Non-finite value is not allowed: {value}')
        result = json.loads(text, object_pairs_hook=_unique_object,
                            parse_constant=invalid_constant)
        if not isinstance(result, dict):
            raise ValueError('Parameter JSON must be an object.')
        return result
    result = {}
    try:
        tree = ast.parse(text, mode='exec')
        for node in tree.body:
            if (not isinstance(node, ast.Assign) or len(node.targets) != 1
                    or not isinstance(node.targets[0], ast.Name)):
                raise ValueError('Use one name = literal value per line, or a JSON object.')
            key = node.targets[0].id
            if key in result:
                raise ValueError(f'Duplicate parameter: {key}')
            result[key] = ast.literal_eval(node.value)
    except (SyntaxError, TypeError) as exc:
        raise ValueError('Use one name = literal value per line, or a JSON object.') from exc
    return result


def format_parameter_prompt(params: dict) -> str:
    return '\n'.join(f'{key} = {value!r}' for key, value in params.items())


def _json_value(value):
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f'Cannot serialize {type(value).__name__}')


class B0MappingPanel:
    """B0 mapping has its own parameters, sequence preview, worker and results."""

    def __init__(self, *, engine=None):
        if engine is None:
            from . import b0_mapping as engine
        self.engine = engine
        self.result = None
        self.plan = None
        self.last_error = None
        self._thread = None
        self._stop_event = threading.Event()
        self._lock = threading.RLock()
        self._run_id = 0
        self._closed = False
        self._active_worker_id = None
        self._pending_progress = None
        self._progress_scheduled = False
        self._pending_terminal = None
        self._terminal_scheduled = False
        self._progress_ticket = 0
        self._terminal_ticket = 0
        self._selecting = False
        self._io_loop = None
        try:
            from IPython import get_ipython
            kernel = getattr(get_ipython(), 'kernel', None)
            self._io_loop = getattr(kernel, 'io_loop', None)
        except Exception:
            pass
        self._build()

    @property
    def widget(self):
        return self._root

    def _build(self):
        self.mode = widgets.HTML(self._mode_html(self.engine.DEFAULT_PARAMS))
        self.parameter_prompt = widgets.Textarea(
            value=format_parameter_prompt(deepcopy(self.engine.DEFAULT_PARAMS)),
            layout=widgets.Layout(width='100%', height='200px'))
        self.parameter_help = widgets.HTML(self._parameter_help_html())
        self.parameter_state = widgets.HTML('Defaults are ready; build or run to apply them.')
        self.parameter_prompt.observe(self._on_prompt_changed, names='value')
        self.help_box = widgets.Accordion(children=[self.parameter_help])
        self.help_box.set_title(0, 'All parameters — meaning, range and default')
        self.help_box.selected_index = None
        self.defaults_btn = widgets.Button(description='Load all defaults')
        self.preview_btn = widgets.Button(description='Build / preview sequence')
        self.run_btn = widgets.Button(description='Run local B0 demo', button_style='success')
        self.stop_btn = widgets.Button(description='Stop', button_style='danger', disabled=True)
        self.clear_btn = widgets.Button(description='Clear results')
        self.defaults_btn.on_click(self._on_defaults)
        self.preview_btn.on_click(self._on_preview)
        self.run_btn.on_click(self._on_run)
        self.stop_btn.on_click(self._on_stop)
        self.clear_btn.on_click(self._on_clear)
        self.status = widgets.HTML('Ready. All default parameters are loaded above.')
        self.progress = widgets.IntProgress(min=0, max=1, value=0, description='Mapping:')
        self.plan_summary = widgets.HTML()
        self.preview_selector = widgets.Dropdown(options=[], description='Scan:',
            layout=widgets.Layout(width='420px'), disabled=True)
        self.preview_selector.observe(self._on_preview_selection, names='value')
        self.show_full_tr = widgets.Checkbox(value=False, description='Show full TR', indent=False,
            layout=widgets.Layout(width='150px'))
        self.show_full_tr.observe(lambda _: self._update_preview_range(), names='value')
        self.preview_box = widgets.VBox([widgets.HTML('Build a sequence to inspect its gradient timing.')])
        self.annotation = widgets.HTML()
        fig = make_subplots(rows=1, cols=3, horizontal_spacing=.10,
                            subplot_titles=('Combined echo magnitude', 'B0 offset (Hz)', 'Demo field error (Hz)'))
        for col, scale in enumerate(('Viridis', 'RdBu_r', 'RdBu_r'), 1):
            fig.add_trace(go.Heatmap(z=[[None]], colorscale=scale,
                colorbar=dict(x=fig.layout['xaxis' if col == 1 else f'xaxis{col}'].domain[1] + .005,
                              xpad=0, len=.72, thickness=10),
                hovertemplate='x=%{x:.2f} mm<br>y=%{y:.2f} mm<br>value=%{z:.3g}<extra></extra>',
                hoverongaps=False,
                zmid=0 if col > 1 else None), row=1, col=col)
            fig.update_xaxes(title_text='x (mm)', row=1, col=col)
            fig.update_yaxes(title_text='y (mm)' if col == 1 else '', scaleanchor='x' if col == 1 else f'x{col}',
                             scaleratio=1, row=1, col=col)
        fig.update_layout(height=390, margin=dict(l=40, r=60, t=60, b=50),
                          paper_bgcolor='white', plot_bgcolor='white')
        self.map_figure = go.FigureWidget(fig)
        self.export_directory = widgets.Text(value='', description='Output folder:',
            placeholder='Choose a new local folder for export',
            layout=widgets.Layout(width='75%'), style={'description_width': '100px'})
        self.export_btn = widgets.Button(description='Export plan / results')
        self.export_btn.on_click(self._on_export)
        self.export_status = widgets.HTML()
        self.data_upload = widgets.FileUpload(accept='.npz', multiple=False,
            description='Load complex map data', layout=widgets.Layout(width='240px'))
        self.data_upload.observe(self._on_data_upload, names='value')
        self.import_status = widgets.HTML(
            'Import NPZ: complex kspace + complete parameters, timing/encoding metadata and '
            'declared phase convention. Magnitude-only data and uncalibrated ADC pairs are not accepted.')
        self._root = widgets.VBox([
            self.mode, widgets.HTML('<b>Parameter prompt</b>'), self.parameter_prompt, self.parameter_state,
            widgets.HTML('Use one name = value per line or a JSON object. Missing fields use defaults.'),
            self.help_box,
            widgets.HBox([self.defaults_btn, self.preview_btn, self.run_btn, self.stop_btn, self.clear_btn]),
            self.data_upload, self.import_status,
            self.status, self.progress, self.plan_summary,
            widgets.HBox([self.preview_selector, self.show_full_tr]),
            self.preview_box, self.map_figure, self.annotation,
            widgets.HBox([self.export_directory, self.export_btn]), self.export_status,
        ], layout=widgets.Layout(width='100%', padding='8px'))

    @staticmethod
    def _mode_html(params):
        paired = params.get('acquisition_mode') == 'paired_gre'
        title = 'paired-TE GRE (XY projection)' if paired else 'dual-echo GRE (XY projection)'
        acquisition = ('Two separate nonselective excitations per PE line, each with one '
                       'same-polarity readout, at different TE.' if paired else
                       'Two same-polarity gradient echoes after one nonselective excitation.')
        return (f'<b>B0 Mapping — {title}</b><br>'
            '<span style="color:#b45309">Local physics demo / complex-data import / sequence export · '
            'no FPGA acquisition or shim writes</span><br>'
            f'{acquisition} Explicit Cartesian encoding. '
            'Non-slice-selective excitation gives a 2D projection; this is not a '
            '3D field map or a localized FASTMAP measurement. Gradient calibration '
            'defaults use the user-specified nominal hardware values; measured calibration is still required.')

    def _parameter_help_html(self):
        rows = []
        for name, default in self.engine.DEFAULT_PARAMS.items():
            spec = self.engine.PARAMETER_SCHEMA[name]
            bounds = (', '.join(map(str, spec['choices'])) if 'choices' in spec else
                      f'{spec.get("min", "−∞")} … {spec.get("max", "∞")}')
            rows.append('<tr>' + ''.join(f'<td style="padding:4px 10px">{escape(str(v))}</td>'
                for v in (name, spec.get('type', type(default).__name__),
                          spec.get('unit', ''), bounds, repr(default), spec.get('help', ''))) + '</tr>')
        return ('<table style="border-collapse:collapse"><thead><tr>'
                '<th>Parameter</th><th>Type</th><th>Unit</th><th>Range</th>'
                '<th>Default</th><th>Meaning</th></tr></thead><tbody>' + ''.join(rows) + '</tbody></table>')

    def get_parameters(self):
        return self.engine.validate_params(parse_parameter_prompt(self.parameter_prompt.value))

    def _on_defaults(self, _):
        if self._closed or self._busy():
            return
        self.parameter_prompt.value = format_parameter_prompt(deepcopy(self.engine.DEFAULT_PARAMS))
        self.status.value = 'All default parameters restored. Rebuild preview to apply them.'

    def _on_prompt_changed(self, _):
        if self._closed:
            return
        if self.plan is None:
            self.parameter_state.value = 'Parameter edits are pending; build or run to apply them.'
            return
        try:
            same = self.get_parameters() == self.plan['params']
        except (ValueError, TypeError, SyntaxError):
            same = False
        self.parameter_state.value = (
            'Preview/results use the currently applied parameter snapshot.' if same else
            '<span style="color:#b45309">Prompt changes are not applied. Preview/results and exports '
            'still use the last successfully built/run/imported parameter snapshot.</span>')

    def _busy(self):
        return self._thread is not None and self._thread.is_alive()

    def _error(self, exc):
        self.last_error = str(exc)
        self.status.value = f'<span style="color:#b91c1c">{escape(str(exc))}</span>'
        LOG.error('%s', exc)

    def _on_preview(self, _):
        if self._closed or self._busy():
            return
        try:
            with exclusive_task('B0 sequence preview', estimated_bytes=4 * 1024 * 1024):
                params = self.get_parameters()
                plan = self.engine.build_mapping_plan(params)
                self._run_id += 1
                self._stop_event.set()
                self._discard_pending()
                self._install_plan(plan)
                self.result = None
                self.annotation.value = ''
                self._clear_map()
                self._set_running(False)
                self.status.value = 'Sequence plan built. Preview shows the selected PE / echo scan.'
                self.last_error = None
        except Exception as exc:
            self._error(exc)

    def _install_plan(self, plan):
        self.plan = plan
        metadata = plan['metadata']
        self.mode.value = self._mode_html(plan['params'])
        self._selecting = True
        try:
            count = len(plan['sequences'])
            schedule = plan.get('scan_schedule', [])
            if len(schedule) == count:
                line_count = max(int(item['pe_index']) for item in schedule) + 1
                def scan_label(item):
                    echo = item.get('echo_index')
                    echo_label = f'Echo {int(echo)+1}' if echo is not None else 'Echoes 1 + 2'
                    return (f'PE {int(item["pe_index"])+1}/{line_count} · {echo_label}'
                            f' · TE {float(item["te_ms"]):.5g} ms')
                self.preview_selector.options = [
                    (scan_label(item), i) for i, item in enumerate(schedule)]
            else:
                self.preview_selector.options = [(f'PE line {i+1} / {count}', i) for i in range(count)]
            self.preview_selector.value = count // 2
            self.preview_selector.disabled = False
        finally:
            self._selecting = False
        self._refresh_preview()
        self.plan_summary.value = (
            f'<b>{escape(str(metadata.get("scope", "2D projection")))}</b> · '
            f'{len(plan["sequences"])} programmed scans · '
            f'TE1 {metadata["te1_ms"]:.4g} ms · TE2 {metadata["te2_ms"]:.4g} ms · '
            f'ΔTE {metadata["delta_te_ms"]:.4g} ms · '
            f'principal phase range ±{metadata["unambiguous_hz"]:.4g} Hz.<br>'
            'The preview represents requested section settings, not measured gradient current.')
        self._on_prompt_changed(None)

    def _on_preview_selection(self, change):
        if not self._closed and not self._selecting and change.get('new') is not None:
            try:
                with exclusive_task('B0 scan preview', estimated_bytes=4 * 1024 * 1024):
                    self._refresh_preview()
            except Exception as exc:
                self._error(exc)

    def _refresh_preview(self):
        if self.plan is None or self.preview_selector.value is None:
            return
        figure = build_timeline_figure(self.plan['sequences'][self.preview_selector.value])
        old = list(self.preview_box.children)
        self.preview_box.children = [figure]
        self._update_preview_range()
        for widget in old:
            _close_owned_widget(widget)

    def _update_preview_range(self):
        if self._closed or self.plan is None or self.preview_selector.value is None or not self.preview_box.children:
            return
        figure = self.preview_box.children[0]
        if not hasattr(figure, 'update_xaxes'):
            return
        sequence = self.plan['sequences'][self.preview_selector.value]
        items = sorted(sequence['SectionConfig'].items(), key=lambda item: item[1]['section_id'])
        total = sum(float(section['delay']) for _, section in items)
        end = total
        if not self.show_full_tr.value and items[-1][0] == 'TRRecovery':
            active = total - float(items[-1][1]['delay'])
            end = min(total, active + max(5.0, active * .03))
        figure.update_xaxes(range=[0, end], autorange=False)

    def _dispatch(self, fn):
        if self._io_loop is not None and threading.current_thread() is not threading.main_thread():
            self._io_loop.add_callback(fn)
        else:
            fn()

    def _set_running(self, running):
        if self._closed:
            return
        for widget in (self.run_btn, self.preview_btn, self.defaults_btn,
                       self.parameter_prompt, self.export_btn, self.data_upload,
                       self.preview_selector, self.show_full_tr, self.clear_btn):
            widget.disabled = running
        self.preview_selector.disabled = running or self.plan is None
        self.stop_btn.disabled = not running

    def _on_run(self, _):
        with self._lock:
            if self._closed or self._busy():
                return
            lease = None
            try:
                params = self.get_parameters()
                estimate = (self.engine.estimate_peak_bytes(params) if hasattr(self.engine, 'estimate_peak_bytes')
                            else 16 * 1024 * 1024)
                lease = reserve_task('B0 physics simulation', estimated_bytes=estimate)
                plan = self.engine.build_mapping_plan(params)
                self._install_plan(plan)
            except Exception as exc:
                if lease is not None:
                    lease.release()
                self._error(exc)
                return
            self._run_id += 1
            run_id = self._run_id
            self._discard_pending()
            self._active_worker_id = run_id
            self._stop_event = threading.Event()
            self.result = None
            self.last_error = None
            self.annotation.value = ''
            self.progress.value = 0
            self.progress.max = max(1, len(plan['sequences']))
            self.progress.bar_style = 'info'
            self._clear_map()
            self._set_running(True)
            self.status.value = 'Running local physics demo…'
            self._thread = threading.Thread(target=self._worker,
                args=(run_id, params, self._stop_event, lease), daemon=True,
                name=f'B0Mapping-{run_id}')
            try:
                self._thread.start()
            except Exception as exc:
                lease.release()
                self._active_worker_id = None
                self._thread = None
                self._set_running(False)
                self._error(exc)

    def _worker(self, run_id, params, stop_event, lease):
        started = time.monotonic()
        LOG.info('run=%s started params=%s', run_id, params)
        terminal = None
        last_log = 0.0
        try:
            def progress(event):
                nonlocal last_log
                now = time.monotonic()
                if now - last_log >= .25 or event.get('step') == event.get('total'):
                    LOG.info('run=%s progress=%s', run_id, event)
                    last_log = now
                self._queue_progress(run_id, event, now - started)
            with lease:
                result = self.engine.simulate_mapping(params, progress=progress, cancel=stop_event)
                result['data_source'] = 'simulation'
                if stop_event.is_set():
                    raise self.engine.MappingCancelled('Mapping stopped.')
                terminal = ('complete', result, time.monotonic() - started)
            LOG.info('run=%s complete elapsed_s=%.3f', run_id, time.monotonic()-started)
        except self.engine.MappingCancelled:
            LOG.info('run=%s stopped', run_id)
            terminal = ('stopped', None, 0)
        except Exception as exc:
            LOG.exception('run=%s failed', run_id)
            # Only retain the message, never a traceback retaining engine arrays.
            terminal = ('failed', str(exc), 0)
        finally:
            with self._lock:
                if self._active_worker_id == run_id:
                    self._active_worker_id = None
            self._queue_terminal(run_id, terminal)

    def _discard_pending(self):
        with self._lock:
            self._pending_progress = self._pending_terminal = None
            self._progress_scheduled = self._terminal_scheduled = False
            self._progress_ticket += 1
            self._terminal_ticket += 1

    def _queue_progress(self, run_id, event, elapsed):
        with self._lock:
            if self._closed or run_id != self._run_id or self._stop_event.is_set():
                return
            # Keep only small scalar data and at most one IOLoop callback.
            self._pending_progress = (run_id, str(event.get('stage', 'Mapping'))[:256],
                int(event.get('step', 0)), max(1, int(event.get('total', 1))), elapsed)
            if self._progress_scheduled:
                return
            self._progress_scheduled = True
            self._progress_ticket += 1
            ticket = self._progress_ticket
        self._dispatch(partial(self._flush_progress, ticket))

    def _flush_progress(self, ticket):
        with self._lock:
            if self._closed or ticket != self._progress_ticket:
                return
            item, self._pending_progress = self._pending_progress, None
            self._progress_scheduled = False
        if item is None or item[0] != self._run_id or self._stop_event.is_set():
            return
        _, stage, step, total, elapsed = item
        self.progress.max = total
        self.progress.value = min(total, max(0, step))
        self.status.value = f'{escape(stage)} · {step}/{total} · {elapsed:.1f} s'

    def _queue_terminal(self, run_id, terminal):
        with self._lock:
            if self._closed:
                return
            if run_id != self._run_id:
                self._dispatch(self._refresh_idle_controls)
                return
            self._pending_terminal = (run_id, terminal)
            self._terminal_scheduled = True
            self._terminal_ticket += 1
            ticket = self._terminal_ticket
        self._dispatch(partial(self._flush_terminal, ticket))

    def _flush_terminal(self, ticket):
        with self._lock:
            if self._closed or ticket != self._terminal_ticket:
                return
            item, self._pending_terminal = self._pending_terminal, None
            self._terminal_scheduled = False
        if item is None or item[0] != self._run_id:
            return
        kind, payload, elapsed = item[1]
        if self._stop_event.is_set() or kind == 'stopped':
            self._finish_stopped(item[0])
            return
        try:
            if kind == 'failed':
                self._error(payload)
                self.progress.bar_style = 'danger'
            else:
                self._render_result(payload)
                self.result = payload
                # Keep one plan, rather than both preflight and engine copies.
                self.plan = payload['plan']
                self.progress.value = self.progress.max
                valid = self._quantitative_valid(payload)
                self.progress.bar_style = 'success' if valid else 'warning'
                self.status.value = (f'Local demo complete in {elapsed:.1f} s.' if valid else
                    f'Local simulation finished in {elapsed:.1f} s: '
                    'diagnostic only — this map is not valid for quantitative shimming.')
        except Exception as exc:
            self._error(exc)
            self.progress.bar_style = 'danger'
        finally:
            self._set_running(False)

    def _refresh_idle_controls(self):
        if not self._closed and self._active_worker_id is None:
            self._set_running(False)

    def _finish_stopped(self, run_id):
        if self._closed or run_id != self._run_id:
            return
        self.status.value = 'Stopped. No partial map is presented as a completed measurement.'
        self.progress.bar_style = 'warning'
        self._set_running(False)

    def _on_stop(self, _):
        self._stop_event.set()
        with self._lock:
            self._pending_progress = None
            if self._pending_terminal is not None:
                self._pending_terminal = (self._pending_terminal[0], ('stopped', None, 0))
        if self._closed:
            return
        if self._busy():
            self.status.value = 'Stopping local simulation…'
            self.stop_btn.disabled = True

    def _release_upload(self):
        self.data_upload.value = () if isinstance(self.data_upload.value, tuple) else {}
        if hasattr(self.data_upload, '_counter'):
            self.data_upload._counter = 0

    def clear_results(self):
        """Release this idle panel's arrays, preview comms and uploaded bytes."""
        if self._closed:
            return
        if self._busy():
            raise RuntimeError('Stop and wait for the B0 worker before clearing its results.')
        self._run_id += 1
        self._stop_event.set()
        self._discard_pending()
        self.result = self.plan = None
        self.last_error = None
        self._clear_map()
        old = tuple(self.preview_box.children)
        self.preview_box.children = ()
        for widget in old:
            _close_owned_widget(widget)
        self._selecting = True
        try:
            self.preview_selector.options = ()
        finally:
            self._selecting = False
        self.annotation.value = self.plan_summary.value = self.export_status.value = ''
        self._release_upload()
        self.progress.value = 0
        self.progress.max = 1
        self.progress.bar_style = ''
        self.parameter_state.value = 'Results released. Parameter prompt is retained.'
        self.status.value = 'Idle memory released. Build or run to apply the retained parameters.'
        self._set_running(False)

    def _on_clear(self, _):
        try:
            self.clear_results()
        except Exception as exc:
            self._error(exc)

    def close(self, timeout=.5):
        """Cancel and briefly join a worker before closing only owned widgets.

        A non-cooperative worker causes an explicit refusal; its live widgets
        are never closed from another thread while it may still use them.
        """
        if self._closed:
            return
        self._on_stop(None)
        thread = self._thread
        if thread is not None and thread.is_alive():
            if thread is threading.current_thread():
                raise RuntimeError('Close the B0 panel from the UI thread after its worker finishes.')
            thread.join(timeout=max(0., float(timeout)))
            if thread.is_alive():
                raise RuntimeError('B0 worker is still stopping; close again after it finishes.')
        self.clear_results()
        self._closed = True
        self._discard_pending()
        _close_owned_widget(self._root)

    dispose = close

    @staticmethod
    def _quantitative_valid(result):
        metrics = result.get('metrics', {})
        return bool(metrics.get('quantitative_valid', metrics.get('valid_map', True)))

    def _render_result(self, result):
        field = np.asarray(result['field_hz'], dtype=float)
        magnitude = np.asarray(result['magnitude'], dtype=float)
        if magnitude.ndim == 3:
            magnitude = magnitude[0]
        simulation = result.get('data_source', 'simulation') == 'simulation'
        valid = self._quantitative_valid(result)
        second = field
        second_title = 'B0 offset (Hz)' if valid else 'Apparent field (Hz) — nonquantitative'
        if not valid and simulation and 'truth_hz' in result:
            second = np.asarray(result['truth_hz'], dtype=float)
            # The truth's support must not be hidden by a failed reconstructed
            # signal mask. Engine supplies tube support independently.
            support = result.get('phantom_mask', result.get('object_mask'))
            if support is not None:
                second = np.where(np.asarray(support, dtype=bool), second, np.nan)
            second_title = 'Simulator field truth (Hz)'
            if np.any(np.isfinite(field)):
                third = field
                third_title = 'Apparent field (Hz) — nonquantitative'
            else:
                third = np.asarray(result['mask'], dtype=int)
                third_title = 'Valid signal mask — no B0 map'
        elif simulation and 'truth_hz' in result:
            third = field - np.asarray(result['truth_hz'], dtype=float)
            if 'truth_mask' in result:
                third = np.where(np.asarray(result['truth_mask'], dtype=bool), third, np.nan)
            third_title = 'Demo field error (Hz)'
        else:
            third = np.asarray(result['mask'], dtype=int)
            third_title = 'Valid signal mask'
        with self.map_figure.batch_update():
            self.map_figure.layout.annotations[1].text = second_title
            self.map_figure.layout.annotations[2].text = third_title
            self.map_figure.data[2].colorscale = 'Greys' if 'mask' in third_title.lower() else 'RdBu_r'
            for trace, values in zip(self.map_figure.data, (magnitude, second, third)):
                trace.x = result['x_mm']
                trace.y = result['y_mm']
                trace.z = values
        notes = ''.join(f'<li>{escape(str(note))}</li>' for note in result['annotations'])
        rows = []
        for key, value in result.get('metrics', {}).items():
            if not valid and key in {'mean_hz', 'std_hz', 'peak_to_peak_hz', 'plane_offset_hz',
                                     'slope_x_hz_per_mm', 'slope_y_hz_per_mm', 'residual_std_hz'}:
                continue
            if np.isscalar(value) and not isinstance(value, (bytes, complex)):
                shown = f'{value:.5g}' if isinstance(value, (float, np.floating)) else str(value)
                rows.append(f'<tr><td style="padding-right:18px">{escape(str(key))}</td>'
                            f'<td>{escape(shown)}</td></tr>')
        source_label = 'simulation' if simulation else 'imported measured complex data'
        quality_banner = '' if valid else (
            '<div style="padding:10px;border:2px solid #b45309;background:#fffbeb;color:#92400e">'
            '<b>Diagnostic only — not a quantitative B0 map.</b> '
            f'Quality status: {escape(str(result.get("metrics", {}).get("quality_status", "not valid")))}. '
            'Do not use apparent field values or plane slopes as shim-fit targets. '
            'See signal and encoding feasibility conclusions below.</div>')
        self.annotation.value = (quality_banner + f'<b>Mapping conclusions — {source_label}</b><ul>' + notes + '</ul>'
            '<table>' + ''.join(rows) + '</table>'
            '<p>No shim DAC changes have been applied. Phase aliasing and signal loss '
            'cannot be certified absent from a two-echo map alone.</p>')

    def _clear_map(self):
        with self.map_figure.batch_update():
            for trace in self.map_figure.data:
                trace.z = [[None]]
                trace.x = None
                trace.y = None

    def load_mapping_bytes(self, payload: bytes):
        """Reconstruct externally supplied complex data using a checked encoding contract.

        The archive declares its source and phase convention; this panel does not
        infer complex IQ from an arbitrary pair of ADC channels.
        """
        if self._closed:
            raise RuntimeError('B0 panel is closed.')
        if self._busy():
            raise RuntimeError('Stop or finish mapping before importing data.')
        # Includes one bounded upload buffer plus NPY arrays, reconstruction
        # scratch, and display copies. The estimate does not use ZIP claims.
        with exclusive_task('B0 complex data import', estimated_bytes=80 * 1024 * 1024):
            return self._load_mapping_bytes(payload)

    def _load_mapping_bytes(self, payload):
        if len(payload) > MAX_UPLOAD_BYTES:
            raise ValueError('Mapping archive is larger than the 32 MiB import limit.')
        stream = io.BytesIO(payload)
        headers = inspect_mapping_archive(stream)
        with np.load(stream, allow_pickle=False, max_header_size=4096) as data:
            def scalar(name):
                value = data[name]
                if value.shape != ():
                    raise ValueError(f'{name} must be a scalar.')
                return value.item()
            if scalar('format_version') != DATA_FORMAT_VERSION:
                raise ValueError('Unsupported mapping archive format version.')
            source = scalar('data_source')
            if source not in ('simulation', 'measured'):
                raise ValueError('data_source must declare simulation or measured.')
            if scalar('phase_convention') != PHASE_CONVENTION:
                raise ValueError('Complex receive phase convention is missing or unsupported.')
            params = json.loads(scalar('params_json'), object_pairs_hook=_unique_object)
            if not isinstance(params, dict) or set(params) != set(self.engine.DEFAULT_PARAMS):
                raise ValueError('Imported data must include every acquisition parameter explicitly.')
            params = self.engine.validate_params(params)
            plan = self.engine.build_mapping_plan(params)
            nx, ny = len(plan['kx_per_mm']), len(plan['ky_per_mm'])
            expected_shapes = dict(kspace=(2, ny, nx), images=(2, ny, nx),
                sample_times_s=(2, nx), kx_per_mm=(nx,), ky_per_mm=(ny,), x_mm=(nx,), y_mm=(ny,))
            expected_shapes.update({key: (ny, nx) for key in
                ('field_hz', 'magnitude', 'mask', 'truth_hz', 'truth_mask', 'object_mask')})
            for key, expected in expected_shapes.items():
                if key in headers and headers[key][0] != expected:
                    raise ValueError(f'Imported {key} shape differs from the acquisition plan.')
            metadata = json.loads(scalar('metadata_json'), object_pairs_hook=_unique_object)
            expected_metadata = json.loads(json.dumps(plan['metadata'], default=_json_value))
            if metadata != expected_metadata:
                raise ValueError('Imported timing/encoding metadata differs from the generated acquisition plan.')
            for key in ('kx_per_mm', 'ky_per_mm', 'sample_times_s'):
                actual = np.asarray(data[key])
                expected = np.asarray(plan[key])
                if (actual.shape != expected.shape or not np.issubdtype(actual.dtype, np.number)
                        or np.iscomplexobj(actual) or not np.all(np.isfinite(actual))
                        or not np.allclose(actual, expected, rtol=1e-9, atol=1e-12)):
                    raise ValueError(f'Imported {key} does not match the calibrated acquisition plan.')
            kspace = np.asarray(data['kspace'])
            if not np.iscomplexobj(kspace):
                raise ValueError('kspace must be complex data; real magnitude-only data cannot form a B0 map.')
            if not np.all(np.isfinite(kspace)):
                raise ValueError('Complex kspace contains non-finite values.')
            result = (self.engine.reconstruct_b0(kspace, plan, allow_diagnostics=True)
                      if source == 'simulation' else self.engine.reconstruct_b0(kspace, plan))
            result['data_source'] = source
            if source == 'simulation' and {'truth_hz', 'truth_mask'} <= set(data.files):
                truth = np.asarray(data['truth_hz'], dtype=float)
                mask = np.asarray(data['truth_mask'], dtype=bool)
                if truth.shape != result['field_hz'].shape or mask.shape != truth.shape:
                    raise ValueError('Simulation truth arrays must match the reconstructed map shape.')
                result.update(truth_hz=truth, truth_mask=mask)
                if 'object_mask' in data.files:
                    support = np.asarray(data['object_mask'], dtype=bool)
                    if support.shape != truth.shape:
                        raise ValueError('Simulation object mask must match the map shape.')
                    result['object_mask'] = support
        # Parsing/reconstruction must succeed before replacing the last coherent result.
        self._run_id += 1
        self._stop_event.set()
        self._discard_pending()
        self._install_plan(plan)
        self._render_result(result)
        self.result = result
        self.parameter_prompt.value = format_parameter_prompt(params)
        self.progress.max = self.progress.value = 1
        valid = self._quantitative_valid(result)
        self.progress.bar_style = 'success' if valid else 'warning'
        self.last_error = None
        self.status.value = (('Imported measured complex data reconstructed.' if source == 'measured'
                             else 'Imported simulation data reconstructed.') if valid else
                             'Imported data reconstructed for diagnostics only — not valid for quantitative shimming.')
        self._set_running(False)
        LOG.info('Imported %s complex kspace shape=%s', source, kspace.shape)
        return result

    def _on_data_upload(self, change):
        value = change.get('new')
        if not value:
            return
        item = next(iter(value.values())) if isinstance(value, dict) else value[0]
        try:
            self.load_mapping_bytes(item['content'])
            self.import_status.value = 'Loaded: ' + escape(str(item.get('name', 'complex mapping archive')))
        except Exception as exc:
            self.import_status.value = f'<span style="color:#b91c1c">{escape(str(exc))}</span>'
            LOG.error('Import failed: %s', exc)
        finally:
            # Uploaded content otherwise remains retained in FileUpload.value.
            self._release_upload()

    def save_outputs(self, directory):
        """Save a coherent generated plan/result into a new directory, never overwrite."""
        if self._closed:
            raise RuntimeError('B0 panel is closed.')
        if self._busy():
            raise RuntimeError('Stop or finish mapping before exporting.')
        with exclusive_task('B0 export', estimated_bytes=16 * 1024 * 1024):
            return self._save_outputs(directory)

    def _save_outputs(self, directory):
        plan = self.result['plan'] if self.result is not None else self.plan
        if plan is None:
            raise ValueError('Build a sequence or complete a demo before exporting.')
        target = Path(directory).expanduser()
        if not str(directory).strip():
            raise ValueError('Enter a new output folder.')
        target.mkdir(parents=True, exist_ok=False)
        sequences = target / 'sequences'
        sequences.mkdir()
        sequence_files = []
        scan_schedule = []
        planned_schedule = plan.get('scan_schedule', [])
        for i, sequence in enumerate(plan['sequences']):
            scheduled = dict(planned_schedule[i]) if len(planned_schedule) == len(plan['sequences']) else {}
            pe, echo = scheduled.get('pe_index'), scheduled.get('echo_index')
            suffix = f'_pe_{int(pe):03d}' if pe is not None else ''
            suffix += (f'_echo_{int(echo)+1}' if echo is not None else
                       '_dual_echo' if scheduled else '')
            name = f'scan_{i:04d}{suffix}.json'
            relative = f'sequences/{name}'
            sequence_files.append(relative)
            scan_schedule.append(dict(scheduled, scan_index=i, sequence_file=relative))
            (sequences / name).write_text(
                json.dumps(sequence, indent=2, default=_json_value) + '\n', encoding='utf-8')
        source = self.result.get('data_source', 'simulation') if self.result is not None else 'plan only'
        report = {'mode': source,
                  'created_local': datetime.now().isoformat(timespec='seconds'),
                  'params': plan['params'], 'metadata': plan['metadata'],
                  'fpga_acquired_by_panel': False, 'shim_dacs_changed': False}
        contract = dict(format_version=DATA_FORMAT_VERSION, phase_convention=PHASE_CONVENTION,
                        params=plan['params'], metadata=plan['metadata'],
                        scan_schedule=scan_schedule, sequence_files=sequence_files,
                        **{key: plan[key] for key in ('kx_per_mm', 'ky_per_mm', 'sample_times_s')})
        (target / 'mapping_contract.json').write_text(
            json.dumps(contract, indent=2, default=_json_value) + '\n', encoding='utf-8')
        if self.result is not None:
            report.update(metrics=self.result['metrics'], annotations=self.result['annotations'])
            keys = ('kspace', 'images', 'field_hz', 'magnitude', 'mask',
                    'x_mm', 'y_mm', 'truth_hz', 'truth_mask', 'object_mask')
            np.savez_compressed(target / 'mapping_data.npz',
                format_version=DATA_FORMAT_VERSION, data_source=source,
                phase_convention=PHASE_CONVENTION,
                params_json=json.dumps(plan['params'], default=_json_value),
                metadata_json=json.dumps(plan['metadata'], default=_json_value),
                **{key: plan[key] for key in ('kx_per_mm', 'ky_per_mm', 'sample_times_s')},
                **{key: self.result[key] for key in keys if key in self.result})
        (target / 'report.json').write_text(
            json.dumps(report, indent=2, default=_json_value) + '\n', encoding='utf-8')
        self.map_figure.write_html(str(target / 'mapping_view.html'), include_plotlyjs=True)
        LOG.info('Exported %s', target.resolve())
        return target.resolve()

    def _on_export(self, _):
        try:
            target = self.save_outputs(self.export_directory.value)
            self.export_status.value = f'Exported: {escape(str(target))}'
        except Exception as exc:
            self.export_status.value = f'<span style="color:#b91c1c">{escape(str(exc))}</span>'

