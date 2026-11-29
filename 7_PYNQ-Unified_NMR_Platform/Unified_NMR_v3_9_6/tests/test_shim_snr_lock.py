"""Low-SNR channel recovery with real FID scoring; no FPGA access."""
from pathlib import Path
import sys
import threading

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src_v3_9 import fid_metrics, shim_frequency
from src_v3_9.shim_strategy import ShimContext, ShimStopped, Strategy, load_strategy
from src_v3_9.shim_strategies import golden_section, nelder_mead, bounded_bayesian
from test_shim_frequency import fid_sequence


MODULES = [golden_section, nelder_mead, bounded_bayesian]


class Experiment:
    def __init__(self, *, calibrated=False, stop_on_failure=False, recovery_fails=False):
        self.dac = dict.fromkeys(range(8), 0)
        self.writes, self.scans, self.locks, self.frequency_reports = [], [], [], []
        self.event = threading.Event()
        self.calibrated = calibrated
        self.stop_on_failure = stop_on_failure
        self.recovery_fails = recovery_fails
        self.failed_once = False
        self.time = np.arange(20000)/1e6
        self.sequence = fid_sequence(8)
        self.ctx = ShimContext(self.event, self.dac.copy, self.write, None, self.acquire,
            lambda *args: None, tr_ms=0, channel_lock=self.lock)

    def write(self, channel, value):
        if self.dac[channel] != value:
            self.dac[channel] = value
            self.writes.append((channel, value))

    def lock(self, channel, value, reason):
        self.locks.append((channel, value, reason))

    def signal(self, sequence=None):
        self.scans.append(self.dac.copy())
        if self.dac[0] >= 600 or (self.failed_once and self.recovery_fails):
            self.failed_once = True
            if self.stop_on_failure:
                self.event.set()
            values = np.zeros(len(self.time))
        else:
            t2 = (.010 if self.dac[0] == 0 else .004) + self.dac[1]*1e-6
            carrier = 100000
            if sequence is not None:
                lo = sequence['SectionConfig']['FID']['frequency_ch1']*8*1e6
                carrier = 10e6 + self.dac[0]*.5 + self.dac[1]*.1-lo
            values = np.exp(-self.time/t2)*np.cos(2*np.pi*carrier*self.time+.3)
            values += np.random.default_rng(42).normal(0, .0002, len(values))
        return values, values.copy(), 1e6

    def acquire(self, averages, stop, *, tr_ms=0):
        if not self.calibrated:
            return self.signal()
        data, adjusted, report = shim_frequency.calibrate_fid(self.signal, self.sequence,
            pll_multi=8, tr_ms=0, stop_event=stop,
            snr_threshold=8, noise_range_hz=[150000, None])
        self.sequence = adjusted
        self.frequency_reports.append((self.dac.copy(), report))
        return data


def settings(module=golden_section, **updates):
    strategy = Strategy.from_module(module)
    params = strategy.parse_parameters('channels = [0, 1]\nsearch_range = [(0, 1000), (0, 1000)]\n'
        'rounds = 3\nmax_iter = 2\ntr_ms = 0\nsettle_s = 0')
    params.update(updates)
    return strategy, params


@pytest.mark.parametrize('module', MODULES)
def test_prompt_defaults_and_uploaded_strategy_match(module):
    for strategy in [Strategy.from_module(module), load_strategy(Path(module.__file__).name, Path(module.__file__).read_bytes())]:
        prompt = strategy.default_prompt()
        assert 'snr_threshold = 8.0' in prompt
        assert 'noise_range_hz = [150000.0, null]' in prompt
        result = strategy.parse_parameters('snr_threshold = 12\nnoise_range_hz = [200000, 300000]')
        assert result['snr_threshold'] == 12
        assert result['noise_range_hz'] == [200000, 300000]


@pytest.mark.parametrize('prompt', ['snr_threshold = 0', 'snr_threshold = -1', 'snr_threshold = true',
    'noise_range_hz = [200000, 100000]', 'noise_range_hz = [-1, null]',
    'noise_range_hz = [true, 500000]', 'noise_range_hz = [150000]', 'noise_range_hz = [0, "Nyquist"]'])
