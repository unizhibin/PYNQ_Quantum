"""File-driven B0 mapping: acquire one entire sequence folder per run."""
from copy import deepcopy
from functools import partial
from html import escape
import json
import logging
from pathlib import Path
import threading

import ipywidgets as widgets
import numpy as np
import plotly.graph_objects as go

from .gui_b0_mapping_panel import B0MappingPanel as BasePanel, format_parameter_prompt
from .gui_b0_mapping_panel import _close_owned_widget, PHASE_CONVENTION, DATA_FORMAT_VERSION, _json_value
from .b0_workspace import MappingWorkspace, _json_bytes
from .b0_scan import simulate_scan, assemble_scan_map
from .runtime_resources import exclusive_task, reserve_task, MIB


LOG = logging.getLogger('b0mapping.workflow')


class B0MappingPanel(BasePanel):
    """Run one complete map folder, inspect, then explicitly load the next folder.

    A physical scan callback must explicitly supply calibrated complex samples.
    ADC channel pairs are never silently interpreted as complex I/Q.
    """
    def __init__(self, *, engine=None, scan_acquirer=None, stop_reset_callback=None,
                 dac_state_callback=None):
        self.workspace = None
        self._workflow_active = False
        self._scan_acquirer = scan_acquirer
        self._stop_reset_callback = stop_reset_callback
        self._dac_state_callback = dac_state_callback
        self._folder_terminal = None
        self._folder_progress = None
        self._folder_progress_queued = False
        self._folder_terminal_queued = False
        self._folder_epoch = 0
        self._folder_worker_released = True
        self._abort_result = None
        super().__init__(engine=engine)
        self._build_folder_controls()

    def _build_folder_controls(self):
        def tree(root, found=None):
            found = {} if found is None else found
            if isinstance(root, widgets.Widget) and id(root) not in found:
                found[id(root)] = root
                for child in getattr(root, 'children', ()):
                    tree(child, found)
                for name in ('layout', 'style'):
                    tree(getattr(root, name, None), found)
            return found
        previous_widgets = tree(self._root)
        self.folder_path = widgets.Text(description='Folder:', placeholder='Sequence folder on this notebook host',
            layout=widgets.Layout(width='100%'))
        self.create_folder_btn = widgets.Button(description='Create new folder')
        self.load_folder_btn = widgets.Button(description='Load folder')
        self.map_btn = widgets.Button(description='Run folder', button_style='success')
        self.abort_btn = widgets.Button(description='Interrupt + zero all coils', button_style='danger',
                                       layout=widgets.Layout(width='220px'))
        self.backend = widgets.Dropdown(description='Acquisition:', options=['Local simulation'] +
            (['Calibrated complex receiver'] if self._scan_acquirer is not None else []),
            layout=widgets.Layout(width='330px'))
        self.folder_status = widgets.HTML('Load a folder, or enter a new path and create one. Every run measures all files from the start.')
        self.step_status = widgets.HTML()
        self.sequence_editor = widgets.Textarea(layout=widgets.Layout(width='100%', height='230px'))
        self.sequence_upload = widgets.FileUpload(accept='.json,.txt', multiple=False,
                                                  description='Load edited sequence')
        self.save_sequence_btn = widgets.Button(description='Overwrite selected file')
        self.editor_box = widgets.Accordion(children=[widgets.VBox([
            widgets.HTML('Edit or replace this sequence file. A backup is saved; the next run measures the entire folder.'),
            self.sequence_editor, widgets.HBox([self.sequence_upload, self.save_sequence_btn])])],
            selected_index=None)
        self.editor_box.set_title(0, 'Selected sequence JSON / overwrite')
        self.acquired_figure = go.FigureWidget(data=[go.Heatmap(z=[[None]], colorscale='Viridis')])
        self.acquired_figure.update_layout(height=270, title='Acquired k-space |signal| (echoes stacked)',
            xaxis_title='Readout sample', yaxis_title='Echo / PE row', margin=dict(l=55,r=30,t=45,b=40))
        self.readout_figure = go.FigureWidget(data=[go.Scatter(y=[], name='Real'), go.Scatter(y=[], name='Imaginary')])
        self.readout_figure.update_layout(height=240, title='Selected completed scan — complex readout',
            xaxis_title='Sample', yaxis_title='Signal (a.u.)', margin=dict(l=55,r=30,t=45,b=40))
        self.dac_summary = widgets.HTML()
        def row(items):
            return widgets.HBox(items, layout=widgets.Layout(flex_flow='row wrap', width='100%', grid_gap='6px'))
        self.settings_box = widgets.Accordion(children=[widgets.VBox([
            widgets.HTML('These parameters create a new sequence folder. Loaded sequence files are the input to Run folder.'),
            self.parameter_prompt, self.parameter_state, self.help_box,
            self.defaults_btn])], selected_index=None)
        self.settings_box.set_title(0, 'Parameters for a new folder')
        self.scan_inspector = widgets.Accordion(children=[widgets.VBox([
            row([self.preview_selector, self.show_full_tr]), self.preview_box, self.editor_box,
            self.step_status, self.readout_figure, self.acquired_figure]),
            widgets.VBox([self.mode, self.map_figure, self.annotation, self.dac_summary]),
            widgets.VBox([self.data_upload, self.import_status,
                          row([self.export_directory, self.export_btn]), self.export_status, self.clear_btn])],
            selected_index=None)
        for index, title in enumerate(('Sequence preview / file editing', 'Detailed results / DAC values', 'Import / export / clear display')):
            self.scan_inspector.set_title(index, title)
        self.primary_map = go.FigureWidget(data=[go.Heatmap(z=[[None]], colorscale='RdBu_r', zmid=0,
            colorbar=dict(title='Hz'))])
        self.primary_map.update_layout(height=370, title='B0 offset (Hz)',
            xaxis_title='X (mm)', yaxis_title='Y (mm)', yaxis=dict(scaleanchor='x'),
            margin=dict(l=55, r=45, t=40, b=40))
        self.result_summary = widgets.HTML()
        self.result_box = widgets.VBox([self.result_summary, self.primary_map], layout=widgets.Layout(display='none'))
        self.context = widgets.HTML('<b>B0 Mapping</b> · XY projection · no slice selection')
        self.status.value = 'Ready to load or create a sequence folder.'
        self._root.children = (
            self.context, self.folder_path,
            row([self.load_folder_btn, self.create_folder_btn]), self.folder_status,
            self.settings_box, row([self.backend, self.map_btn, self.abort_btn]),
            self.status, self.progress, self.result_box, self.scan_inspector)
        # Retired controls are not retained as open comms outside the visible tree.
        visible_widgets = tree(self._root)
        for ident, widget in previous_widgets.items():
            if ident not in visible_widgets:
                widget.close()
        self.create_folder_btn.on_click(self._create_folder)
        self.load_folder_btn.on_click(self._load_folder)
        self.map_btn.on_click(lambda _: self._start_folder_run())
        self.abort_btn.on_click(self._on_stop)
        self.save_sequence_btn.on_click(self._save_selected)
        self.sequence_upload.observe(self._upload_selected, names='value')
        self._folder_controls(False)
        self._show_dacs()

    def _folder_controls(self, running):
        if not hasattr(self, 'map_btn'):
            return
        for widget in (self.folder_path, self.create_folder_btn, self.load_folder_btn,
                       self.map_btn, self.backend,
                       self.sequence_editor, self.sequence_upload, self.save_sequence_btn):
            widget.disabled = running
        for widget in (self.map_btn, self.save_sequence_btn):
            widget.disabled = running or self.workspace is None
        self.abort_btn.disabled = self.workspace is None and not running

    def _set_running(self, running):
        super()._set_running(running)
        self._folder_controls(running)

    def _guard_action(self, action):
        if self._closed or self._busy():
            return
        try:
            with exclusive_task('B0 folder editing', 128*MIB):
                action()
            self.last_error = None
        except Exception as exc:
            self._error(exc)

    def _path(self):
        text = self.folder_path.value.strip()
        if not text:
            raise ValueError('Enter the sequence folder path on the notebook host.')
        return Path(text).expanduser().resolve()

    def _create_folder(self, _):
        def create():
            path, params = self._path(), self.get_parameters()
            if path.exists():
                raise FileExistsError('Choose a new folder; use Load folder for an existing one.')
            MappingWorkspace.create(path, params)
            self._open_folder(path)
        self._guard_action(create)

    def _load_folder(self, _):
        self._guard_action(lambda: self._open_folder(self._path()))

    def _open_folder(self, path):
        if not path.is_dir():
            raise ValueError('Choose a sequence folder, not an individual sequence file.')
        if not any((path/name).is_file() for name in ('mapping_contract.json', 'mapping_manifest.json')):
            raise ValueError('Select one map folder containing its sequence files and mapping contract, not a parent of map folders.')
        self.workspace = MappingWorkspace.load(path)
        self.result = None
        self._clear_map()
        self.annotation.value = ''
        self._show_workspace()
        self.parameter_prompt.value = format_parameter_prompt(self.workspace.params)
        self.folder_status.value = f'<b>{escape(path.name)}</b> · {len(self.workspace.entries)} sequence files · each run starts from the first file.'
        self.status.value = 'Folder loaded. Run folder measures every sequence again.'

    def _show_workspace(self):
        ws = self.workspace
        ws.refresh()
        plan = self.engine.build_mapping_plan(ws.params)
        plan['sequences'] = [ws.read_sequence(i) for i in range(len(ws.entries))]
        selected = self.preview_selector.value
        self._install_plan(plan)
        self._selecting = True
        try:
            self.preview_selector.options = [
                (f'{e["index"]+1:03d} · {e["status"]} · {Path(e["file"]).name}', e['index']) for e in ws.entries]
            self.preview_selector.value = selected if selected in range(len(ws.entries)) else 0
        finally:
            self._selecting = False
        self._refresh_preview()
        self._show_completed_data()
        self._folder_controls(False)

    def _refresh_preview(self):
        super()._refresh_preview()
        if self.workspace is not None and hasattr(self, 'sequence_editor') and self.preview_selector.value is not None:
            sequence = self.workspace.read_sequence(self.preview_selector.value)
            self.sequence_editor.value = json.dumps(sequence, indent=2)
            self._show_selected_readout()

    def _save_selected(self, _):
        def save():
            if len(self.sequence_editor.value.encode('utf-8')) > MIB:
                raise ValueError('Sequence JSON exceeds 1 MiB.')
            self.workspace.save_sequence(self.preview_selector.value, json.loads(self.sequence_editor.value))
            self.result = None
            self._clear_map()
            self.annotation.value = 'Selected sequence saved. Any old measurement of that file is now pending.'
            self._show_workspace()
        self._guard_action(save)

    def _upload_selected(self, change):
        if self._busy() or not change.get('new'):
            return
        try:
            entries = change['new']
            item = next(iter(entries.values())) if isinstance(entries, dict) else entries[0]
            payload = item['content']
            if len(payload) > MIB:
                raise ValueError('Sequence file exceeds 1 MiB.')
            parsed = json.loads(bytes(payload).decode('utf-8-sig'))
            self.sequence_editor.value = json.dumps(parsed, indent=2)
            self.status.value = 'Replacement loaded into editor. Click Overwrite selected file to save.'
        except Exception as exc:
            self._error(exc)
        finally:
            self.sequence_upload.value = () if isinstance(self.sequence_upload.value, tuple) else {}

    def _save_outputs(self, directory):
        if self.workspace is None:
            return super()._save_outputs(directory)
        if not str(directory).strip():
            raise ValueError('Enter a new output folder.')
        # Export actual edited sequence files and their matching scan records,
        # never substitute the mathematically equivalent canonical decoder plan.
        snapshot = self.workspace.export_copy(directory)
        target = snapshot.directory
        if self.result is not None:
            result, plan = self.result, self.result['plan']
            np.savez_compressed(target/'mapping_data.npz',
                format_version=DATA_FORMAT_VERSION, data_source=result['data_source'],
                phase_convention=PHASE_CONVENTION,
                params_json=json.dumps(plan['params'], default=_json_value),
                metadata_json=json.dumps(plan['metadata'], default=_json_value),
                **{key:plan[key] for key in ('kx_per_mm','ky_per_mm','sample_times_s')},
                **{key:result[key] for key in ('kspace','images','field_hz','magnitude','mask','x_mm','y_mm')})
            (target/'report.json').write_text(json.dumps(dict(metrics=result['metrics'],
                annotations=result['annotations'], data_source=result['data_source'],
                acquisition_files='Actual files and per-scan parameters are in mapping_checkpoint.json',
                shim_dacs_changed=False), indent=2, default=_json_value), encoding='utf-8')
            self.map_figure.write_html(str(target/'mapping_view.html'), include_plotlyjs=True)
        return target

    def _start_folder_run(self):
        if self._closed or self._busy() or self.workspace is None:
            return
        lease = None
        try:
            if self.get_parameters() != self.workspace.params:
                raise ValueError('Edited parameters are for a new folder. Create it at a new path, or Load folder to restore the file parameters.')
            if self._path() != self.workspace.directory:
                raise ValueError('Folder path changed. Click Load folder or Create new folder before Run folder.')
            self.workspace.refresh()
            estimate = max(128*MIB, self.engine.estimate_peak_bytes(self.workspace.params))
            lease = reserve_task('B0 folder measurement', estimate)
            self._folder_epoch += 1
            epoch = self._folder_epoch
            self._folder_terminal = self._folder_progress = None
            self._folder_terminal_queued = self._folder_progress_queued = False
            self._stop_event = threading.Event()
            self._workflow_active = True
            self._folder_worker_released = False
            self._abort_result = None
            self.result = None
            self._clear_map()
            self.annotation.value = ''
            self.last_error = None
            self._set_running(True)
            paths = [self.workspace.directory]
            self.progress.value = 0
            self.progress.bar_style = ''
            self.status.value = 'Starting a fresh measurement of every sequence…'
            backend = self.backend.value
            self._thread = threading.Thread(target=self._folder_worker,
                args=(epoch, paths, backend, self._stop_event, lease), daemon=True)
            self._thread.start()
        except Exception as exc:
            if lease is not None:
                lease.release()
            self._workflow_active = False
            self._folder_worker_released = True
            self._set_running(False)
            self._error(exc)

    def _folder_worker(self, epoch, paths, backend, stop, lease):
        outcome, payload = 'failed', 'No map was processed.'
        last_path = None
        try:
            with lease:
                try:
                    for path in paths:
                        ws = MappingWorkspace.load(path)
                        last_path = str(ws.directory)
                        ws.begin_measurement()
                        LOG.info('Map group=%s backend=%s scans=%d', ws.directory, backend, len(ws.entries))
                        while True:
                            self.engine._check_cancel(stop)
                            ws.refresh()
                            index = next((e['index'] for e in ws.entries if e['status']=='pending'), None)
                            if index is None:
                                break
                            entry = deepcopy(ws.entries[index])
                            sequence = ws.read_sequence(index)
                            params = deepcopy(entry.get('params', ws.params))
                            LOG.info('Acquire scan=%d/%d file=%s hash=%s', index+1, len(ws.entries), entry['file'], entry['hash'])
                            if backend == 'Local simulation':
                                acquired = simulate_scan(sequence, params, cancel=stop)
                            else:
                                acquired = self._scan_acquirer(sequence, params, cancel=stop)
                            self.engine._check_cancel(stop)
                            ws.record(index, acquired['samples'], acquired['data_source'], params, entry['hash'],
                                      acquisition_state=acquired.get('acquisition_state'))
                            LOG.info('Checkpoint committed scan=%d/%d', index+1, len(ws.entries))
                            self._post_folder_progress(epoch, str(ws.directory), index+1, len(ws.entries))
                        self.engine._check_cancel(stop)
                        records = [ws.read_record(i) for i in range(len(ws.entries))]
                        payload = assemble_scan_map(records, ws.params)
                        payload['data_source'] = records[0]['data_source']
                        # Persist a group result separately from scan checkpoints.
                        summary = {'status': 'complete', 'complete': True,
                                   'metrics': payload['metrics'], 'annotations': payload['annotations'],
                                   'data_source': payload['data_source'], 'shim_correction_applied': False}
                        ws._write('map_summary.json', _json_bytes(summary))
                        outcome = 'complete'
                        LOG.info('Map complete group=%s quality=%s', ws.directory, payload['metrics'].get('quality_status'))
                    self.engine._check_cancel(stop)
                finally:
                    with self._lock:
                        try:
                            if stop.is_set():
                                # Zero while still owning the reservation; no later
                                # scan can write after this reset. The lock also
                                # covers lease release to close the late-Stop race.
                                reset = self._reset_outputs()
                                LOG.info('Interrupted; output reset=%s', reset)
                                self._abort_result = ('stopped', reset)
                                outcome, payload = 'stopped', reset
                        except Exception as exc:
                            self._abort_result = ('failed', f'Interrupt reset failed: {exc}')
                            raise
                        finally:
                            lease.release()
                            self._folder_worker_released = True
        except self.engine.MappingCancelled:
            if outcome != 'stopped':
                outcome, payload = 'stopped', 'Interrupted; no incomplete scan was checkpointed.'
        except Exception as exc:
            LOG.error('Folder workflow failed: %s', exc)
            outcome, payload = 'failed', str(exc)
        finally:
            if last_path is not None and outcome != 'complete':
                try:
                    ws._write('map_summary.json', _json_bytes(dict(status=outcome, complete=False, message=str(payload))))
                except Exception as exc:
                    outcome, payload = 'failed', f'{payload}; could not save incomplete-run status: {exc}'
            with self._lock:
                if not self._closed and epoch == self._folder_epoch:
                    self._folder_terminal = (outcome, payload, last_path)
                    self._folder_terminal_queued = True
            self._dispatch(partial(self._finish_folder, epoch))

    def _post_folder_progress(self, epoch, path, current, total):
        with self._lock:
            self._folder_progress = (path, current, total)
            if self._folder_progress_queued:
                return
            self._folder_progress_queued = True
        self._dispatch(partial(self._flush_folder_progress, epoch))

    def _flush_folder_progress(self, epoch):
        with self._lock:
            if self._closed or epoch != self._folder_epoch:
                return
            item, self._folder_progress = self._folder_progress, None
            self._folder_progress_queued = False
        if item is not None:
            path, current, total = item
            self.progress.max, self.progress.value = total, current
            self.status.value = f'{escape(Path(path).name)} · {current}/{total} scan files checkpointed. '
            self.status.value += 'Measuring the complete folder.'

    def _finish_folder(self, epoch):
        if self._closed or epoch != self._folder_epoch:
            return
        with self._lock:
            item, self._folder_terminal = self._folder_terminal, None
            self._folder_terminal_queued = False
        if item is None:
            return
        kind, payload, path = item
        if self._abort_result is not None:
            kind, payload = self._abort_result
        try:
            if path is not None:
                self.workspace = MappingWorkspace.load(path)
                self._show_workspace()
                self.parameter_prompt.value = format_parameter_prompt(self.workspace.params)
            if kind == 'complete':
                self.result = payload
                self._render_result(payload)
                self.status.value = 'Complete. Files saved in the sequence folder. Inspect the map, then edit/create and load the next folder.'
                self.progress.bar_style = 'success' if self._quantitative_valid(payload) else 'warning'
            elif kind == 'stopped':
                self.status.value = escape(str(payload)) + ' Partial data kept for inspection. The next run starts from the first file.'
                self.progress.bar_style = 'warning'
            else:
                self._error(payload)
                self.annotation.value = 'Map not reconstructed. Completed measurements remain on disk for inspection and correction.'
                self.progress.bar_style = 'danger'
            self._show_dacs()
        except Exception as exc:
            self._error(exc)
        finally:
            self._workflow_active = False
            self._set_running(False)

    def _reset_outputs(self):
        if self._stop_reset_callback is None:
            return 'Local simulation interrupted. Simulated gradient sig/ref and all 8 shim outputs = 0; no hardware connection.'
        return self._stop_reset_callback()

    def _on_stop(self, _):
        if not getattr(self, '_workflow_active', False):
            if self._busy():
                return super()._on_stop(_)
            # close() calls _on_stop(None) internally; closing an idle local panel
            # must not unexpectedly write to hardware.
            if _ is None or self._closed:
                return
            self._guard_action(lambda: setattr(self.status, 'value', escape(str(self._reset_outputs()))))
            self._show_dacs()
            return
        with self._lock:
            self._stop_event.set()
            released = self._folder_worker_released
        if released:
            try:
                with exclusive_task('B0 interrupt and zero'):
                    message = self._reset_outputs()
                    self.workspace._write('map_summary.json', _json_bytes(
                        dict(status='stopped', complete=False, message=str(message))))
                self._abort_result = ('stopped', message)
                self.status.value = escape(str(message))
            except Exception as exc:
                self._abort_result = ('failed', f'Interrupt reset failed: {exc}')
                self._error(self._abort_result[1])
        else:
            self.status.value = 'Interrupting… stopping the scan, then zeroing gradient sig/ref and all 8 shim DACs.'
        self.abort_btn.disabled = True

    def _show_completed_data(self):
        if self.workspace is None:
            return
        ws = self.workspace
        p = ws.params
        data = np.full((2*p['matrix_y'], p['matrix_x']), np.nan)
        count = 0
        for e in ws.entries:
            if e['status'] != 'completed':
                continue
            record = ws.read_record(e['index'])
            samples = np.atleast_2d(record['samples'])
            pe, echo = e['schedule']['pe_index'], e['schedule'].get('echo_index')
            for local, which in enumerate([echo] if echo is not None else [0,1]):
                data[which*p['matrix_y']+pe] = np.abs(samples[local])
            count += 1
        self.acquired_figure.data[0].z = data
        self.step_status.value = (f'<b>{count}/{len(ws.entries)} files completed.</b> '
            'Blank k-space rows are unmeasured. Partial coverage is not presented as a complete B0 map.')
        self.progress.max = len(ws.entries)
        self.progress.value = count
        self._show_selected_readout()

    def _show_selected_readout(self):
        if self.workspace is None or self.preview_selector.value is None or not hasattr(self, 'readout_figure'):
            return
        index = self.preview_selector.value
        entry = self.workspace.entries[index]
        values = self.workspace.read_record(index)['samples'].ravel() if entry['status']=='completed' else np.array([])
        with self.readout_figure.batch_update():
            self.readout_figure.data[0].y = values.real
            self.readout_figure.data[1].y = values.imag

    def _show_dacs(self):
        if not hasattr(self, 'dac_summary'):
            return
        state = self._dac_state_callback() if self._dac_state_callback is not None else {}
        currents = state.get('shim', {})
        names = {0:'Y',1:'X',2:'2XY',3:'X²Y²',4:'Z²',5:'Z',6:'YZ',7:'XZ'}
        rows = ''.join(f'<tr><td>{ch} · {name}</td><td>{escape(str(currents.get(ch, "Unknown")))}</td>'
                       '<td>Not calculated</td><td>Not applied by B0 Mapping</td></tr>' for ch,name in names.items())
        self.dac_summary.value = ('<b>Shim DAC summary (integer codes)</b><table><tr><th>Channel</th>'
            '<th>Current commanded value</th><th>B0 recommendation</th><th>Application</th></tr>'+rows+'</table>'
            '<p>A measured shim response matrix is required to infer DAC corrections. '
            'Field-map slopes alone do not provide calibrated shim DAC values. '
            'Commanded values are software state, not hardware readback.</p>')

    def _render_result(self, result):
        super()._render_result(result)
        if not hasattr(self, 'primary_map'):
            return
        valid = self._quantitative_valid(result)
        metrics = result.get('metrics', {})
        source = 'Simulation' if result.get('data_source', 'simulation') == 'simulation' else 'Measured data'
        with self.primary_map.batch_update():
            trace = self.primary_map.data[0]
            trace.x, trace.y, trace.z = result['x_mm'], result['y_mm'], result['field_hz']
            self.primary_map.layout.title.text = ('B0 offset (Hz)' if valid else 'Apparent field — diagnostic only (Hz)')
        if valid:
            def metric(key):
                number = metrics.get(key)
                return '—' if number is None or not np.isfinite(number) else f'{number:.1f}'
            conclusion = (f'Spatial SD: <b>{metric("std_hz")} Hz</b> · '
                          f'Peak-to-peak: <b>{metric("peak_to_peak_hz")} Hz</b>')
            if metrics.get('quality_status') == 'signal_valid_geometry_unverified':
                conclusion += ' · Geometry not verified'
        else:
            conclusion = '<b>Not a quantitative B0 map — do not use for shim correction.</b>'
        self.result_summary.value = (f'<b>{source}</b> · {conclusion}<br>'
                                     'XY projection, no slice selection. No shim correction applied.')
        self.result_box.layout.display = ''

    def _clear_map(self):
        super()._clear_map()
        if hasattr(self, 'primary_map'):
            with self.primary_map.batch_update():
                self.primary_map.data[0].z = [[None]]
                self.primary_map.data[0].x = self.primary_map.data[0].y = None
            self.result_summary.value = ''
            self.result_box.layout.display = 'none'

    def clear_results(self):
        super().clear_results()
        if hasattr(self, 'acquired_figure'):
            self.acquired_figure.data[0].z = [[None]]
            for trace in self.readout_figure.data:
                trace.y = []
            self._folder_epoch += 1
            self._workflow_active = False
            self._folder_terminal = self._folder_progress = None
            self._folder_progress_queued = self._folder_terminal_queued = False
            self.step_status.value = 'Display memory cleared. Measurement files remain on disk.'

    dispose = BasePanel.close
