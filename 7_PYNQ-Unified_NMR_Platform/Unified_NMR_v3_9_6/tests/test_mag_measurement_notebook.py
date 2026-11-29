"""Execute migrated notebook tools with the real runner/driver and simulated I/O."""
import ast
from copy import deepcopy
import inspect
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

os.environ.setdefault('MPLBACKEND', 'Agg')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import nbformat
import numpy as np
import pytest
from src_v3_9 import core_api, fpga_mri, mag_measurement_tools as mag
from src_v3_9.experiment_control import ExperimentConfig
from src_v3_9.mri_overlay import AcquisitionCancelled
from test_pulsegen41 import FakeIP


def api_signatures():
    """Bind against actual app signatures without importing its GUI/overlay."""
    source = ast.parse((ROOT / 'src_v3_9/app.py').read_text(encoding='utf-8'))
    namespace = {}
    for node in source.body:
        if isinstance(node, ast.FunctionDef):
            function = deepcopy(node)
            function.decorator_list = []
            function.body = [ast.Pass()]
            function.returns = None
            for argument in ast.walk(function.args):
                if isinstance(argument, ast.arg):
                    argument.annotation = None
            module = ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[]))
            exec(compile(module, 'app signatures', 'exec'), namespace)
    return {name: inspect.signature(value) for name, value in namespace.items() if callable(value)}


class SimulatedGUI:
    def __init__(self, sequence, multiplier=8):
        self.sequence = deepcopy(sequence)
        self.multiplier = multiplier
        self.larmor_mhz = 10.001
        self.signatures = api_signatures()
        self.hw = SimpleNamespace(pulse_gen=FakeIP(), acquire=self.acquire)
        self.calls = []
        self.programs = []
        self.scans = 0
        self.quick_config_frequencies = None
        self.cancel_at = None
        self._seq_panel = SimpleNamespace(load_sequence_dict=self.load)
        self._shim_panel = SimpleNamespace(pll_multi=SimpleNamespace(value=multiplier))

    def require_initialized_overlay(self):
        return self.hw

    def update_quick_config_frequencies(self, sequence):
        self.signatures['update_quick_config_frequencies'].bind(sequence)
        tx = mag.first_tx(sequence)['frequency_ch0']
        rx = next(s['frequency_ch1'] for s in sequence['SectionConfig'].values() if s['section_type'] == 1)
        self.quick_config_frequencies = (tx, rx)

    def get_current_sequence(self, *, copy_sequence=True):
        self.signatures['get_current_sequence'].bind(copy_sequence=copy_sequence)
        return deepcopy(self.sequence) if copy_sequence else self.sequence

    def make_experiment_config(self, **kwargs):
        self.signatures['make_experiment_config'].bind(**kwargs)
        return ExperimentConfig.from_clock_div(100, **kwargs)

    def program_api_sequence(self, seq_dict=None):
        self.signatures['program_api_sequence'].bind(seq_dict)
        return core_api.program_pulse_generator(self.hw, seq_dict or self.sequence, '')

    def run_api_sequence(self, seq_dict=None, **kwargs):
        self.signatures['run_api_sequence'].bind(seq_dict, **kwargs)
        self.calls.append(kwargs['config'])
        return core_api.AdvancedExperimentRunner(self.hw, '').run_sequence(
            seq_dict or self.sequence, kwargs['config'], fallback_samples=20000,
            scan_callback=kwargs.get('scan_callback'), stop_flag=kwargs.get('stop_flag'))

    def acquire(self, sequence_obj, *, nr_rx, nr_samples, clock_div, stop_flag, timeout_s):
        sequence_obj.validate_programmed()
        if self.cancel_at == self.scans:
            raise AcquisitionCancelled('Simulated cancelled DMA')
        self.scans += 1
        sequence = self.programs[-1]
        lo = next(s for s in sequence['SectionConfig'].values() if s['section_type'] == 1)['frequency_ch1'] * self.multiplier
        tx = mag.first_tx(sequence)
        amplitude = np.sin(np.pi * tx['delay'] / 120) * np.exp(-((tx['frequency_ch0'] * self.multiplier - self.larmor_mhz) / 0.008) ** 2)
        time = np.arange(nr_samples) / (100e6 / clock_div)
        phase = 0.0
        if 'TOCSY_t1_evolution_00001.0us_update_per_scan' in sequence['SectionConfig']:
            phase = 2 * np.pi * 100 * sequence['SectionConfig']['TOCSY_t1_evolution_00001.0us_update_per_scan']['delay'] * 1e-6
        signal = amplitude * np.exp(-time / .003) * np.cos(2 * np.pi * (self.larmor_mhz - lo) * 1e6 * time + phase)
        noise = np.random.default_rng(self.scans).normal(0, 0.0003, signal.size)
        data = np.tile(signal + noise, nr_rx)
        return data, data * .7

    def load(self, sequence, *, source_label):
        self.sequence = fpga_mri.normalize_sequence(sequence)
        self.program_api_sequence(self.sequence)
        return 'Simulated sequence applied.'

    def release_idle_memory(self):
        pass


