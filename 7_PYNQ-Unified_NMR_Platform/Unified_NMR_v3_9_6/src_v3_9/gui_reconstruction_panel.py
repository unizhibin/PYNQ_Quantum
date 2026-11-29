"""Standalone MRI Reconstruction tab; no acquisition state or FPGA callbacks."""
from copy import deepcopy
from html import escape
import json
from pathlib import Path
import threading

import ipywidgets as widgets
import numpy as np
import plotly.graph_objects as go

from .mri_reconstruction import (discover_datasets, enhance, inspect_dataset,
                                 load_preset, reconstruct, ReconstructionCancelled,
                                 estimate_reconstruction_bytes)
from .runtime_resources import reserve_task, close_widget_tree


def default_data_root():
    for candidate in (Path(__file__).resolve().parents[1] / 'Data',
                      Path(__file__).resolve().parents[2] / 'Data',
                      Path.cwd() / 'Data', Path.cwd().parent / 'Data'):
        if candidate.is_dir():
            return candidate
    return Path.cwd() / 'Data'


class ReconstructionPanel:
    def __init__(self, data_root=None):
        self.result = None
        self._preset = None
        self._thread = None
        self._updating = False
        self._busy = False
        self._closed = False
        self._cancel = threading.Event()
        self._progress_lock = threading.Lock()
        self._pending_progress = None
        self._pending_terminal = None
        self._progress_scheduled = False
        self._ui_loop = None
        try:
            from IPython import get_ipython
            self._ui_loop = getattr(getattr(get_ipython(), 'kernel', None), 'io_loop', None)
        except ImportError:
            pass
        self._build(data_root or default_data_root())
        self.refresh_folders()

    @property
    def widget(self):
        return self._root

    def _slider(self, cls, description, **kwargs):
        return cls(description=description, continuous_update=False,
                   style={'description_width': '110px'},
                   layout=widgets.Layout(width='310px'), **kwargs)

    def _check(self, description):
        return widgets.Checkbox(description=description, indent=False,
                                layout=widgets.Layout(width='135px'))

    def _make_figure(self, title):
        fig = go.FigureWidget(data=[go.Heatmap(
            z=[], colorscale='Cividis', colorbar={'thickness': 14}, zsmooth=False,
            hovertemplate='x %{x:.4g}<br>y %{y:.4g}<br>%{z:.6g}<extra></extra>')])
        fig.update_layout(
            title={'text': title, 'font': {'size': 15}}, height=400,
            margin={'t': 45, 'b': 45, 'l': 55, 'r': 35}, autosize=True,
            template='plotly_white', xaxis={'title': 'kx'}, yaxis={'title': 'ky'},
            annotations=[dict(text='Select a folder and click Start reconstruction',
                              x=0.5, y=0.5, xref='paper', yref='paper', showarrow=False)])
        fig.layout.width = None
        fig.add_class('nmr-reconstruction-figure')
        fig._config = {**fig._config, 'responsive': True, 'displaylogo': False}
        return fig

    def _build(self, data_root):
        self.data_root = widgets.Text(value=str(data_root), description='Data root:',
                                      layout=widgets.Layout(width='70%'))
        self.refresh_btn = widgets.Button(description='Refresh folders', icon='refresh')
        self.folder = widgets.Dropdown(description='Target folder:', options=[],
                                       style={'description_width': '100px'},
                                       layout=widgets.Layout(width='auto', flex='1 1 350px'))
        self.reset_btn = widgets.Button(description='Reload defaults', icon='undo',
                                        layout=widgets.Layout(width='155px'))
        self.info = widgets.HTML()
        self.carrier = self._slider(widgets.FloatSlider, 'Demod IF (kHz):', value=80,
                                    min=0, max=500, step=0.05, readout_format='.2f')
        self.n_fe = self._slider(widgets.IntSlider, 'FE samples:', value=64,
                                 min=8, max=128, step=2)
        self.snr = self._slider(widgets.FloatSlider, 'SNR threshold:', value=0,
                                min=0, max=200, step=0.5, readout_format='.1f')
        self.use_iq = self._check('Use I + jQ')
        self.demod = self._check('Demodulate')
        self.digital_filter = self._check('Bandpass filter')
        self.hann = self._check('Hann window')
        self.hamming = self._check('Hamming window')
        self.slice_on = self._check('Slice echo')
        self.slice_range = self._slider(widgets.FloatRangeSlider, 'Slice (us):',
                                        value=(2600, 18000), min=0, max=40000,
                                        step=1, readout_format='.0f')
        self.filter_range = self._slider(widgets.FloatRangeSlider, 'Bandpass (kHz):',
                                         value=(70, 90), min=0, max=500, step=0.1,
                                         readout_format='.1f')
        self.roi_on = self._check('Enable ROI')
        self.roi_x = self._slider(widgets.FloatSlider, 'ROI x (mm):', value=15,
                                  min=0.5, max=100, step=0.5, readout_format='.1f')
        self.roi_y = self._slider(widgets.FloatSlider, 'ROI y (mm):', value=15,
                                  min=0.5, max=100, step=0.5, readout_format='.1f')
        self.clip = self._slider(widgets.FloatSlider, 'Clip percentile:', value=99.5,
                                 min=1, max=100, step=0.1, readout_format='.1f')
        self.auto_fe = self._check('Auto FE samples')
        self.view = widgets.Dropdown(description='Image view:', options=[
            ('Full image (absolute)', 'abs'), ('Full image (enhanced)', 'enhanced'),
            ('ROI (absolute)', 'roi'), ('ROI (enhanced)', 'roi_enhanced')],
            layout=widgets.Layout(width='300px'))
        self.log_kspace = self._check('Log k-space')
        self.start_btn = widgets.Button(description='Start reconstruction', icon='play',
                                        button_style='success',
                                        layout=widgets.Layout(width='195px', height='34px'))
        self.stop_btn = widgets.Button(description='Stop', icon='stop',
                                       button_style='danger', disabled=True,
                                       layout=widgets.Layout(width='85px'))
        self.progress = widgets.IntProgress(value=0, max=1, description='PE lines:',
                                            layout=widgets.Layout(width='250px'))
        self.status = widgets.HTML()
        self.settings_html = widgets.HTML()
        self.fig_kspace = self._make_figure('k-space |magnitude|')
        self.fig_image = self._make_figure('Reconstructed Image (|image|)')
        self._param_controls = [self.carrier, self.n_fe, self.snr, self.use_iq,
                                self.demod, self.digital_filter, self.hann, self.hamming,
                                self.slice_on, self.slice_range, self.filter_range,
                                self.roi_on, self.roi_x, self.roi_y, self.clip, self.auto_fe]
        self._controls = [self.data_root, self.refresh_btn, self.folder, self.reset_btn,
                          self.view, self.log_kspace, *self._param_controls]
        def row(children):
            return widgets.HBox(children, layout=widgets.Layout(
                width='100%', flex_flow='row wrap', align_items='center', grid_gap='6px'))
        self.advanced = widgets.Accordion(children=[widgets.VBox([
            row([self.data_root, self.refresh_btn]),
            row([self.slice_on, self.slice_range, self.filter_range]),
            row([self.roi_on, self.roi_x, self.roi_y]),
            row([self.clip, self.auto_fe]),
        ], layout=widgets.Layout(max_height='165px', overflow='auto')),
            self.settings_html], selected_index=None)
        self.advanced.set_title(0, 'More options: slice / bandpass / ROI / data location')
        self.advanced.set_title(1, 'Complete reconstruction settings')
        # Widths are CSS widget widths, so figures follow notebook width.
        plots = row([
            widgets.Box([self.fig_kspace], layout=widgets.Layout(width='49%', min_width='320px')),
            widgets.Box([self.fig_image], layout=widgets.Layout(width='49%', min_width='320px'))])
        self._root = widgets.VBox([
            widgets.HTML('<style>.nmr-reconstruction-figure {'
                         'width:100%; min-width:0; flex:1 1 0%;}</style>'),
            row([self.folder, self.reset_btn, self.start_btn, self.stop_btn, self.progress]),
            row([self.carrier, self.n_fe, self.snr]),
            row([self.use_iq, self.demod, self.digital_filter, self.hann, self.hamming,
                 self.view, self.log_kspace]),
            self.advanced, row([self.info, self.status]), plots,
        ], layout=widgets.Layout(width='100%', padding='4px'))
        self.refresh_btn.on_click(lambda _: self.refresh_folders())
        self.reset_btn.on_click(lambda _: self._on_folder())
        self.folder.observe(self._on_folder, names='value')
        self.start_btn.on_click(self._on_start)
        self.stop_btn.on_click(self._on_stop)
        self.data_root.observe(self._on_root_edit, names='value')
        for control in self._param_controls:
            control.observe(self._on_parameter, names='value')
        self.view.observe(self._on_view, names='value')
        self.log_kspace.observe(lambda _: self._draw_result(), names='value')

    def _status(self, message, colour='#8b949e'):
        if self._closed:
            return
        self.status.value = f'<span style="color:{colour}">{escape(message)}</span>'

    def clear_results(self):
        """Release result arrays while keeping the two owned figures reusable."""
        if self._busy:
            raise RuntimeError('Stop reconstruction and wait for it to finish before clearing results.')
        if not self._closed:
            self._clear()

    def close(self):
        """Cancel pending work and dispose only this panel's widget tree."""
        if self._closed:
            return
        self._closed = True
        self._cancel.set()
        self._clear()
        with self._progress_lock:
            self._pending_progress = None
            self._pending_terminal = None
        # Workers never access widgets directly; already queued callbacks check closed.
        # Their resource lease remains held until numerical work has really stopped.
        close_widget_tree(self._root)

    def _clear(self):
        self.result = None
        self.progress.value = 0
        for fig in (self.fig_kspace, self.fig_image):
            with fig.batch_update():
                fig.data[0].z = []
                fig.data[0].x = []
                fig.data[0].y = []
                fig.layout.annotations[0].visible = True

    def _on_root_edit(self, change):
        if not self._updating:
            self._clear()
            self._preset = None
            self.start_btn.disabled = True
            self._status('Data root changed. Click Refresh folders.')

    def refresh_folders(self):
        if self._closed or self._busy:
            return
        self._updating = True
        self._clear()
        try:
            root = Path(self.data_root.value).expanduser().resolve()
            folders = discover_datasets(root)
            previous = self.folder.value
            self.folder.options = [(str(p.relative_to(root)) if p != root else p.name,
                                    str(p)) for p in folders]
            if previous in [str(p) for p in folders]:
                self.folder.value = previous
            else:
                self.folder.value = str(folders[0]) if folders else None
        except (OSError, ValueError) as exc:
            self.folder.options = []
            self._status(str(exc), '#f85149')
        finally:
            self._updating = False
        self._on_folder()

    def _on_folder(self, change=None):
        if self._closed or self._updating or self._busy:
            return
        self._clear()
        self._preset = None
        self.start_btn.disabled = True
        self.info.value = ''
        self.settings_html.value = ''
        if not self.folder.value:
            self._status('No numbered .txt datasets found. Set Data root and refresh.')
            return
        self._updating = True
        try:
            preset = load_preset(self.folder.value)
            info = inspect_dataset(self.folder.value)
            cfg = preset['settings']
            # Assign every interactive value on every load, even if unchanged.
            self.carrier.value = cfg['F0_HZ'] / 1000
            self.auto_fe.value = cfg['N_FE_TARGET'] is None
            self.n_fe.value = cfg['N_FE_TARGET'] or max(64, min(2048, info['samples'] // 4))
            self.snr.value = cfg['SNR_THRESHOLD']
            for widget, key in ((self.use_iq, 'USE_IQ'), (self.demod, 'DEMOD_ENABLED'),
                                (self.digital_filter, 'DIGITAL_FILTER'), (self.hann, 'APPLY_HANN'),
                                (self.hamming, 'APPLY_HAMMING'), (self.slice_on, 'ECHO_SLICE_ON'),
                                (self.roi_on, 'ENABLE_ROI')):
                widget.value = bool(cfg[key])
            self.slice_range.value = (cfg['ECHO_SLICE_START'], cfg['ECHO_SLICE_END'])
            self.filter_range.value = (cfg['F_LOW'] / 1000, cfg['F_HIGH'] / 1000)
            self.roi_x.value, self.roi_y.value = cfg['ROI_MM_X'], cfg['ROI_MM_Y']
            self.clip.value = cfg['enhance_clip']
            self.view.value = 'abs'
            self.log_kspace.value = False
            self.advanced.selected_index = None
            self._preset = preset
            self.progress.max = info['lines']
            self.info.value = (f"<b>{escape(preset['group'])}</b> &nbsp; "
                               f"{info['lines']} PE &times; {info['samples']:,} samples &nbsp;|&nbsp;")
            self._show_settings()
            self._status('Defaults loaded. Click Start reconstruction.')
        except (ValueError, OSError, KeyError, MemoryError) as exc:
            self._status(str(exc), '#f85149')
        finally:
            self._updating = False
            self._set_busy(False)

    def get_settings(self):
        if self._preset is None:
            raise ValueError('Load a matching HostImager preset first.')
        # Full fresh copy includes all geometry, time-factor, ky, and ROI-center
        # constants. Overriding only widgets cannot retain another group's values.
        cfg = deepcopy(self._preset['settings'])
        cfg.update(F0_HZ=self.carrier.value * 1000,
                   N_FE_TARGET=None if self.auto_fe.value else self.n_fe.value,
                   SNR_THRESHOLD=self.snr.value, USE_IQ=self.use_iq.value,
                   DEMOD_ENABLED=self.demod.value, DIGITAL_FILTER=self.digital_filter.value,
                   APPLY_HANN=self.hann.value, APPLY_HAMMING=self.hamming.value,
                   ECHO_SLICE_ON=int(self.slice_on.value),
                   ECHO_SLICE_START=self.slice_range.value[0],
                   ECHO_SLICE_END=self.slice_range.value[1],
                   F_LOW=self.filter_range.value[0] * 1000,
                   F_HIGH=self.filter_range.value[1] * 1000,
                   ENABLE_ROI=self.roi_on.value, ROI_MM_X=self.roi_x.value,
                   ROI_MM_Y=self.roi_y.value, enhance_clip=self.clip.value)
        return cfg

    def _show_settings(self):
        self.settings_html.value = '<pre style="max-height:260px;overflow:auto">' + escape(
            json.dumps(self.get_settings(), indent=2)) + '</pre>'

    def _on_parameter(self, change):
        if not self._updating and not self._busy and self._preset:
            self._clear()
            self._show_settings()
            self._sync_dependencies()
            self._status('Parameters changed. Click Start reconstruction, or Reload defaults.')

    def _on_start(self, _):
        if self._closed or self._busy or self.start_btn.disabled or self._preset is None:
            return
        folder, settings = self.folder.value, self.get_settings()
        try:
            lease = reserve_task('MRI reconstruction', estimate_reconstruction_bytes(folder, settings))
        except Exception as exc:
            self._status(f'Cannot start reconstruction: {exc}', '#f85149')
            return
        try:
            self._clear()
            self._cancel.clear()
            self._set_busy(True)
            self._status('Reading raw files and reconstructing...', '#d29922')
            self._thread = threading.Thread(target=self._worker, args=(folder, settings, lease), daemon=True)
            self._thread.start()
        except Exception as exc:
            lease.release()
            self._thread = None
            self._set_busy(False)
            self._status(f'Cannot start reconstruction worker: {exc}', '#f85149')

    def _on_stop(self, _=None):
        if self._busy and not self._closed:
            self._cancel.set()
            self.stop_btn.disabled = True
            self._status('Stopping reconstruction...', '#d29922')

    def _dispatch(self, callback):
        if self._closed:
            return
        def guarded():
            if not self._closed:
                callback()
        if self._ui_loop is not None:
            self._ui_loop.add_callback(guarded)
        else:
            # Headless tests / non-kernel Python have no notebook UI event loop.
            guarded()

    def _worker(self, folder, settings, lease):
        result, error, cancelled = None, None, False
        try:
            with lease:
                result = reconstruct(folder, settings, progress=self._progress, cancel=self._cancel)
                cancelled = self._cancel.is_set()
        except ReconstructionCancelled:
            cancelled = True
        except Exception as exc:
            error = str(exc)
        with self._progress_lock:
            if self._closed:
                return
            self._pending_terminal = (result, error, cancelled)
        # Queue only a bound method: close can release result arrays even if the
        # notebook event loop never drains its callback queue again.
        self._dispatch(self._finish_pending)

    def _finish_pending(self):
        with self._progress_lock:
            pending = self._pending_terminal
            self._pending_terminal = None
        if pending is not None:
            self._finish(*pending)

    def _finish(self, result, error, cancelled):
        try:
            if cancelled or error:
                self._clear()
                self._status('Reconstruction stopped.' if cancelled else f'Reconstruction failed: {error}',
                             '#d29922' if cancelled else '#f85149')
            else:
                self.result = result
                self._draw_result()
                pe, fe = result.kspace.shape
                self._status(f'Done. {pe} x {fe}. '
                             f"FOV: {result.geometry['FOVx'] * 1000:.2f} x "
                             f"{result.geometry['FOVy'] * 1000:.2f} mm.", '#3fb950')
        except Exception as exc:
            self._clear()
            self._status(f'Reconstruction display failed: {exc}', '#f85149')
        finally:
            self._set_busy(False)

    def _progress(self, current, total):
        with self._progress_lock:
            self._pending_progress = (current, total)
            if self._progress_scheduled or self._closed:
                return
            self._progress_scheduled = True
        self._dispatch(self._flush_progress)

    def _flush_progress(self):
        with self._progress_lock:
            pending = self._pending_progress
            self._pending_progress = None
            self._progress_scheduled = False
        if pending is not None and self._busy:
            current, total = pending
            self.progress.max, self.progress.value = total, current

    def _set_busy(self, busy):
        self._busy = busy
        self.stop_btn.disabled = not busy
        for control in self._controls:
            control.disabled = busy
        valid = self._preset is not None
        self.start_btn.disabled = busy or not valid
        self.reset_btn.disabled = busy or not self.folder.value
        for control in [*self._param_controls, self.view, self.log_kspace]:
            control.disabled = busy or not valid
        if valid and not busy:
            self._sync_dependencies()

    def _sync_dependencies(self):
        locked = self._busy or self._preset is None
        self.n_fe.disabled = locked or self.auto_fe.value
        self.slice_range.disabled = locked or not self.slice_on.value
        self.filter_range.disabled = locked or not self.digital_filter.value
        self.roi_x.disabled = self.roi_y.disabled = locked or not self.roi_on.value
        self.clip.disabled = locked or self.view.value not in ('enhanced', 'roi_enhanced')

    def _on_view(self, change):
        self._sync_dependencies()
        self._draw_result()

    def _draw_result(self):
        if self._closed or self._updating or self.result is None:
            return
        result = self.result
        kspace = np.abs(result.kspace)
        if self.log_kspace.value:
            kspace = np.log1p(kspace)
        self._draw_heatmap(self.fig_kspace, kspace)
        self.fig_kspace.layout.title.text = (
            'k-space log(1 + |magnitude|)' if self.log_kspace.value else 'k-space |magnitude|')
        view = self.view.value
        is_roi = view.startswith('roi')
        if is_roi and result.roi is None:
            with self.fig_image.batch_update():
                self.fig_image.data[0].z = []
                self.fig_image.layout.annotations[0].text = 'Enable ROI and reconstruct to see this view'
                self.fig_image.layout.annotations[0].visible = True
            return
        image = result.roi if is_roi else result.magnitude
        if view in ('enhanced', 'roi_enhanced'):
            image = enhance(image, result.settings['enhance_clip'])
        self._draw_heatmap(self.fig_image, image)
        with self.fig_image.batch_update():
            if is_roi:
                # Match the host's requested mm extent, including clipped crops.
                width, height = result.settings['ROI_MM_X'], result.settings['ROI_MM_Y']
                self.fig_image.data[0].x = np.linspace(-width/2 + width/(2*image.shape[1]),
                                                       width/2 - width/(2*image.shape[1]), image.shape[1])
                self.fig_image.data[0].y = np.linspace(-height/2 + height/(2*image.shape[0]),
                                                       height/2 - height/(2*image.shape[0]), image.shape[0])
            self.fig_image.layout.xaxis.title.text = 'x (mm)' if is_roi else 'x (FE)'
            self.fig_image.layout.yaxis.title.text = 'y (mm)' if is_roi else 'y (PE)'
            self.fig_image.layout.yaxis.scaleanchor = 'x' if is_roi else None
            self.fig_image.layout.yaxis.scaleratio = 1 if is_roi else None
            self.fig_image.layout.title.text = {
                'abs': 'Reconstructed Image (|image|)', 'enhanced': 'Reconstructed Image (enhanced)',
                'roi': f'ROI {result.settings["ROI_MM_X"]:g} x {result.settings["ROI_MM_Y"]:g} mm (abs)',
                'roi_enhanced': f'ROI {result.settings["ROI_MM_X"]:g} x {result.settings["ROI_MM_Y"]:g} mm (enhanced)',
            }[view]
            if view in ('enhanced', 'roi_enhanced'):
                self.fig_image.data[0].zauto = False
                self.fig_image.data[0].zmin, self.fig_image.data[0].zmax = 0, 1

    @staticmethod
    def _draw_heatmap(fig, array):
        with fig.batch_update():
            fig.layout.annotations[0].visible = False
            fig.data[0].z = np.asarray(array)
            fig.data[0].x = np.arange(array.shape[1])
            fig.data[0].y = np.arange(array.shape[0])
            fig.data[0].zauto = True
            fig.data[0].zmin = None
            fig.data[0].zmax = None
            fig.layout.xaxis.autorange = True
            fig.layout.yaxis.autorange = True
