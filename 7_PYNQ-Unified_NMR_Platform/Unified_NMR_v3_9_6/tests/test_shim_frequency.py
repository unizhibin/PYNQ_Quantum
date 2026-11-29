"""Frequency feedback with an independent real-ADC / multiplied-DDS model."""
from copy import deepcopy
from pathlib import Path
import sys
import threading

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src_v3_9 import shim_frequency as frequency
from src_v3_9.shim_strategy import ShimStopped


def fid_sequence(multi=1):
    sections = {}
    for i, (name, kind, delay) in enumerate((('Reset',2,20),('Excite',0,20),('FID',1,8192),('TR',2,100000))):
        sections[name] = dict(section_id=i, section_type=kind, delay=delay,
            mux=int(kind==1), phase_ch0=0, phase_ch1=0,
            frequency_ch0=10/multi, frequency_ch1=9.5/multi,
            rstn=int(i!=0), x_gradient=0, y_gradient=0, z_gradient=0,
            x_ref=0, y_ref=0, z_ref=0, trigger_mode=0)
    return dict(ExpConfig=dict(nr_sections=4, start_repeat_pointer=1, end_repeat_pointer=2,
                    cycle_repetition_number=1, experiment_repetition_number=1), SectionConfig=sections)


class PhysicalReceiver:
    def __init__(self, multi=1, shift=200, fs=1e6, noise=.0002, transient=False):
        self.multi, self.larmor, self.fs = multi, 10e6+shift, fs
        self.noise, self.transient = noise, transient
        self.sequences, self.data, self.amplitudes = [], [], []

    def __call__(self, sequence):
        self.sequences.append(deepcopy(sequence))
        rf, rx = sequence['SectionConfig']['Excite'], sequence['SectionConfig']['FID']
        tx_hz, lo_hz = rf['frequency_ch0']*self.multi*1e6, rx['frequency_ch1']*self.multi*1e6
        assert tx_hz > lo_hz
        amplitude = np.exp(-((tx_hz-self.larmor)/3000)**2)
        self.amplitudes.append(amplitude)
        t = np.arange(8192)/self.fs
        rng = np.random.default_rng(23+len(self.sequences))
        ch0 = amplitude*np.exp(-t/.004)*np.cos(2*np.pi*(self.larmor-lo_hz)*t+.3)
        ch0 += self.noise*rng.standard_normal(len(t))
        if self.transient:
            ch0[t<80e-6] += 1e7*np.cos(2*np.pi*117000*t[t<80e-6])
        result = (ch0, np.zeros_like(ch0), self.fs)
        self.data.append(result)
        return result


@pytest.mark.parametrize('multi', [1, 2, 4])
@pytest.mark.parametrize('shift', [-200, 200])
def test_physical_dds_alignment_and_two_pass_feedback(multi, shift):
    receiver = PhysicalReceiver(multi, shift)
    sequence = fid_sequence(multi)
    original = deepcopy(sequence)
    events = []
    data, adjusted, report = frequency.calibrate_fid(receiver, sequence, pll_multi=multi,
                                                   tr_ms=0, progress=events.append)
    assert sequence == original
    assert report['converged']
    assert report['passes'] == 2
    assert report['actual_tx_hz'] == pytest.approx(receiver.larmor, abs=1)
    assert report['measured_if_hz'] == pytest.approx(100000, abs=1)
    assert report['correction_hz'] == pytest.approx(shift, abs=1)
    assert receiver.amplitudes[-1] > receiver.amplitudes[0]
    assert data[0] is receiver.data[-1][0]
    assert adjusted == receiver.sequences[-1]
    for acquired in receiver.sequences:
        txs = {s['frequency_ch0'] for s in acquired['SectionConfig'].values()}
        rxs = {s['frequency_ch1'] for s in acquired['SectionConfig'].values()}
        assert len(txs) == len(rxs) == 1
        assert (next(iter(txs))-next(iter(rxs)))*multi*1e6 == pytest.approx(100000)
    assert events[0]['stage']=='acquiring' and events[-1]['stage']=='converged'


