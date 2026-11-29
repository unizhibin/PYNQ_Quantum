# ----------------------------------------------------------------------------------
# -- src_v3_5.gui_plot_panel
# --   Plot panel — two Plotly FigureWidgets (time domain + FFT / T2) with
# --   helper methods to update traces from numpy arrays.  Uses a generous
# --   display-point limit to keep large acquisitions responsive.
# ----------------------------------------------------------------------------------

import ipywidgets as widgets
import plotly.graph_objects as go
import numpy as np

# Display geometry (kept local so the panel has no external constant deps).
SCREEN_W = 1920
SCREEN_H = 1080
SCREEN_POINTS = 8000  # max points rendered per trace
MAX_TIME_POINTS = 100000  # cap browser serialization and rendered-trace memory


class PlotPanel:
    """Owns the time-domain and FFT/T2 figures and their update helpers."""

    def __init__(self):
        self.time_display_points = SCREEN_POINTS
        self._build()

    # ── public API ────────────────────────────────────────────────────────────
    @property
    def widget(self) -> widgets.HBox:
        return self._root

    @property
    def fig_time(self) -> go.FigureWidget:
        return self._fig_time

    @property
    def fig_fft(self) -> go.FigureWidget:
        return self._fig_fft

    # ── build ─────────────────────────────────────────────────────────────────
    def _build(self):
        self._fig_time = self._make_time_fig()
        self._fig_fft = self._make_fft_fig()
        for fig in (self._fig_time, self._fig_fft):
            fig.layout.width = None
            fig.layout.height = 300
            fig.add_class('nmr-console-figure')
            fig._config = {**fig._config, 'responsive': True, 'displaylogo': False}
        self._root = widgets.HBox(
            [widgets.Box([self._fig_time], layout=widgets.Layout(width='62%', min_width='0')),
             widgets.Box([self._fig_fft], layout=widgets.Layout(width='38%', min_width='0'))],
            layout=widgets.Layout(width='100%'),
        )

    def _make_time_fig(self) -> go.FigureWidget:
        fig = go.FigureWidget(layout=go.Layout(
            height=round(0.324 * SCREEN_H),
            width=round(0.45 * SCREEN_W),
            margin=dict(t=24, b=40, l=60, r=10),
            xaxis=dict(title='Time (µs)', gridcolor='#e0e0e0', linecolor='#aaaaaa'),
            yaxis=dict(title='Voltage (mV)', gridcolor='#e0e0e0', linecolor='#aaaaaa'),
            showlegend=True,
            hovermode='closest',
            hoverdistance=30,
            hoverlabel=dict(bgcolor='white', font=dict(color='#222222')),
            legend=dict(yanchor='top', y=0.99, xanchor='left', x=0.01),
            plot_bgcolor='white', paper_bgcolor='white',
            font=dict(color='#333333', size=11),
        ))
        fig.add_trace(go.Scattergl(
            x=[], y=[], customdata=[], name='Ch 0', mode='lines',
            line=dict(color='#1d4ed8', width=1),
            hovertemplate=(
                '<b>Ch 0</b><br>Sample %{customdata:,d}'
                '<br>Time %{x:.3f} µs<br>Voltage %{y:.6g} mV<extra></extra>'
            ),
        ))
        fig.add_trace(go.Scattergl(
            x=[], y=[], customdata=[], name='Ch 1', mode='lines',
            line=dict(color='#15803d', width=1),
            hovertemplate=(
                '<b>Ch 1</b><br>Sample %{customdata:,d}'
                '<br>Time %{x:.3f} µs<br>Voltage %{y:.6g} mV<extra></extra>'
            ),
        ))
        return fig

    def _make_fft_fig(self) -> go.FigureWidget:
        fig = go.FigureWidget(layout=go.Layout(
            height=round(0.324 * SCREEN_H),
            width=round(0.28 * SCREEN_W),
            margin=dict(t=24, b=40, l=60, r=10),
            xaxis=dict(title='Frequency (Hz)', gridcolor='#e0e0e0', linecolor='#aaaaaa'),
            yaxis=dict(title='Amplitude (a.u.)', gridcolor='#e0e0e0', linecolor='#aaaaaa'),
            showlegend=True,
            hovermode='closest',
            hoverdistance=30,
            hoverlabel=dict(bgcolor='white', font=dict(color='#222222')),
            plot_bgcolor='white', paper_bgcolor='white',
            font=dict(color='#333333', size=11),
        ))
        fig.add_trace(go.Scattergl(
            x=[], y=[], name='FFT', mode='lines',
            line=dict(color='#dc2626', width=1),
            hovertemplate=(
                '<b>FFT</b><br>Frequency %{x:.6g} Hz'
                '<br>Amplitude %{y:.6g}<extra></extra>'
            ),
        ))
        fig.add_trace(go.Scattergl(x=[], y=[], name='T2 data',
                                   mode='lines', line=dict(color='#15803d', width=1),
                                   hovertemplate='Time %{x:.6g}<br>Amplitude %{y:.6g}<extra></extra>',
                                   visible=False))
        fig.add_trace(go.Scattergl(x=[], y=[], name='T2 fit',
                                   mode='lines', line=dict(color='#b45309', width=2, dash='dash'),
                                   hovertemplate='Time %{x:.6g}<br>Fit %{y:.6g}<extra></extra>',
                                   visible=False))
        fig.add_annotation(x=0, y=0, text='T₂ = -', showarrow=False,
                           font=dict(size=14, color='#b45309'), visible=False)
        return fig

    # ── update helpers ────────────────────────────────────────────────────────
    def update_time(self, time_us, ch0_mv, ch1_mv):
        n = len(time_us)
        limit = max(2, min(MAX_TIME_POINTS, int(self.time_display_points)))
        if n > limit:
            idx = np.linspace(0, n - 1, limit, dtype=int)
            t, y0, y1 = time_us[idx], ch0_mv[idx], ch1_mv[idx]
        else:
            idx = np.arange(n, dtype=int)
            t, y0, y1 = time_us, ch0_mv, ch1_mv
        with self._fig_time.batch_update():
            self._fig_time.data[0].x = np.asarray(t).tolist()
            self._fig_time.data[0].y = np.asarray(y0).tolist()
            self._fig_time.data[0].customdata = idx.tolist()
            self._fig_time.data[1].x = np.asarray(t).tolist()
            self._fig_time.data[1].y = np.asarray(y1).tolist()
            self._fig_time.data[1].customdata = idx.tolist()

    def update_fft(self, freqs, amplitudes):
        freqs, amplitudes = np.asarray(freqs), np.asarray(amplitudes)
        if len(amplitudes) > SCREEN_POINTS:
            # Keep each bin's largest peak instead of skipping narrow resonances.
            edges = np.linspace(0, len(amplitudes), SCREEN_POINTS + 1, dtype=int)
            idx = np.array([lo + np.argmax(np.abs(amplitudes[lo:hi]))
                            for lo, hi in zip(edges[:-1], edges[1:])])
            freqs, amplitudes = freqs[idx], amplitudes[idx]
        with self._fig_fft.batch_update():
            self._fig_fft.data[0].x = np.asarray(freqs).tolist()
            self._fig_fft.data[0].y = np.asarray(amplitudes).tolist()
            self._fig_fft.data[0].visible = True

    def clear_fft(self):
        with self._fig_fft.batch_update():
            self._fig_fft.data[0].x = []
            self._fig_fft.data[0].y = []
            self._fig_fft.data[0].visible = False

    def update_t2(self, t_axis, envelope, fit_curve=None, t2_value=None):
        idx = np.linspace(0, len(t_axis) - 1, min(len(t_axis), SCREEN_POINTS), dtype=int)
        with self._fig_fft.batch_update():
            self._fig_fft.data[1].x = np.asarray(t_axis)[idx]
            self._fig_fft.data[1].y = np.asarray(envelope)[idx]
            self._fig_fft.data[1].visible = True
            self._fig_fft.data[2].visible = fit_curve is not None
            self._fig_fft.data[2].x = []
            self._fig_fft.data[2].y = []
            self._fig_fft.layout.annotations[0].visible = t2_value is not None
            if fit_curve is not None:
                self._fig_fft.data[2].x = np.asarray(t_axis)[idx]
                self._fig_fft.data[2].y = np.asarray(fit_curve)[idx]
                self._fig_fft.data[2].visible = True
            if t2_value is not None:
                self._fig_fft.layout.annotations[0].text = f'T₂ = {t2_value:.2f} ms'
                self._fig_fft.layout.annotations[0].visible = True

    def clear_data(self):
        for fig in (self._fig_time, self._fig_fft):
            with fig.batch_update():
                for trace in fig.data:
                    trace.x = []
                    trace.y = []
                    trace.customdata = []
        self._fig_fft.layout.annotations[0].visible = False
