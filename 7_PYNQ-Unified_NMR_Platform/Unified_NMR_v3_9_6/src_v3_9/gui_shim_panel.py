# ----------------------------------------------------------------------------------
# Authors: Yitian Chen, Zhibin Zhao, Yichao Peng
# Affiliation: Institut für Intelligente Sensorik und Theoretische Elektrotechnik (IIS), University of Stuttgart, Germany
# Release date: 2026.07.01
# Software release: Unified NMR / MRI Control Software v3.6
# ----------------------------------------------------------------------------------

# ----------------------------------------------------------------------------------
# -- src_v3_9.gui_shim_panel
# --   Auto-Shim panel — manual DAC sliders for all 8 shim channels plus
# --   pluggable automated optimisation.
# ----------------------------------------------------------------------------------

from html import escape
import copy
import logging
import math
import threading

import ipywidgets as widgets
import plotly.graph_objects as go

from .shim_algorithms import (
    SHIM_CHANNEL_NAMES, DAC_MIN, DAC_MAX, measure_lineshape, measure_t2star_ms,
)
from .shim_strategy import ShimContext, ShimStopped, Strategy, load_strategy
from .shim_strategies import bounded_bayesian, golden_section, nelder_mead
from .shim_strategies._t2star import FID_METRICS
from .runtime_resources import reserve_task, MIB


LOG = logging.getLogger('autoshim.runner')
ACCEPTANCE_METRICS = (
    (50, 'FWHM (Hz)'), (0.55, 'Width at 0.55% (Hz)'),
    (0.11, 'Width at 0.11% (Hz)'), ('t2star', 'T2* (ms)'),
)


