"""Offline reconstruction with complete, isolated HostImager presets.

The bundled source scripts record provenance. Their reconstruction/geometry/ROI
calculations are reproduced here without disk exports or acquisition callbacks.
"""
from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.signal import butter, hilbert, sosfiltfilt
from .runtime_resources import ensure_memory_budget, guarded_task, MIB

_PRESETS_FILE = Path(__file__).with_name('reconstruction_presets.json')
MAX_TRACE_SAMPLES = 262144
MAX_TRACE_FILE_BYTES = 16 * MIB
MAX_PE_LINES = 1024
MAX_IMAGE_PIXELS = 262144


class ReconstructionCancelled(RuntimeError):
    pass


def _check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise ReconstructionCancelled('Reconstruction stopped; partial results discarded.')


def load_preset(folder):
    """A fresh, complete configuration: never merge with the previous group."""
    folder = Path(folder).expanduser().resolve()
    profiles = json.loads(_PRESETS_FILE.read_text(encoding='utf-8'))
    if folder.name not in profiles:
        raise ValueError(f'No HostImager preset for {folder.name}. Add its source script first.')
    return deepcopy(profiles[folder.name])


def numbered_files(folder):
    folder = Path(folder).expanduser().resolve()
    if not folder.is_dir():
        raise ValueError(f'Data folder does not exist: {folder}')
    files = sorted((p for p in folder.iterdir()
                    if p.is_file() and p.suffix == '.txt' and p.stem.isdigit()),
                   key=lambda p: int(p.stem))
    if not files:
        raise ValueError('Select a folder containing numbered .txt echo files.')
    if len(files) > MAX_PE_LINES:
        raise ValueError(f'At most {MAX_PE_LINES} phase-encoding files are supported per reconstruction.')
    if len({int(p.stem) for p in files}) != len(files):
        raise ValueError('Duplicate numeric echo IDs in this folder.')
    return files


def discover_datasets(root):
    root = Path(root).expanduser().resolve()
    if not root.is_dir():
        return []
    folders = {p.parent for p in root.rglob('*.txt') if p.stem.isdigit()}
    return sorted(folders, key=lambda p: str(p.relative_to(root)).casefold())


def read_trace(path):
    # Same CSV conversion as HostImager, including float parsing.
    path = Path(path)
    if path.stat().st_size > MAX_TRACE_FILE_BYTES:
        raise MemoryError(f'{path.name}: trace file exceeds the 16 MiB input limit.')
    with path.open('r', encoding='utf-8-sig') as stream:
        first = stream.readline(1024)
    if len(first) >= 1024 or first.count(',') not in (1, 2):
        raise ValueError(f'{path.name}: expected two or three CSV columns.')
    ensure_memory_budget(32 * MIB, label='Read MRI trace')
    try:
        a = pd.read_csv(path, header=None, dtype=float, nrows=MAX_TRACE_SAMPLES + 1).values
    except (ValueError, OSError, pd.errors.ParserError) as exc:
        raise ValueError(f'Cannot read {Path(path).name}: {exc}') from exc
    if a.ndim != 2 or len(a) < 4 or a.shape[1] not in (2, 3) or not np.isfinite(a).all():
        raise ValueError(f'{Path(path).name}: expected finite time_us, I [, Q] columns.')
    if len(a) > MAX_TRACE_SAMPLES:
        raise MemoryError(f'{path.name}: trace exceeds {MAX_TRACE_SAMPLES} samples.')
    if np.any(np.diff(a[:, 0]) <= 0):
        raise ValueError(f'{Path(path).name}: timestamps must increase.')
    return a


def inspect_dataset(folder):
    files = numbered_files(folder)
    a = read_trace(files[0])
    return dict(lines=len(files), samples=len(a), start_us=float(a[0, 0]),
                stop_us=float(a[-1, 0]), dt_us=float(np.median(np.diff(a[:, 0]))))


def robust_dt_from_time(t_s):
    d = np.diff(t_s)
    d = d[d > 0]
    return float(np.median(d)) if d.size else np.nan