def test_invalid_prompt_is_rejected(prompt):
    with pytest.raises(ValueError):
        Strategy.from_module(golden_section).parse_parameters(prompt)


def test_explicit_noise_interval_and_threshold_are_shared():
    experiment = Experiment()
    values, _, fs = experiment.signal()
    f, spectrum = fid_metrics.fid_spectrum(values, fs)
    toolbox = fid_metrics.estimate_fwhm(f, spectrum, noise_range_hz=[200000, 300000])
    _, report = shim_frequency._estimate_if((values, values, fs), 100, 100000, 50, None,
        snr_threshold=10, noise_range_hz=[200000, 300000])
    assert report['snr'] == toolbox['snr']
    assert 200000 <= report['background_min_hz'] <= report['background_max_hz'] <= 300000
    with pytest.raises(shim_frequency.LowSnrCalibrationError) as error:
        shim_frequency.calibrate_fid(lambda _: (values, values, fs), fid_sequence(8), pll_multi=8,
            tr_ms=0, snr_threshold=toolbox['snr']+1, noise_range_hz=[200000, 300000])
    assert isinstance(error.value, fid_metrics.LowSnrError)
    assert error.value.report['snr'] == toolbox['snr']


@pytest.mark.parametrize('band', [[500001, None], [200000, 600000], [200000, 200001], [99000, 101000]])
def test_invalid_or_peak_contaminated_band_has_no_silent_fallback(band):
    experiment = Experiment()
    with pytest.raises(ValueError) as error:
        fid_metrics.evaluate_fid_snr(experiment.signal()[0], 1e6, noise_range_hz=band)
    assert not isinstance(error.value, fid_metrics.LowSnrError)


@pytest.mark.parametrize('calibrated', [False, True])
def test_golden_restores_last_good_not_best_and_locks_across_rounds(calibrated):
    experiment = Experiment(calibrated=calibrated)
    strategy, params = settings()
    result = strategy.run(experiment.ctx, params)
    # Initial DAC 0 has a better T2* than 382, but 382 is the LAST good SNR.
    assert experiment.dac[0] == 382
    assert experiment.ctx.locked_channels == {0: 382}
    assert experiment.writes[:3] == [(0, 382), (0, 618), (0, 382)]
    assert all(channel != 0 for channel, _ in experiment.writes[3:])
    assert experiment.ctx.round_index == 3
    assert any(channel == 1 for channel, _ in experiment.writes)
    assert result > 0 and len(experiment.locks) == 1
    if calibrated:
        restored = [r for dac, r in experiment.frequency_reports if dac[0] == 382]
        assert len(restored) >= 2
        assert all(abs(r['measured_if_hz']-100000) <= 50 for r in restored)


def test_all_channels_locked_skip_remaining_rounds():
    experiment = Experiment()
    strategy, params = settings(channels=[0], search_range=[(0, 1000)])
    strategy.run(experiment.ctx, params)
    assert experiment.ctx.round_index == 1
    assert experiment.writes == [(0, 382), (0, 618), (0, 382)]


def test_low_snr_baseline_does_not_guess_rollback_or_continue():
    experiment = Experiment()
    experiment.dac[0] = 700
    strategy, params = settings()
    with pytest.raises(fid_metrics.LowSnrError):
        strategy.run(experiment.ctx, params)
    assert experiment.writes == [] and experiment.locks == []


def test_recovery_failure_stops_before_next_channel():
    experiment = Experiment(recovery_fails=True)
    strategy, params = settings()
    with pytest.raises(fid_metrics.LowSnrError):
        strategy.run(experiment.ctx, params)
    assert experiment.writes == [(0, 382), (0, 618), (0, 382)]
    assert experiment.dac[1] == 0