@pytest.fixture
def simulated(monkeypatch):
    from src_v3_9.gui_sequence_panel import build_fid_json
    source = build_fid_json(p90_us=60, t_dead_us=100, t_acq_us=20000,
                            f_tx_mhz=1.25, f_rx_mhz=1.2375)
    # Same zero-net-gradient preparation as Auto-Shim's Load gradient-free FID.
    for section in source['SectionConfig'].values():
        for axis in 'xyz':
            section[f'{axis}_gradient'] = section[f'{axis}_ref']
    source = fpga_mri.normalize_sequence(source)
    gui = SimulatedGUI(source)
    real_program = core_api.program_pulse_generator

    def program(hw, sequence, runtime_dir):
        programmed = real_program(hw, sequence, runtime_dir)
        gui.programs.append(deepcopy(sequence))
        return programmed

    monkeypatch.setattr(core_api, 'program_pulse_generator', program)
    monkeypatch.setattr(core_api, 'configure_tracing_and_dma', lambda *args: None)
    return gui


def notebook_cells():
    nb = nbformat.read(ROOT / 'LAUNCH_V3_9_MainGUI_MagMeasurement.ipynb', as_version=4)
    nbformat.validate(nb)
    return nb, {c.id: c.source for c in nb.cells if c.cell_type == 'code'}


def test_main_is_copied_and_all_cells_compile():
    nb, cells = notebook_cells()
    main = nbformat.read(ROOT / 'LAUNCH_V3_9_MainGUI.ipynb', as_version=4)
    assert nb.cells[:len(main.cells)] == main.cells
    for name, source in cells.items():
        compile(source, name, 'exec')
    assert all(not c.outputs and c.execution_count is None for c in nb.cells if c.cell_type == 'code')


@pytest.mark.parametrize('multiplier', [1, 2, 8])
def test_actual_rf_and_if_with_multiplier(simulated, multiplier):
    baseline = deepcopy(simulated.sequence)
    sequence = mag.set_tx_rx_frequency(baseline, 10.0, multiplier)
    for section in sequence['SectionConfig'].values():
        assert section['frequency_ch0'] * multiplier == pytest.approx(10.0)
        assert (section['frequency_ch0'] - section['frequency_ch1']) * multiplier == pytest.approx(0.1)
    assert baseline == simulated.sequence


def test_exact_averaging_and_restore_on_exception(simulated, monkeypatch):
    waits = []
    monkeypatch.setattr(mag, 'wait_recovery', lambda ms, stop: waits.append(ms))
    monkeypatch.setattr(core_api, 'sleep_for_tr', lambda config, stop: waits.append(config.tr_ms))
    with pytest.raises(RuntimeError, match='deliberate'):
        with mag.measurement_session(simulated, 17) as (sequence, stop):
            sequence = mag.set_tx_rx_frequency(sequence, 10.002, 8)
            result, a, b = mag.acquire_one(simulated, sequence, averages=4, recovery_ms=17, stop=stop)
            assert simulated.scans == 4
            assert result.context.scan_idx == 3
            assert np.array_equal(a, result.avg_ch0)
            assert np.array_equal(b, result.avg_ch1)
            raise RuntimeError('deliberate')
    assert waits == [17] * 5  # Before run, three between averages, after final scan.
    assert simulated.programs[-1] == simulated.sequence


def test_partial_average_rejected_and_restored(simulated):
    simulated.cancel_at = 1
    with pytest.raises(AcquisitionCancelled):
        with mag.measurement_session(simulated, 0) as (sequence, stop):
            mag.acquire_one(simulated, sequence, averages=3, recovery_ms=0, stop=stop)
    assert simulated.scans == 1
    assert simulated.programs[-1] == simulated.sequence


def test_fwhm_boundary_returns_unresolved():
    frequency = np.linspace(0, 500, 5001)
    amplitude = .01 + np.exp(-((frequency - 60) / 10) ** 2)
    result = mag.estimate_fwhm(frequency, amplitude)
    assert result['fwhm_hz'] is None
    assert result['peak_at_boundary'] and not result['usable']