def test_initial_wrong_rx_is_aligned_even_when_no_feedback_is_needed():
    receiver = PhysicalReceiver(4, shift=0)
    _, seq, report = frequency.calibrate_fid(receiver, fid_sequence(4), pll_multi=4, tr_ms=0)
    assert report['passes'] == 1
    assert seq['SectionConfig']['FID']['frequency_ch1'] == pytest.approx(2.475)
    assert report['correction_hz'] == 0


def test_transient_crop_prevents_switching_peak_from_driving_correction():
    receiver = PhysicalReceiver(2, shift=-200, transient=True)
    _, _, report = frequency.calibrate_fid(receiver, fid_sequence(2), pll_multi=2, start_us=100, tr_ms=0)
    assert report['actual_tx_hz'] == pytest.approx(receiver.larmor, abs=1)
    assert report['crop_samples'] == 100


@pytest.mark.parametrize('signal', ['zero', 'noise', 'dc', 'nonfinite', 'complex'])
def test_unreliable_fid_never_returns_scoreable_data(signal):
    values = dict(zero=np.zeros(8192), noise=np.random.default_rng(0).normal(size=8192),
                  dc=np.ones(8192), nonfinite=np.full(8192,np.nan), complex=np.ones(8192,complex))[signal]
    events = []
    with pytest.raises(frequency.FrequencyCalibrationError) as exc:
        frequency.calibrate_fid(lambda _: (values, np.zeros(8192), 1e6), fid_sequence(),
                                pll_multi=1, tr_ms=0, progress=events.append)
    assert events[-1]['stage'] == 'failed'
    assert exc.value.report['converged'] is False
    assert exc.value.report['actual_tx_hz'] == 10e6


def test_large_offset_refuses_to_retune():
    receiver = PhysicalReceiver(1, shift=6000, noise=0)
    with pytest.raises(frequency.FrequencyCalibrationError, match='exceeds') as exc:
        frequency.calibrate_fid(receiver, fid_sequence(), pll_multi=1, tr_ms=0)
    assert len(receiver.sequences) == 1
    assert exc.value.report['measured_if_hz'] == pytest.approx(106000, abs=1)
    assert exc.value.report['correction_hz'] == 0


def test_peak_outside_search_and_unsafe_adc_nyquist_refused():
    receiver = PhysicalReceiver(1, shift=30000, noise=0)
    with pytest.raises(frequency.FrequencyCalibrationError):
        frequency.calibrate_fid(receiver, fid_sequence(), pll_multi=1, tr_ms=0)
    receiver = PhysicalReceiver(1, fs=200000)
    with pytest.raises(frequency.FrequencyCalibrationError, match='Nyquist'):
        frequency.calibrate_fid(receiver, fid_sequence(), pll_multi=1, tr_ms=0)


def test_stop_prevents_acquisition_and_stop_during_wait_prevents_next_pass():
    stop = threading.Event()
    stop.set()
    receiver = PhysicalReceiver()
    with pytest.raises(ShimStopped):
        frequency.calibrate_fid(receiver, fid_sequence(), pll_multi=1, stop_event=stop)
    assert not receiver.sequences
    stop.clear()
    def progress(event):
        if event['stage']=='measured': stop.set()
    with pytest.raises(ShimStopped):
        frequency.calibrate_fid(receiver, fid_sequence(), pll_multi=1, stop_event=stop, progress=progress)
    assert len(receiver.sequences) == 1


def test_stop_after_acquisition_does_not_report_convergence():
    stop = threading.Event()
    receiver = PhysicalReceiver(shift=0)
    events = []
    def acquire(sequence):
        data = receiver(sequence)
        stop.set()
        return data
    with pytest.raises(ShimStopped):
        frequency.calibrate_fid(acquire, fid_sequence(), pll_multi=1, stop_event=stop, progress=events.append)
    assert [e['stage'] for e in events] == ['acquiring']