def test_out_of_range_baseline_is_verified_before_clipping():
    from src_v3_9.shim_algorithms import auto_cali_golden
    values = {0: 1500, 1: 1700}
    writes, reads, locks = [], [], {}
    def write(channel, value):
        if values[channel] != value:
            values[channel] = value
            writes.append((channel, value))
    def measure(channels):
        reads.append(values.copy())
        if values[0] != 1500 or values[1] != 1700:
            raise fid_metrics.LowSnrError('SNR 1 < 8')
        return 10.
    result = auto_cali_golden(measure, write, [0, 1], values.copy(), [(0, 1000)]*2,
        1, 0, lambda: None, lambda *args: None, locked_channels=locks)
    assert reads[0] == {0: 1500, 1: 1700}
    assert values == {0: 1500, 1: 1700} and locks == values
    assert writes == [(0, 1000), (0, 1500), (1, 1000), (1, 1700)]
    assert result == 10


def test_hardware_error_never_triggers_channel_lock():
    experiment = Experiment()
    def acquire(averages, stop, *, tr_ms=0):
        if experiment.dac[0] != 0:
            raise RuntimeError('DMA fault')
        return experiment.signal()
    experiment.ctx._acquire_fid = acquire
    strategy, params = settings()
    with pytest.raises(RuntimeError, match='DMA fault'):
        strategy.run(experiment.ctx, params)
    assert experiment.writes == [(0, 382)] and experiment.locks == []


@pytest.mark.parametrize('calibrated', [False, True])
def test_manual_stop_wins_over_low_snr_rollback(calibrated):
    experiment = Experiment(calibrated=calibrated, stop_on_failure=True)
    strategy, params = settings()
    with pytest.raises(ShimStopped):
        strategy.run(experiment.ctx, params)
    assert experiment.writes == [(0, 382), (0, 618)]
    assert experiment.dac[0] == 618 and experiment.locks == []


@pytest.mark.parametrize('module', [nelder_mead, bounded_bayesian])
def test_joint_strategy_stops_on_low_snr_without_channel_lock(module):
    experiment = Experiment()
    original = experiment.signal
    def acquire(averages, stop, *, tr_ms=0):
        if any(experiment.dac.values()):
            raise fid_metrics.LowSnrError('FID SNR 1 < 8')
        return original()
    experiment.ctx._acquire_fid = acquire
    strategy, params = settings(module)
    with pytest.raises(fid_metrics.LowSnrError):
        strategy.run(experiment.ctx, params)
    assert experiment.ctx.round_index == 1
    assert experiment.ctx.locked_channels == {} and experiment.locks == []
    assert any(experiment.dac.values())  # No final-best/zero write on failure.


def test_failed_calibration_observes_tr_before_recovery():
    class Event:
        def __init__(self): self.waits = []
        def is_set(self): return False
        def wait(self, seconds): self.waits.append(seconds); return False
    event = Event()
    def acquire(*args, **kwargs):
        raise shim_frequency.LowSnrCalibrationError('SNR 1 < 8')
    ctx = ShimContext(event, lambda: dict.fromkeys(range(8), 0), lambda *args: None,
                      None, acquire, lambda *args: None, tr_ms=2000)
    with pytest.raises(fid_metrics.LowSnrError):
        ctx.acquire_fid()
    assert event.waits == [2.0]


def test_panel_displays_lock_and_next_run_clears_it():
    from src_v3_9.gui_shim_panel import ShimPanel
    from src_v3_9.runtime_resources import close_widget_tree
    experiment = Experiment()
    panel = ShimPanel(experiment.acquire, experiment.write)
    strategy, params = settings(rounds=2)
    try:
        panel._shim_worker(strategy, params, strategy.metric_label)
        assert panel._snr_locks == {0: 382}
        assert 'SNR locked at 382' in panel._dac_summary.value
        assert 'SNR locked channels: 0' in panel.shim_status.value
        panel.parameter_prompt.value = ('channels = [1]\nsearch_range = [(0, 1000)]\n'
                                         'rounds = 1\nmax_iter = 1\ntr_ms = 0\nsettle_s = 0')
        panel.run_shim_btn.click()
        worker = panel._shim_thread
        if worker is not None:
            worker.join(5)
            assert not worker.is_alive()
        assert panel._snr_locks == {} and 'SNR locked' not in panel._dac_summary.value
        panel.reset_dac_btn.click()
        assert panel._snr_locks == {}
        assert all(value == 0 for value in experiment.dac.values())
    finally:
        close_widget_tree(panel.widget)
