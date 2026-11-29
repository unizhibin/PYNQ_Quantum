"""Display limits must not change acquisition data or the FFT."""
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_sampling_display_points_redraw_without_hardware_or_fft(monkeypatch):
    from src_v3_9 import app
    from src_v3_9.gui_plot_panel import SCREEN_POINTS, MAX_TIME_POINTS

    state = app.gui_state_module.state
    control = app._hw_panel.time_display_points
    original = (state.ch0_raw, state.ch1_raw, state.clock_scale, control.value)
    ch0 = np.linspace(-1, 1, 12000)
    ch1 = -ch0
    try:
        assert control.value == SCREEN_POINTS == 8000
        monkeypatch.setattr(app.mri_overlay, 'get_overlay',
                            lambda: (_ for _ in ()).throw(AssertionError('Hardware access')))
        monkeypatch.setattr(app._plot_panel, 'update_fft',
                            lambda *args: (_ for _ in ()).throw(AssertionError('FFT refreshed')))
        state.ch0_raw, state.ch1_raw, state.clock_scale = ch0, ch1, 20
        before_samples = app._hw_panel.nr_samples.value
        for requested, expected in ((2500, 2500), (16000, 12000), (1, 2),
                                    (MAX_TIME_POINTS + 1, 12000)):
            control.value = requested
            for trace, signal in zip(app._plot_panel.fig_time.data, (ch0, ch1)):
                assert len(trace.x) == len(trace.y) == expected
                indices = np.asarray(trace.customdata, dtype=int)
                assert indices[0] == 0 and indices[-1] == len(ch0) - 1
                np.testing.assert_array_equal(trace.y, signal[indices])
                np.testing.assert_allclose(trace.x, indices * .2)
            assert state.ch0_raw is ch0 and state.ch1_raw is ch1
            assert app._hw_panel.nr_samples.value == before_samples
        assert control.value == MAX_TIME_POINTS
        state.ch0_raw = state.ch1_raw = None
        control.value = 3000  # Also usable before the first scan.
    finally:
        state.ch0_raw, state.ch1_raw, state.clock_scale, previous_limit = original
        control.value = previous_limit
        if state.ch0_raw is None:
            app._plot_panel.clear_data()