def test_no_convergence_is_bounded_and_reports_last_attempted_fields():
    receiver = PhysicalReceiver()
    def moving_field(sequence):
        receiver.larmor = sequence['SectionConfig']['FID']['frequency_ch1']*1e6+100200
        return receiver(sequence)
    with pytest.raises(frequency.FrequencyCalibrationError, match='did not converge') as exc:
        frequency.calibrate_fid(moving_field, fid_sequence(), pll_multi=1, max_passes=3, tr_ms=0)
    assert len(receiver.sequences) == 3
    assert exc.value.report['passes'] == 3
    assert exc.value.report['correction_hz'] == pytest.approx(400, abs=2)


def test_tr_only_between_passes_and_never_after_success():
    class WaitRecorder:
        def __init__(self): self.waits=[]
        def is_set(self): return False
        def wait(self, duration): self.waits.append(duration); return False
    stop = WaitRecorder()
    frequency.calibrate_fid(PhysicalReceiver(), fid_sequence(), pll_multi=1, tr_ms=250, stop_event=stop)
    assert stop.waits == [.25]


@pytest.mark.parametrize('params', [dict(pll_multi=0), dict(pll_multi=-1), dict(pll_multi=np.nan),
    dict(pll_multi=True), dict(pll_multi=1,max_passes=0), dict(pll_multi=1,max_passes=1.5),
    dict(pll_multi=1,start_us=-1), dict(pll_multi=1,tr_ms=-1), dict(pll_multi=1,target_if_hz=0),
    dict(pll_multi=1,tolerance_hz=0), dict(pll_multi=1,max_correction_hz=1)])
def test_invalid_parameters_do_not_acquire(params):
    receiver = PhysicalReceiver()
    with pytest.raises(frequency.FrequencyCalibrationError):
        frequency.calibrate_fid(receiver, fid_sequence(), **params)
    assert not receiver.sequences


@pytest.mark.parametrize('defect', ['multi_rf', 'multi_rx', 'tx_change', 'gradient', 'repeat'])
def test_echo_or_non_fid_sequences_rejected_before_acquire(defect):
    sequence = fid_sequence()
    if defect=='multi_rf': sequence['SectionConfig']['TR']['section_type']=0
    if defect=='multi_rx': sequence['SectionConfig']['TR']['section_type']=1
    if defect=='tx_change': sequence['SectionConfig']['FID']['frequency_ch0']=11
    if defect=='gradient': sequence['SectionConfig']['FID']['x_gradient']=1
    if defect=='repeat': sequence['ExpConfig']['cycle_repetition_number']=2
    receiver = PhysicalReceiver()
    with pytest.raises(frequency.FrequencyCalibrationError):
        frequency.calibrate_fid(receiver, sequence, pll_multi=1)
    assert not receiver.sequences


def test_memory_refusal_and_excessive_crop_are_explicit(monkeypatch):
    receiver = PhysicalReceiver()
    with pytest.raises(frequency.FrequencyCalibrationError, match='Too little FID'):
        frequency.calibrate_fid(receiver, fid_sequence(), pll_multi=1, start_us=8190)
    def refuse(*_, **__): raise MemoryError('RAM budget refused')
    monkeypatch.setattr(frequency, 'ensure_memory_budget', refuse)
    with pytest.raises(frequency.FrequencyCalibrationError, match='RAM budget refused'):
        frequency.calibrate_fid(receiver, fid_sequence(), pll_multi=1)


def test_custom_target_if_retains_requested_positive_separation():
    receiver = PhysicalReceiver(2, shift=200)
    _, _, report = frequency.calibrate_fid(receiver, fid_sequence(2), pll_multi=2, target_if_hz=80000, tr_ms=0)
    assert report['measured_if_hz'] == pytest.approx(80000, abs=1)
    assert report['actual_tx_hz']-report['actual_lo_hz'] == pytest.approx(80000)

