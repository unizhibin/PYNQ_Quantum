"""Shared toolbox SNR, short-FID acceptance and noise-only false-positive checks."""
import json
from pathlib import Path
import sys

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src_v3_9 import fid_metrics, mag_measurement_tools as toolbox, shim_frequency
from test_shim_frequency import PhysicalReceiver, fid_sequence


def test_toolbox_reexports_the_same_implementation():
    assert toolbox.fid_spectrum is fid_metrics.fid_spectrum
    assert toolbox.estimate_fwhm is fid_metrics.estimate_fwhm


def test_previously_66_vs_7_65_case_now_agrees_and_passes():
    time = np.arange(20000)/1e6
    signal = .026998162269592285*np.exp(-time/.0017338542938232426)*np.cos(2*np.pi*100000*time+.3)
    signal += np.random.default_rng(20261128).normal(0, .005, len(time))
    f, spectrum = toolbox.fid_spectrum(signal, 1e6, start_us=100)
    metrics = toolbox.estimate_fwhm(f, spectrum)
    measured, quality = shim_frequency._estimate_if((signal, signal, 1e6), 100, 100000, 50, None)
    assert metrics['snr'] == pytest.approx(66, abs=.001)
    assert quality['snr'] == metrics['snr']
    assert quality['window'] == 'rectangular'
    assert abs(measured-100000) < 50


@pytest.mark.parametrize('tau_ms', [.2, .5, 1, 2, 4, 20])
@pytest.mark.parametrize('offset_hz', [-1700, 0, 1750])
def test_reliable_fids_with_long_noise_tail_pass(tau_ms, offset_hz):
    time = np.arange(20000)/1e6
    signal = np.exp(-time/(tau_ms*.001))*np.cos(2*np.pi*(100000+offset_hz)*time+.3)
    signal += np.random.default_rng(74).normal(0, .002, len(time))
    measured, quality = shim_frequency._estimate_if((signal, signal, 1e6), 100, 100000, 50, None)
    f, spectrum = toolbox.fid_spectrum(signal, 1e6, start_us=100)
    assert quality['snr'] == toolbox.estimate_fwhm(f, spectrum)['snr']
    assert abs(measured-(100000+offset_hz)) < 50


@pytest.mark.parametrize('multiplier', [1, 8])
def test_frequency_feedback_uses_shared_snr(multiplier):
    receiver = PhysicalReceiver(multiplier, shift=1000)
    data, _, report = shim_frequency.calibrate_fid(receiver, fid_sequence(multiplier),
                                                   pll_multi=multiplier, tr_ms=0)
    f, spectrum = toolbox.fid_spectrum(data[0], data[2], start_us=100)
    assert report['snr'] == toolbox.estimate_fwhm(f, spectrum)['snr']
    assert report['converged'] and abs(report['measured_if_hz']-100000) < 50


@pytest.mark.parametrize('kind', ['white', 'lowpass', 'bandpass'])
def test_noise_only_monte_carlo(kind):
    accepted = []
    for seed in range(1000):
        # Vary duration/resolution as well as amplitude. The last case exercises
        # the >=150 kHz band's low-sample fallback at a 250 kHz sample rate.
        n, fs = [(4096, 1e6), (20000, 1e6), (65536, 1e6), (8192, 250000)][seed % 4]
        rng = np.random.default_rng(seed)
        values = rng.normal(size=n)
        frequency = np.fft.rfftfreq(n, 1/fs)
        if kind == 'lowpass':
            transfer = 1/np.sqrt(1+(frequency/115000)**24)
            values = np.fft.irfft(np.fft.rfft(values)*transfer, n=n)
        elif kind == 'bandpass':
            transfer = np.exp(-.5*((frequency-100000)/8000)**2)
            values = np.fft.irfft(np.fft.rfft(values)*transfer, n=n)
        values *= 10.0**((seed % 7)-3)
        try:
            measured, quality = shim_frequency._estimate_if((values, values, fs), 100, 100000, 50, None)
        except shim_frequency.FrequencyCalibrationError:
            continue
        accepted.append(dict(seed=seed, frequency=measured, snr=quality['snr']))
    assert accepted == [], json.dumps(accepted)


def test_filtered_noise_with_high_toolbox_snr_is_rejected_explicitly():
    fs, n = 1e6, 20000
    frequency = np.fft.rfftfreq(n, 1/fs)
    noise = np.random.default_rng(3).normal(size=n)
    noise = np.fft.irfft(np.fft.rfft(noise)*np.exp(-.5*((frequency-100000)/8000)**2), n=n)
    f, spectrum = toolbox.fid_spectrum(noise, fs, start_us=100)
    assert toolbox.estimate_fwhm(f, spectrum)['snr'] > 8
    with pytest.raises(shim_frequency.FrequencyCalibrationError, match='local IF prominence'):
        shim_frequency._estimate_if((noise, noise, fs), 100, 100000, 50, None)


@pytest.mark.parametrize('tau_ms', [.2, .5, 1, 4])
def test_gaussian_fid_is_not_required_to_have_exponential_decay(tau_ms):
    time = np.arange(20000)/1e6
    signal = np.exp(-(time/(tau_ms*.001))**2)*np.cos(2*np.pi*101234*time+.3)
    signal += np.random.default_rng(17).normal(0, .002, len(time))
    measured, _ = shim_frequency._estimate_if((signal, signal, 1e6), 100, 100000, 50, None)
    assert abs(measured-101234) < 50


def test_decaying_filtered_noise_is_not_a_coherent_fid():
    fs, n = 1e6, 20000
    time = np.arange(n)/fs
    frequency = np.fft.rfftfreq(n, 1/fs)
    for seed in range(100):
        noise = np.random.default_rng(seed).normal(size=n)
        noise = np.fft.irfft(np.fft.rfft(noise)*np.exp(-.5*((frequency-100000)/8000)**2), n=n)
        noise = noise*np.exp(-time/.002) + np.random.default_rng(seed+1000).normal(0, 1e-4, n)
        with pytest.raises(shim_frequency.FrequencyCalibrationError):
            shim_frequency._estimate_if((noise, noise, fs), 100, 100000, 50, None)