def test_separate_rx_windows_and_trim_padding(simulated):
    sequence = deepcopy(simulated.sequence)
    rx = next(s for s in sequence['SectionConfig'].values() if s['section_type'] == 1)
    second = deepcopy(rx)
    second['section_id'] = sequence['ExpConfig']['nr_sections']
    second['delay'] = 1000
    sequence['SectionConfig']['ExtraRX'] = second
    sequence['ExpConfig']['nr_sections'] += 1
    tracing = core_api.TracingConfig(clock_div=100, nr_rx=2, nr_samples=20000)
    result = SimpleNamespace(context=SimpleNamespace(tracing=tracing))
    ch0 = np.r_[np.ones(20000), np.full(20000, 2)]
    ch1 = ch0 * 3
    signal, fs = mag.select_rx_window(result, ch0, ch1, sequence, channel=1, rx_index=1)
    assert len(signal) == 1000 and fs == 1e6
    assert np.all(signal == 6)
    with pytest.raises(ValueError, match='single-window'):
        mag.require_fid(sequence)


def test_all_migrated_measurement_cells(simulated, tmp_path, monkeypatch):
    _, cells = notebook_cells()
    namespace = {'gui': simulated}
    exec(cells['measurement-settings'], namespace)
    namespace.update(pll_multi=8, recovery_ms=0, averages=2, output_root=tmp_path)

    class Display:
        def update(self, value):
            pass

    namespace['display'] = lambda *args, **kwargs: Display()
    import matplotlib.pyplot as plt
    monkeypatch.setattr(plt, 'show', lambda: None)
    # All measurement cells run unchanged: real runner, real PulseGen compiler
    # and readback verification, real FFT and real frequency feedback.
    for name in ('inspect-fid', 'calibrate-larmor', 'apply-calibration', 'sweep-fid', 'nutation'):
        exec(cells[name], namespace)
        if name == 'calibrate-larmor':
            assert simulated.quick_config_frequencies == (
                namespace['calibration_report']['tx_field_mhz'], namespace['calibration_report']['rx_field_mhz'])
    assert namespace['calibration_report']['converged']
    assert namespace['calibration_report']['passes'] == 2
    assert abs(namespace['calibration_report']['actual_tx_hz'] - 10.001e6) < 50
    assert len(namespace['fid_sweep_rows']) == 21
    assert len(namespace['nutation_rows']) == 30
    assert namespace['best_fid'] is not None
    assert all(config.num_averages == 2 for config in simulated.calls)
    assert simulated.scans == 2 * len(simulated.calls)
    assert namespace['calibrated_path'].is_file()

    # Use the current TOCSY file as a multi-TX sequence for the echo API branch;
    # no claim of a physically refocused echo is made by this synthetic fixture.
    tocsy = json.loads((ROOT / 'src_v3_9/Sequences/ADVSEQ_04_2D_TOCSY_MLEV17_v2_delay_5us.txt').read_text())
    simulated.sequence = mag.set_tx_rx_frequency(tocsy, 10.001, 8)
    exec(cells['sweep-echo'], namespace)
    assert len(namespace['echo_sweep_rows']) == 21
    exec(cells['tocsy-acquisition'], namespace)
    folder = namespace['tocsy_folder']
    metadata = json.loads((folder / 'metadata.json').read_text())
    assert metadata['complete'] and metadata['completed_rows'] == 20
    matrix = np.load(folder / 'fid.npy')
    assert matrix.shape == (20, 20000)
    assert np.isfinite(matrix).all()
    assert not np.allclose(matrix[0], matrix[1])
    exec(cells['tocsy-preview'], namespace)
    assert simulated.programs[-1] == simulated.sequence
    assert not plt.get_fignums()
    exec(cells['release-measurements'], namespace)


def test_tocsy_interrupt_keeps_partial_file(simulated, tmp_path):
    _, cells = notebook_cells()
    namespace = {'gui': simulated}
    exec(cells['measurement-settings'], namespace)
    namespace.update(pll_multi=8, recovery_ms=0, averages=1, output_root=tmp_path)
    namespace['display'] = lambda *args, **kwargs: SimpleNamespace(update=lambda value: None)
    tocsy = json.loads((ROOT / 'src_v3_9/Sequences/ADVSEQ_04_2D_TOCSY_MLEV17_v2_delay_5us.txt').read_text())
    simulated.sequence = mag.set_tx_rx_frequency(tocsy, 10.001, 8)
    simulated.cancel_at = 2
    with pytest.raises(AcquisitionCancelled):
        exec(cells['tocsy-acquisition'], namespace)
    metadata = json.loads((namespace['tocsy_folder'] / 'metadata.json').read_text())
    assert not metadata['complete'] and metadata['completed_rows'] == 2
    assert simulated.programs[-1] == simulated.sequence
    with pytest.raises(RuntimeError, match='Only 2 rows'):
        exec(cells['tocsy-preview'], namespace)