def crop_roi(img, dx_m, dy_m, roi_mm_x, roi_mm_y, center_pix=None):
    """HostImager pixel rounding, clipping, and centering convention."""
    if not np.isfinite(dx_m) or not np.isfinite(dy_m) or dx_m <= 0 or dy_m <= 0:
        raise ValueError('Invalid voxel size; cannot crop ROI.')
    h, w = img.shape
    px_x = max(1, int(round((roi_mm_x / 1000.0) / dx_m)))
    px_y = max(1, int(round((roi_mm_y / 1000.0) / dy_m)))
    cy = h // 2 if center_pix is None else int(center_pix[0])
    cx = w // 2 if center_pix is None else int(center_pix[1])
    y0 = max(0, cy - px_y // 2)
    y1 = min(h, y0 + px_y)
    y0 = max(0, y1 - px_y)
    x0 = max(0, cx - px_x // 2)
    x1 = min(w, x0 + px_x)
    x0 = max(0, x1 - px_x)
    return img[y0:y1, x0:x1], (y0, y1, x0, x1)


def enhance(image, percentile):
    level = np.percentile(image, percentile)
    clipped = np.clip(image, 0, level)
    return clipped / level if level > 0 else clipped


@dataclass
class ReconstructionResult:
    folder: Path
    settings: dict
    kspace: np.ndarray
    image: np.ndarray
    snr: np.ndarray
    sample_rate_hz: float
    files: tuple
    geometry: dict
    roi: np.ndarray | None
    roi_bounds: tuple | None

    @property
    def magnitude(self):
        return np.abs(self.image)


def estimate_reconstruction_bytes(folder, settings=None):
    files = numbered_files(folder)
    sizes = [p.stat().st_size for p in files]
    if max(sizes) > MAX_TRACE_FILE_BYTES:
        raise MemoryError('MRI trace exceeds the 16 MiB input limit.')
    n_fe = (settings or {}).get('N_FE_TARGET') or 2048
    if not isinstance(n_fe, (int, np.integer)) or not 2 <= n_fe <= 2048:
        raise ValueError('FE samples must be 2 to 2048, or auto.')
    if len(files) * n_fe > MAX_IMAGE_PIXELS:
        raise MemoryError('MRI image exceeds 262144 pixels; reduce PE lines or FE samples.')
    # One trace at a time: FFT/filter temporaries plus bounded image/UI arrays.
    return 32 * MIB + min(MAX_TRACE_SAMPLES, max(sizes) // 4 + 1) * 256 + len(files) * n_fe * 128


@guarded_task('MRI reconstruction')
def reconstruct(folder, settings=None, progress=None, cancel=None):
    """Read raw files anew and retain the host's ordering and FFT convention."""
    cfg = deepcopy(settings if settings is not None else load_preset(folder)['settings'])
    if cfg['N_FE_TARGET'] is not None and (
            not isinstance(cfg['N_FE_TARGET'], (int, np.integer)) or cfg['N_FE_TARGET'] < 2):
        raise ValueError('FE samples must be an integer of at least 2, or auto.')
    if not 0 < cfg['enhance_clip'] <= 100:
        raise ValueError('Enhancement percentile must be greater than 0 and at most 100.')
    if cfg['ECHO_SLICE_ON'] and cfg['ECHO_SLICE_START'] >= cfg['ECHO_SLICE_END']:
        raise ValueError('Echo slice start must precede its end.')
    if cfg['ENABLE_ROI'] and min(cfg['ROI_MM_X'], cfg['ROI_MM_Y']) <= 0:
        raise ValueError('ROI dimensions must be positive.')
    ensure_memory_budget(estimate_reconstruction_bytes(folder, cfg), label='MRI reconstruction')
    files = numbered_files(folder)
    # Preserve the host's length-dependent FE/geometry convention without
    # retaining all 65 (or more) raw traces simultaneously.
    lengths = []
    for path in files:
        _check_cancel(cancel)
        trace = read_trace(path)
        lengths.append(len(trace))
        del trace
    n_fe = (max(64, min(2048, min(lengths) // 4)) if cfg['N_FE_TARGET'] is None
            else int(cfg['N_FE_TARGET']))
    krows = np.zeros((len(files), n_fe), dtype=np.complex128)
    snr_list, fs_list = [], []
    for idx, path in enumerate(files):
        _check_cancel(cancel)
        a = read_trace(path)
        time_s = a[:, 0] * 1e-6
        i_raw = a[:, 1]
        q_raw = a[:, 2] if a.shape[1] > 2 else None
        if cfg['FIX_TIME_FACTOR_2X']:
            time_s *= 2.0
        dt = robust_dt_from_time(time_s)
        fs = 1.0 / dt
        fs_list.append(fs)
        if cfg['ECHO_SLICE_ON']:
            selection = (time_s >= cfg['ECHO_SLICE_START'] * 1e-6)
            i_raw = i_raw[selection]
            q_raw = q_raw[selection] if q_raw is not None else None
            time_s = time_s[selection]
            selection = (time_s <= cfg['ECHO_SLICE_END'] * 1e-6)
            i_raw = i_raw[selection]
            q_raw = q_raw[selection] if q_raw is not None else None
            time_s = time_s[selection]
        if len(i_raw) < n_fe:
            raise ValueError(f'{files[idx].name}: fewer echo samples than N_FE_TARGET.')
        freqs = np.fft.fftfreq(len(i_raw), d=dt)
        mag_i = np.abs(np.fft.fft(i_raw))
        low, high = cfg['F_LOW'], cfg['F_HIGH']
        if (low > 0) and (high > low) and (high < fs / 2):
            mask_sig = (np.abs(freqs) >= low) & (np.abs(freqs) <= high)
        else:
            mask_sig = np.abs(freqs) <= 0.1 * (fs / 2)
        mask_noise = (np.abs(freqs) >= 400e3) & (np.abs(freqs) <= 500e3)
        noise_rms = (np.sqrt(np.mean(mag_i[mask_noise] ** 2)) if np.any(mask_noise)
                     else np.std(mag_i) + 1e-12)
        sig_peak = np.max(mag_i[mask_sig]) if np.any(mask_sig) else 0.0
        snr_list.append(float(sig_peak / (noise_rms if noise_rms > 0 else 1.0)))
        i_filt, q_filt = i_raw.copy(), q_raw.copy() if q_raw is not None else None
        if cfg['DIGITAL_FILTER']:
            norm_low, norm_high = low / (fs / 2.0), high / (fs / 2.0)
            if 0 < norm_low < 1 and 0 < norm_high < 1 and norm_high > norm_low:
                sos = butter(N=4, Wn=[norm_low, norm_high], btype='bandpass', output='sos')
                i_filt = sosfiltfilt(sos, i_filt)
                if q_filt is not None:
                    q_filt = sosfiltfilt(sos, q_filt)
        sig = (i_filt + 1j * q_filt if cfg['USE_IQ'] and q_filt is not None
               else hilbert(i_filt))
        if cfg['DEMOD_ENABLED']:
            sig = sig * np.exp(-1j * 2 * np.pi * cfg['F0_HZ'] * time_s)
        length = len(sig)
        m = max(1, length // n_fe)
        half_w = (n_fe * m) // 2
        center = int(np.argmax(np.abs(sig)))
        start = max(0, center - half_w)
        end = min(length, start + 2 * half_w)
        start = end - 2 * half_w
        seg = sig[start:end]
        if end - start < 2 * half_w:
            pad_left = max(0, 2 * half_w - (end - start)) // 2
            pad_right = 2 * half_w - (end - start) - pad_left
            seg = np.pad(seg, (pad_left, pad_right), mode='constant')
        if len(seg) != n_fe * m:
            raise ValueError('Host bin averaging requires N_FE x bin size to be even. '
                             'Choose an even FE sample count.')
        krows[idx, :] = seg.reshape(n_fe, m).mean(axis=1)
        if progress:
            progress(idx + 1, len(files))
    _check_cancel(cancel)
    invalid_idx = [i for i, s in enumerate(snr_list) if s < cfg['SNR_THRESHOLD']]
    if invalid_idx:
        krows[invalid_idx, :] = 0.0
    if cfg['KY_FROM_FILENAMES']:
        kspace = krows.copy()
    else:
        ky_idx = np.arange(len(files)) - (len(files) // 2)
        ky_order = np.argsort(ky_idx * cfg['GY_UNITS_PER_STEP'])
        kspace = krows[ky_order, :]
    if cfg['APPLY_HAMMING']:
        kspace = kspace * np.hamming(kspace.shape[0])[:, None] * np.hamming(n_fe)[None, :]
    if cfg['APPLY_HANN']:
        kspace = kspace * np.hanning(kspace.shape[0])[:, None] * np.hanning(n_fe)[None, :]
    # This convention matters for the odd PE line count; preserve it exactly.
    image = np.fft.ifftshift(np.fft.ifft2(np.fft.fftshift(kspace, axes=(0, 1))), axes=(0, 1))
    fs_med = np.median(fs_list)
    gx = cfg['G_CONST_TPM_PER_A'] * (cfg['A_PER_UNIT_X'] * cfg['X_GRADIENT_UNITS_RX'])
    gy_step = cfg['G_CONST_TPM_PER_A'] * (cfg['A_PER_UNIT_Y'] * cfg['GY_UNITS_PER_STEP'])
    m_eff = max(1, int(np.median(lengths)) // n_fe)
    dt_eff = (1.0 / fs_med) * m_eff
    delta_kx = cfg['GAMMA_CYC'] * gx * dt_eff
    delta_ky = cfg['GAMMA_CYC'] * gy_step * cfg['TAU_PE_S']
    fov_x = 1.0 / delta_kx if delta_kx else np.inf
    fov_y = 1.0 / delta_ky if delta_ky else np.inf
    dx, dy = fov_x / n_fe, fov_y / len(files)
    geometry = dict(fs_med=fs_med, dt_eff=dt_eff, Gx_Tpm=gx, Gy_step_Tpm=gy_step,
                    delta_kx=delta_kx, delta_ky=delta_ky, FOVx=fov_x, FOVy=fov_y,
                    dx=dx, dy=dy)
    roi, bounds = None, None
    if cfg['ENABLE_ROI']:
        roi, bounds = crop_roi(np.abs(image), dx, dy, cfg['ROI_MM_X'], cfg['ROI_MM_Y'],
                               cfg['ROI_CENTER_PIX'])
    return ReconstructionResult(Path(folder).resolve(), cfg, kspace, image,
                                np.array(snr_list), float(fs_med),
                                tuple(p.name for p in files), geometry,
                                roi.copy() if roi is not None else None, bounds)