class ShimPanel:
    """Manual + automated shim control."""

    def __init__(self, run_fid_callback, shim_dac_set_fn=None, *, run_experiment_callback=None,
                 frequency_supported=False, load_fid_callback=None):
        """
        Parameters
        ----------
        run_fid_callback : callable(averages, stop_event) → (ch0_arr, ch1_arr, fs_hz)
        shim_dac_set_fn  : callable(channel: int, value: int) | None
            Sets one shim DAC channel.  Falls back to mri_overlay if None.
        """
        self._run_fid = run_fid_callback
        self._run_experiment = run_experiment_callback
        self._strategies = {module.STRATEGY['name']: Strategy.from_module(module)
                            for module in (golden_section, nelder_mead, bounded_bayesian)}
        self._drafts = {}
        self._selected_strategy = None
        self._shim_dac_set_fn = shim_dac_set_fn
        self._frequency_supported = bool(frequency_supported)
        self._load_fid_callback = load_fid_callback
        self._active_params = None
        self._frequency_run_id = 0
        self._frequency_evaluation_count = 0
        self.frequency_history = []
        self._frequency_report = None
        self._frequency_before_hz = None
        self._stop_flag = threading.Event()
        self._shim_thread = None
        self._dac_lock = threading.RLock()
        self._syncing_slider = False
        self._stop_message = ''
        self.last_score = None
        self._current_dac = {ch: 0 for ch in range(8)}
        self._commanded_channels = set()
        self._final_applied_dac = None
        self._snr_locks = {}
        self._best_measurement = None
        self._dac_summary_state = 'Initial software values'
        self._build()

    # ── public API ────────────────────────────────────────────────────────────
    @property
    def widget(self) -> widgets.VBox:
        return self._root

    def sync_commanded_dacs(self, mapping):
        """Synchronize externally completed DAC commands without writing hardware."""
        values = dict(mapping)
        for channel, value in values.items():
            if (isinstance(channel, bool) or not isinstance(channel, int) or channel not in range(8)
                    or isinstance(value, bool) or not isinstance(value, int)
                    or not DAC_MIN <= value <= DAC_MAX):
                raise ValueError('DAC state requires integer channels 0..7 and values 0..4095.')
        with self._dac_lock:
            if self._shim_thread is not None:
                raise RuntimeError('Cannot replace shim state while Auto-Shim is running.')
            self._current_dac.update(values)
            for channel in values:
                self._snr_locks.pop(channel, None)
            self._commanded_channels.update(values)
            self._final_applied_dac = None
            for channel in values:
                self._sync_slider(channel)
            self._dac_summary_state = (
                'Zero: all eight channels externally commanded to 0'
                if len(values) == 8 and all(value == 0 for value in values.values()) else
                'Externally commanded DAC values')
            self._update_dac_summary()

    def get_dac_state(self):
        """Copy software state, distinguishing unwritten defaults from commands."""
        with self._dac_lock:
            return {'current_dac': self._current_dac.copy(),
                    'known': len(self._commanded_channels) == 8,
                    'known_channels': sorted(self._commanded_channels),
                    'hardware_readback': False}

    def report_frequency_calibration(self, report):
        """Display measured IF and the corresponding software frequency commands."""
        with self._dac_lock:
            if not self.frequency_history:
                self._frequency_before_hz = None
            if self._frequency_before_hz is None and report.get('actual_tx_hz') is not None:
                self._frequency_before_hz = float(report['actual_tx_hz'])
            self._frequency_report = copy.deepcopy(report)
            row = {key: value for key, value in report.items()
                   if key not in ('history', 'assumptions', 'sample_if_hz')}
            if not self.frequency_history or row != self.frequency_history[-1]:
                self.frequency_history.append(copy.deepcopy(row))
                if report.get('stage') in ('measured', 'converged', 'failed'):
                    LOG.info('IF calibration evaluation=%s pass=%s M=%s TXfield_MHz=%s RXfield_MHz=%s measuredIF_Hz=%s stage=%s SNR=%s localProminence=%s noiseBand_Hz=%s..%s window=%s',
                             report.get('evaluation'), report.get('pass_index', report.get('passes')),
                             report.get('pll_multi'), report.get('tx_field_mhz'), report.get('rx_field_mhz'),
                             report.get('measured_if_hz'), report.get('stage'),
                             report.get('snr'), report.get('local_if_prominence'),
                             report.get('background_min_hz'), report.get('background_max_hz'),
                             report.get('window'))
            self.frequency_history = self.frequency_history[-10000:]
            self._render_frequency_report()

    def _render_frequency_report(self, outcome='Latest calibration'):
        if not self.frequency_history:
            self.frequency_result.value = ('Larmor calibration unavailable in this local demo.'
                                           if not self._frequency_supported else
                                           '<b>Larmor</b> · Before: — → Current: — MHz · Awaiting calibration')
            return
        measured = next((row for row in reversed(self.frequency_history)
                         if row.get('measured_if_hz') is not None and row.get('actual_lo_hz') is not None), None)
        before = self._frequency_before_hz
        before_text = '—' if before is None else f'{before / 1e6:.6f}'
        current = ('—' if measured is None else
                   f'{(measured["actual_lo_hz"] + measured["measured_if_hz"]) / 1e6:.6f}')
        latest = self.frequency_history[-1]
        stage = latest.get('stage')
        state = {'acquiring': 'Calibrating…', 'measured': 'Adjusting…',
                 'converged': 'Calibrated', 'failed': 'Calibration failed'}.get(stage, 'Pending')
        if outcome.startswith('Stopped'):
            state = 'Stopped · last estimate'
        elif outcome.startswith('Failed'):
            state = 'Failed · last estimate'
        self.frequency_result.value = (
            f'<b>Larmor</b> · Before (TX): <b>{before_text}</b> → '
            f'Current (FID): <b>{current} MHz</b> · {escape(state)}')

    def _on_load_calibration_fid(self, _):
        if self._shim_thread is not None or self._load_fid_callback is None:
            return
        try:
            message = self._load_fid_callback()
            self._frequency_run_id += 1
            self._frequency_evaluation_count = 0
            self.frequency_history.clear()
            self._frequency_report = None
            self._render_frequency_report()
            self.shim_status.value = escape(message)
        except Exception as exc:
            self._show_error(exc)

    def _set_shim_dac(self, ch: int, val: int):
        if self._shim_dac_set_fn is not None:
            self._shim_dac_set_fn(ch, val)
        else:
            from . import mri_overlay
            hw = mri_overlay.get_overlay()
            if not hw.initialized:
                raise RuntimeError("FPGA not initialised.")
            hw.shim_da4_set(ch, val)

    # ── build ─────────────────────────────────────────────────────────────────
    def _build(self):
        self._root = widgets.VBox([
            self._build_manual_dac(),
            self._build_auto_shim(),
            self._build_progress(),
        ], layout=widgets.Layout(padding='8px', width='100%'))
        self._on_strategy_selected(None)
        self._update_dac_summary()

    # ── manual DAC ─────────────────────────────────────────────────────────────
    def _build_manual_dac(self) -> widgets.Widget:
        header = widgets.HTML('<b style="color:#58a6ff">Manual Shim DAC Channels</b>')
        self._dac_sliders = {}
        for ch in range(8):
            s = widgets.IntSlider(
                value=0, min=DAC_MIN, max=DAC_MAX, step=1,
                description=f'Ch {ch} ({SHIM_CHANNEL_NAMES[ch]}):',
                continuous_update=False,
                layout=widgets.Layout(width='480px'),
                style={'description_width': '100px'})
            s.observe(self._make_dac_observer(ch), names='value')
            self._dac_sliders[ch] = s

        left = widgets.VBox([self._dac_sliders[i] for i in range(4)])
        right = widgets.VBox([self._dac_sliders[i] for i in range(4, 8)])
        self.reset_dac_btn = widgets.Button(
            description='Reset all to 0', button_style='warning',
            layout=widgets.Layout(width='160px', height='30px'))
        self.reset_dac_btn.on_click(self._on_reset_dac)

        return widgets.VBox([header, widgets.HBox([left, right]), self.reset_dac_btn],
                            layout=widgets.Layout(border='1px solid #30363d',
                                                  padding='8px',
                                                  margin='0 0 8px 0'))

    def _sync_slider(self, ch):
        self._syncing_slider = True
        try:
            self._dac_sliders[ch].value = self._current_dac[ch]
        finally:
            self._syncing_slider = False

    def _write_dac(self, ch, val):
        self._set_shim_dac(ch, val)
        self._current_dac[ch] = int(val)
        self._commanded_channels.add(ch)
        self._sync_slider(ch)
        self._dac_summary_state = 'Running: current DAC' if self._shim_thread is not None else 'Current DAC'
        self._update_dac_summary()

    def _update_dac_summary(self):
        """Report software commands, never infer a best candidate after Stop."""
        rows = []
        for ch in range(8):
            final = ('—' if self._final_applied_dac is None else
                     str(int(self._final_applied_dac[ch])))
            command_state = ('Commanded' if ch in self._commanded_channels else
                             'Not written by this panel')
            if ch in self._snr_locks:
                command_state += f' · SNR locked at {self._snr_locks[ch]}'
            rows.append(
                f'<tr><th scope="row">Ch {ch} ({escape(SHIM_CHANNEL_NAMES[ch])})</th>'
                f'<td>{int(self._current_dac[ch])}</td><td>{final}</td>'
                f'<td>{command_state}</td></tr>')
        self._dac_summary.value = (
            f'<b>{escape(self._dac_summary_state)}</b>'
            '<p>Software commanded values; no hardware readback. '
            'Unwritten entries are initial software values.</p>'
            '<table><thead><tr><th>Shim channel</th><th>Current DAC (integer)</th>'
            '<th>Final applied DAC (snapshot)</th><th>Command state</th>'
            '</tr></thead><tbody>' + ''.join(rows) + '</tbody></table>'
            + ('<p>No completed-run recommendation is available.</p>'
               if self._final_applied_dac is None else ''))

    def _make_dac_observer(self, ch: int):
        def _obs(change):
            with self._dac_lock:
                if self._syncing_slider:
                    return
                if self._shim_thread is not None:
                    self._sync_slider(ch)
                    return
                try:
                    self._snr_locks.pop(ch, None)
                    self._write_dac(ch, change['new'])
                except Exception as exc:
                    self._sync_slider(ch)
                    self._show_error(exc)
                    self._dac_summary_state = 'Write failed: last successful software commands'
                    self._update_dac_summary()
        return _obs

    def _on_reset_dac(self, _):
        self._stop_flag.set()
        with self._dac_lock:
            self._final_applied_dac = None
            self._snr_locks.clear()
            failures = []
            for ch in self._dac_sliders:
                try:
                    self._write_dac(ch, 0)
                except Exception as exc:
                    failures.append(f'Ch {ch}: {exc}')
            self._stop_message = 'All shim channels set to 0.'
            if failures:
                self._stop_message = 'Zero write failed on ' + ', '.join(failures)
                self._show_error(self._stop_message)
            else:
                self.shim_status.value = self._stop_message
            self._dac_summary_state = ('Zero write failed: last successful software commands'
                                       if failures else 'Zero: all eight channels commanded to 0')
            self._update_dac_summary()
            self.stop_shim_btn.disabled = True

    def _show_error(self, error):
        self.shim_status.value = (
            f'<span style="color:#f85149">{escape(str(error))}</span>')

    def _on_apply_best(self, _):
        """Explicitly apply one measured eight-DAC vector, without acquiring FIDs."""
        with self._dac_lock:
            if self._shim_thread is not None or self._best_measurement is None:
                return
            best = copy.deepcopy(self._best_measurement)
            started = False
            try:
                with reserve_task('Apply historical best shim DAC'):
                    started = True
                    self._final_applied_dac = None
                    self._snr_locks.clear()
                    self._acceptance_result.value = (
                        'DAC setting changed. Previous Before/After results are no longer current; '
                        'the applied historical point has not been remeasured.')
                    if self._frequency_supported:
                        self.frequency_result.value = (
                            '<b>Larmor</b> · DAC setting changed; frequency has not been recalibrated.')
                    for channel in range(8):
                        try:
                            self._write_dac(channel, best['dacs'][channel])
                        except Exception as exc:
                            raise RuntimeError(f'Historical best write failed on Ch {channel}: {exc}') from exc
                    self._final_applied_dac = self._current_dac.copy()
                    self.last_score = best['score']
                    self._dac_summary_state = 'Historical best DAC applied (software commanded; no hardware readback)'
                    self.shim_status.value = (
                        f'Historical best applied · Round {best["round"]}, step {best["step"]} · '
                        f'Recorded {escape(best["label"])}: {best["score"]:.4g} (not remeasured)')
                    LOG.info('Applied historical best round=%s step=%s %s=%s DAC=%s',
                             best['round'], best['step'], best['label'], best['score'], best['dacs'])
                    self._update_dac_summary()
            except Exception as exc:
                if started:
                    self._final_applied_dac = None
                    self.last_score = None
                    self._dac_summary_state = 'Historical best apply failed: last successful software commands'
                    self._update_dac_summary()
                self._show_error(exc)

    # ── auto-shim ──────────────────────────────────────────────────────────────
    def _build_auto_shim(self) -> widgets.Widget:
        header = widgets.HTML('<b style="color:#58a6ff">Auto-Shim Optimisation</b>')
        self.strategy_choice = widgets.Dropdown(
            options=list(self._strategies), description='Strategy:',
            layout=widgets.Layout(width='380px'))
        self.strategy_upload = widgets.FileUpload(
            accept='.py', multiple=False, description='Load Python strategy',
            tooltip='Load a trusted Python file into the notebook kernel.',
            layout=widgets.Layout(width='230px'))
        self.metric_choice = widgets.Dropdown(
            options=[(label, key) for key, (label, _) in FID_METRICS.items()],
            value='t2star', description='Metric:',
            layout=widgets.Layout(width='380px'))
        self.pll_multi = widgets.FloatText(value=1.0, description='pll_multi:',
            disabled=not self._frequency_supported, layout=widgets.Layout(width='240px'))
        self.frequency_calibration = widgets.Checkbox(value=self._frequency_supported,
            description='Calibrate actual IF to 100 kHz', disabled=not self._frequency_supported,
            layout=widgets.Layout(width='320px'))
        self.load_calibration_fid_btn = widgets.Button(description='Load gradient-free FID',
            disabled=not self._frequency_supported or self._load_fid_callback is None,
            layout=widgets.Layout(width='240px'))
        self.load_calibration_fid_btn.on_click(self._on_load_calibration_fid)
        self.frequency_result = widgets.HTML(layout=widgets.Layout(width='100%', min_width='0', overflow='auto'))
        self._render_frequency_report()
        frequency_help = widgets.HTML(
            '<b>Actual RF/LO (MHz) = sequence frequency (MHz) × pll_multi.</b> TX is above LO; '
            'target actual IF is fixed at 100000 Hz. When enabled, each candidate is calibrated before scoring.'
            if self._frequency_supported else
            'Local demo: frequency tuning is unavailable; no hardware IF calibration is claimed.')
        self.strategy_help = widgets.HTML()
        self.parameter_prompt = widgets.Textarea(
            placeholder='One name = value per line, or paste a JSON object.',
            layout=widgets.Layout(width='100%', height='130px'))

        self.run_shim_btn = widgets.Button(
            description='▶ Run Auto-Shim', button_style='success',
            layout=widgets.Layout(width='160px', height='32px'))
        self.stop_shim_btn = widgets.Button(
            description='■ Stop', button_style='danger',
            layout=widgets.Layout(width='100px', height='32px'), disabled=True)
        self.apply_best_btn = widgets.Button(
            description='Apply historical best DAC', button_style='info', disabled=True,
            tooltip='Apply the best recorded full 8-channel DAC setting from the latest run, across all rounds.',
            layout=widgets.Layout(width='230px', height='32px'))
        self.shim_status = widgets.HTML('<span style="color:#8b949e">Idle.</span>')

        self.run_shim_btn.on_click(self._on_run_shim)
        self.stop_shim_btn.on_click(self._on_stop_shim)
        self.apply_best_btn.on_click(self._on_apply_best)

        self.strategy_choice.observe(self._on_strategy_selected, names='value')
        self.strategy_upload.observe(self._on_strategy_upload, names='value')
        self.metric_choice.observe(self._on_metric_selected, names='value')
        source_row = widgets.HBox([self.strategy_choice, self.strategy_upload])
        ctrl_row = widgets.HBox([self.run_shim_btn, self.stop_shim_btn, self.apply_best_btn, self.shim_status],
                                layout=widgets.Layout(align_items='center', flex_flow='row wrap'))
        return widgets.VBox([
            header, source_row, self.metric_choice,
            widgets.HBox([self.pll_multi, self.frequency_calibration, self.load_calibration_fid_btn],
                         layout=widgets.Layout(flex_flow='row wrap')),
            frequency_help, self.frequency_result, widgets.HTML('<b>Parameter prompt</b>'),
            self.parameter_prompt, self.strategy_help, ctrl_row,
        ], layout=widgets.Layout(border='1px solid #30363d', padding='8px',
                                 margin='0 0 8px 0'))

    def _on_strategy_upload(self, change):
        uploaded = change['new']
        if not uploaded or self._shim_thread is not None:
            return
        try:
            if isinstance(uploaded, dict):  # ipywidgets 7
                filename, upload = next(iter(uploaded.items()))
            else:  # ipywidgets 8
                upload = uploaded[0]
                filename = upload['name']
            strategy = load_strategy(filename, bytes(upload['content']))
            key = f'File: {filename}'
            self._drafts.pop(key, None)
            if self._selected_strategy == key:
                self._selected_strategy = None
            self._strategies[key] = strategy
            self.strategy_choice.options = [
                (strategy.name if not name.startswith('File: ') else
                 f'{strategy.name} ({name[6:]})', name)
                for name, strategy in self._strategies.items()
            ]
            self.strategy_choice.value = key
            self._on_strategy_selected(None)
            self.shim_status.value = f'Loaded {escape(strategy.name)}.'
        except ImportError as exc:
            if exc.name == 'src_v3_9.shim_algorithms' and 'DacSpace' in str(exc):
                self._show_error('This kernel has an older shim_algorithms module. '
                                 'Restart the notebook kernel, run its launch cell, and select the strategy again.')
            else:
                self._show_error(f'Strategy load failed: {exc}')
        except BaseException as exc:
            self._show_error(f'Strategy load failed: {exc}')
        finally:
            self.strategy_upload.value = {} if isinstance(uploaded, dict) else ()
            if hasattr(self.strategy_upload, '_counter'):  # Allow reloading the same file on v7.
                self.strategy_upload._counter = 0

    def _on_strategy_selected(self, _):
        key = self.strategy_choice.value
        if key is None:
            return
        if self._selected_strategy is not None and self._selected_strategy != key:
            self._drafts[self._selected_strategy] = self.parameter_prompt.value
        self._selected_strategy = key
        strategy = self._strategies[key]
        self.parameter_prompt.value = strategy.default_prompt(self._drafts.get(key, ''))
        intro = ('Use the strategy’s free-form prompt syntax or paste a JSON object.'
                 if strategy.parse_prompt else
                 'Use one name = value per line or paste a JSON object.')
        self.parameter_prompt.placeholder = intro
        rows = []
        for name, spec in strategy.parameters.items():
            low, high = spec.get('min'), spec.get('max')
            bounds = ''
            if low is not None or high is not None:
                bounds = f', {low if low is not None else "−∞"} to {high if high is not None else "∞"}'
            if spec.get('unique'):
                bounds += ', distinct values'
            default = (f'default {strategy.format_value(name, spec["default"])}'
                       if 'default' in spec else 'required')
            details = escape(f'{spec["type"]}{bounds}, {default}')
            unit = escape(str(spec.get('unit', '')))
            help_text = escape(str(spec.get('help', '')))
            rows.append(f'<li><code>{escape(name)}</code> {unit} ({details}). {help_text}</li>')
        self.strategy_help.value = (
            f'{intro} Omitted parameters use their defaults where provided.'
            f'<ul>{"".join(rows)}</ul>' if rows else f'{intro} No parameters required.')
        self.metric_choice.layout.display = '' if strategy.selectable_metric else 'none'
        self._on_metric_selected(None)

    def _on_metric_selected(self, _):
        if self._shim_thread is not None:
            return
        strategy = self._strategies[self.strategy_choice.value]
        label = (FID_METRICS[self.metric_choice.value][1] if strategy.selectable_metric
                 else strategy.metric_label)
        self._score_fig.layout.yaxis.title.text = label
        self._clear_progress_plot()
        self.shim_progress.value = 0
        self.last_score = None
        self.shim_status.value = '<span style="color:#8b949e">Idle.</span>'

    def _build_progress(self) -> widgets.Widget:
        header = widgets.HTML('<b style="color:#58a6ff">Strategy Progress</b>')
        self._score_fig = go.FigureWidget(layout=go.Layout(
            height=260, margin=dict(t=48, b=48, l=60, r=20),
            xaxis=dict(title='Cumulative measurement step', gridcolor='#e0e0e0'),
            yaxis=dict(title='Score', gridcolor='#e0e0e0'),
            plot_bgcolor='white', paper_bgcolor='white',
            font=dict(color='#333333', size=11)))
        self._score_fig.add_trace(go.Scatter(
            x=[], y=[], mode='lines+markers', connectgaps=False,
            line=dict(color='#1d4ed8', width=2),
            marker=dict(size=5, color='#1d4ed8')))
        self._score_fig.data[0].on_click(self._on_progress_point)
        self._point_detail = widgets.HTML()
        self._acceptance_result = widgets.HTML()
        self._dac_summary = widgets.HTML(layout=widgets.Layout(width='100%', min_width='0', overflow='auto'))

        self.shim_progress = widgets.IntProgress(
            value=0, min=0, max=100, description='Progress:',
            style={'description_width': '70px', 'bar_color': '#3fb950'},
            layout=widgets.Layout(width='360px', height='24px'))

        return widgets.VBox([header, self._score_fig, self._point_detail, self.shim_progress,
                             self._acceptance_result, self._dac_summary],
                            layout=widgets.Layout(border='1px solid #30363d',
                                                  padding='8px'))

    # ── run logic ──────────────────────────────────────────────────────────────
    def _on_run_shim(self, _):
        with self._dac_lock:
            if self._shim_thread is not None:
                return
            strategy = self._strategies[self.strategy_choice.value]
            try:
                params = strategy.parse_parameters(self.parameter_prompt.value)
                multiplier = float(self.pll_multi.value)
                if not math.isfinite(multiplier) or multiplier <= 0:
                    raise ValueError('pll_multi must be finite and positive.')
            except BaseException as exc:
                self._show_error(f'Parameter error: {exc}')
                return
            metric_label = strategy.metric_label
            if strategy.selectable_metric:
                params['objective_metric'] = self.metric_choice.value
                metric_label = FID_METRICS[self.metric_choice.value][1]

            try:
                lease = reserve_task('Auto-Shim', 32 * MIB)
            except (RuntimeError, MemoryError) as exc:
                self._show_error(exc)
                return

            try:
                self._active_params = copy.deepcopy(params)
                self._snr_locks.clear()
                self._active_params.update(pll_multi=multiplier,
                    frequency_calibration=self._frequency_supported and self.frequency_calibration.value)
                self._frequency_run_id += 1
                self._frequency_evaluation_count = 0
                self.frequency_history.clear()
                self._frequency_report = None
                self._render_frequency_report()
                if self._frequency_supported and not self.frequency_calibration.value:
                    self.frequency_result.value = 'Frequency calibration is off; actual IF is not controlled.'
                self._stop_flag.clear()
                self._stop_message = ''
                self.last_score = None
                self._final_applied_dac = None
                self._dac_summary_state = 'Running: current DAC'
                self._update_dac_summary()
                self._clear_progress_plot()
                self.shim_progress.value = 0
                self.run_shim_btn.disabled = True
                self.strategy_choice.disabled = True
                self.metric_choice.disabled = True
                self.strategy_upload.disabled = True
                self.parameter_prompt.disabled = True
                self.pll_multi.disabled = True
                self.frequency_calibration.disabled = True
                self.load_calibration_fid_btn.disabled = True
                self.stop_shim_btn.disabled = False
                for slider in self._dac_sliders.values():
                    slider.disabled = True
                self.shim_status.value = '<span style="color:#d29922">Running…</span>'
                self._shim_thread = threading.Thread(
                    target=self._reserved_worker, daemon=True,
                    args=(lease, strategy, params, metric_label))
                self._shim_thread.start()
            except Exception as exc:
                lease.release()
                self._shim_thread = None
                self._active_params = None
                self.pll_multi.disabled = not self._frequency_supported
                self.frequency_calibration.disabled = not self._frequency_supported
                self.load_calibration_fid_btn.disabled = not self._frequency_supported or self._load_fid_callback is None
                for control in (self.run_shim_btn, self.strategy_choice, self.metric_choice,
                                self.strategy_upload, self.parameter_prompt, *self._dac_sliders.values()):
                    control.disabled = False
                self.stop_shim_btn.disabled = True
                self._show_error(exc)
                self._dac_summary_state = 'Failed to start: current software DAC state'
                self._update_dac_summary()

    def _reserved_worker(self, lease, strategy, params, metric_label):
        with lease:
            self._shim_worker(strategy, params, metric_label)

    def _on_stop_shim(self, _):
        self._stop_flag.set()
        with self._dac_lock:
            if self._shim_thread is not None:
                self._stop_message = 'Stopped. Shim DAC values held.'
                self.shim_status.value = self._stop_message
                self._final_applied_dac = None
                self._dac_summary_state = 'Stopped: current DAC held; best setting not inferred'
                self._update_dac_summary()
            self.stop_shim_btn.disabled = True

    def _shim_worker(self, strategy, params, metric_label):
        history = []
        measurements = []
        self._best_measurement = None
        self.apply_best_btn.disabled = True
        metric = params.get('objective_metric', self.metric_choice.value)

        def channel_locked(channel, value, reason):
            with self._dac_lock:
                self._snr_locks[channel] = value
                LOG.warning('Ch %s SNR lock: restored DAC=%s; %s', channel, value, reason)
                self._update_dac_summary()

        def set_dac(ch, val):
            with self._dac_lock:
                ctx.check_stop()
                if self._current_dac[ch] != val:
                    self._write_dac(ch, val)

        def progress(step, total, score):
            with self._dac_lock:
                ctx.check_stop()
                if not measurements:
                    if len(history) >= 10000:
                        raise RuntimeError('10,000-step resource limit reached. Current DACs held.')
                    history.append((step, score))
                    self._update_score_plot(history)
                self.shim_progress.value = round((ctx.round_index - 1 + step / total) / ctx.round_count * 100)
                position = (f'{len(measurements)} measurements · phase progress {step}/{total}'
                            if measurements else f'Step {step}/{total}')
                if ctx.round_count > 1:
                    position = f'Round {ctx.round_index}/{ctx.round_count} · {position}'
                label = f'Phase result {metric_label}' if measurements else metric_label
                self.shim_status.value = (
                    f'<span style="color:#d29922">{position} '
                    f'— {escape(label)}: {score:.4g}</span>')

        def measurement(score, channels, dacs):
            with self._dac_lock:
                ctx.check_stop()
                if len(measurements) >= 10000:
                    raise RuntimeError('10,000-measurement resource limit reached. Current DACs held.')
                measurements.append((score, channels, dacs, ctx.round_index))
                if strategy.selectable_metric and score is not None and math.isfinite(score) and score > 0:
                    previous = self._best_measurement
                    better = (previous is None or
                              (score < previous['score'] if metric == 'fwhm' else score > previous['score']))
                    if better:
                        self._best_measurement = dict(score=float(score), dacs=copy.deepcopy(dacs),
                            metric=metric, label=metric_label, step=len(measurements), round=ctx.round_index)
                self._update_measurement_plot(measurements, metric_label)
                if ctx.round_count > 1:
                    self.shim_status.value = (f'Round {ctx.round_index}/{ctx.round_count} · '
                                              f'{len(measurements)} measurements')

        ctx = ShimContext(
            self._stop_flag, self._current_dac.copy, set_dac,
            self._run_experiment, self._run_fid, progress,
            measurement=measurement, tr_ms=params['tr_ms'], channel_lock=channel_locked)
        ctx.configure_snr(params)
        error = None
        result = None
        acceptance = None
        try:
            LOG.info('Running %s with parameters %s', strategy.name, params)
            if strategy.selectable_metric:
                reference, before = self._measure_acceptance(
                    ctx, params, 'Before', params.get('peak_hz', 0))
            result = strategy.run(ctx, params)
            if result is not None:
                result = float(result)
                if not math.isfinite(result):
                    raise ValueError('Strategy result must be a finite score or None.')
            if strategy.selectable_metric:
                _, after = self._measure_acceptance(ctx, params, 'After', reference)
                acceptance = (before, after)
        except ShimStopped:
            pass
        except BaseException as exc:
            error = exc
        finally:
            ctx._close()
            with self._dac_lock:
                if self._stop_flag.is_set():
                    LOG.info('%s interrupted. Current DAC=%s', strategy.name, self._current_dac)
                    if not self._stop_message:
                        self.shim_status.value = 'Stopped. Shim DAC values held.'
                elif error is not None:
                    LOG.error('%s failed: %s', strategy.name, error)
                    self._show_error(error)
                    self._final_applied_dac = None
                    self._dac_summary_state = 'Failed: last successful software commands'
                else:
                    self._final_applied_dac = self._current_dac.copy()
                    self._dac_summary_state = 'Final applied DAC (software commanded; no hardware readback)'
                    self.last_score = result
                    if acceptance is not None:
                        self._show_acceptance(*acceptance)
                    LOG.info('%s completed. %s=%s, DAC=%s',
                             strategy.name, metric_label, result, self._current_dac)
                    self.shim_progress.value = 100
                    label = f'Final {metric_label}' if measurements else metric_label
                    score_text = (f' {escape(label)}: {result:.4g}'
                                  if result is not None else '')
                    rounds_text = (f' · {ctx.round_index}/{ctx.round_count} rounds' if ctx.round_count > 1 else '')
                    if (ctx.round_index < ctx.round_count and params.get('objective_metric', 't2star') == 't2star'
                            and params.get('target_ms', 0) and result is not None and result >= params['target_ms']):
                        rounds_text += ' · target reached'
                    locks_text = (f' · SNR locked channels: {", ".join(map(str, sorted(self._snr_locks)))}'
                                  if self._snr_locks else '')
                    self.shim_status.value = f'✔ {escape(strategy.name)} complete{rounds_text}.{score_text}{locks_text}'
                self._update_dac_summary()
                self._shim_thread = None
                self.apply_best_btn.disabled = self._best_measurement is None
                if self._best_measurement is not None:
                    best = self._best_measurement
                    self.apply_best_btn.tooltip = (
                        f'Apply all 8 DACs from round {best["round"]}, step {best["step"]}: '
                        f'{best["label"]} = {best["score"]:.4g}. No new acquisition.')
                self._active_params = None
                self.pll_multi.disabled = not self._frequency_supported
                self.frequency_calibration.disabled = not self._frequency_supported
                self.load_calibration_fid_btn.disabled = not self._frequency_supported or self._load_fid_callback is None
                if self.frequency_history:
                    outcome = ('Stopped: last frequency commands and IF status' if self._stop_flag.is_set() else
                               'Failed: last frequency commands and IF status' if error is not None else
                               'Final frequency calibration')
                    self._render_frequency_report(outcome)
                self.run_shim_btn.disabled = False
                self.stop_shim_btn.disabled = True
                self.strategy_choice.disabled = False
                self.metric_choice.disabled = False
                self.strategy_upload.disabled = False
                self.parameter_prompt.disabled = False
                for slider in self._dac_sliders.values():
                    slider.disabled = False

    def _measure_acceptance(self, ctx, params, stage, reference):
        from .shim_frequency import FrequencyCalibrationError
        from .fid_metrics import LowSnrError
        with self._dac_lock:
            ctx.check_stop()
            self.shim_status.value = f'{stage} optimization · acquiring reference FID…'
        values = {}
        start = params.get('start_us', 100)
        try:
            ctx.wait(params.get('settle_s', 0))
            ch0, _, fs = ctx.acquire_fid(averages=params.get('averages', 1))
        except ShimStopped:
            raise
        except (FrequencyCalibrationError, LowSnrError, ValueError):
            raise
        except Exception as exc:
            LOG.warning('%s optimization acceptance acquisition unavailable: %s', stage, exc)
            return reference, values
        try:
            peak, widths = measure_lineshape(ch0, fs, start, reference, params.get('peak_span_hz', 5000))
            values.update(widths)
            if stage == 'Before':
                reference = peak
        except ValueError as exc:
            LOG.info('%s optimization linewidths unresolved: %s', stage, exc)
        try:
            values['t2star'] = measure_t2star_ms(ch0, fs, start)
        except ValueError as exc:
            LOG.info('%s optimization T2* unresolved: %s', stage, exc)
        LOG.info('%s optimization acceptance DAC=%s, %s', stage, ctx.read_dac(),
                 ', '.join(f'{label}={values.get(key)}' for key, label in ACCEPTANCE_METRICS))
        return reference, values

    def _show_acceptance(self, before, after):
        def display_value(value):
            return 'Unresolved' if value is None else f'{value:.4g}'

        rows = ''.join(
            f'<tr><th scope="row">{label}</th><td>{display_value(before.get(key))}</td>'
            f'<td>{display_value(after.get(key))}</td></tr>'
            for key, label in ACCEPTANCE_METRICS)
        self._acceptance_result.value = (
            '<b>Before / After Optimization</b>'
            '<table><thead><tr><th>Metric</th><th>Before</th><th>After</th></tr></thead>'
            f'<tbody>{rows}</tbody></table>')

    def _update_score_plot(self, history):
        with self._score_fig.batch_update():
            self._score_fig.data[0].x = [step for step, _ in history]
            self._score_fig.data[0].y = [score for _, score in history]

    def _clear_progress_plot(self):
        self._best_measurement = None
        self.apply_best_btn.disabled = True
        self.apply_best_btn.tooltip = 'Apply the best recorded full 8-channel DAC setting from the latest run, across all rounds.'
        with self._score_fig.batch_update():
            self._update_score_plot([])
            self._score_fig.data[0].text = ()
            self._score_fig.data[0].hovertemplate = None
            self._score_fig.layout.xaxis.update(title='Search step', autorange=True,
                                                range=None, dtick=None)
            self._score_fig.layout.shapes = ()
            self._score_fig.layout.annotations = ()
        self._point_detail.value = ''
        self._acceptance_result.value = ''

    def _on_progress_point(self, trace, points, _state):
        if trace.text and points.point_inds:
            self._point_detail.value = trace.text[points.point_inds[0]]

    def _update_measurement_plot(self, history, metric_label):
        groups = []
        details = []
        multiple_rounds = any(len(item) > 3 and item[3] > 1 for item in history)
        for step, item in enumerate(history, 1):
            score, channels, dacs = item[:3]
            round_index = item[3] if len(item) > 3 else 1
            if not groups or groups[-1][2:] != [channels, round_index]:
                groups.append([step, step, channels, round_index])
            else:
                groups[-1][1] = step
            values = [f'Ch {ch} ({name}) = {dacs[ch]}'
                      for ch, name in SHIM_CHANNEL_NAMES.items()]
            dac_text = '<br>'.join((' · '.join(values[:4]), ' · '.join(values[4:])))
            active = ', '.join(str(ch) for ch in channels)
            value = f'{score:.4g}' if score is not None else 'unresolved'
            round_text = f' · Round {round_index}' if multiple_rounds else ''
            details.append(f'<b>Step {step}</b>{round_text} · {escape(metric_label)}: {value} · Ch {active}'
                           f'<br>{dac_text}')

        shapes = []
        annotations = []
        for start, end, channels, round_index in groups:
            if start > 1:
                shapes.append(dict(type='line', x0=start - 0.5, x1=start - 0.5,
                                   y0=0, y1=1, yref='paper',
                                   line=dict(color='#64748b', dash='dash', width=1)))
            label = ', '.join(map(str, channels))
            steps = str(start) if start == end else f'{start}–{end}'
            round_text = f'R{round_index} · ' if multiple_rounds else ''
            annotations.append(dict(x=(start + end) / 2, y=1, yref='paper',
                                    yanchor='bottom', yshift=4, showarrow=False,
                                    text=f'{round_text}Ch {label}<br>Step {steps}'))
        with self._score_fig.batch_update():
            trace = self._score_fig.data[0]
            trace.x = list(range(1, len(history) + 1))
            trace.y = [item[0] for item in history]
            trace.text = details
            trace.hovertemplate = '%{text}<extra></extra>'
            self._score_fig.layout.xaxis.update(
                title='Cumulative measurement step', autorange=False,
                range=[0.5, len(history) + 0.5], tick0=1, dtick=max(1, math.ceil(len(history) / 12)))
            self._score_fig.layout.shapes = shapes
            self._score_fig.layout.annotations = annotations
