
"""
CSE recon for *sliced* echoes (one echo per file, e.g. "1.txt", "2.txt", ...).

Patched per user's request:
- Demod at 20 kHz (actual IF) + bandpass 5–35 kHz
- Geometry: GY_UNITS_PER_STEP=16, TAU_PE_S=390 µs, X_GRADIENT_UNITS_RX=200
- ROI crop set to 20×20 mm with mm axes on ROI figures
"""

import os
import re
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from scipy.signal import hilbert, butter, sosfiltfilt

# ===================== FILES & FOLDERS =====================
cwd = os.getcwd()
ECHO_FOLDER = cwd + "\\group2\\EchoNr24v3\\24v3exp"   # <-- set this to your folder with "1.txt", "2.txt", ...
OUTPUT_BASE = cwd + "\\snr_output\\group2\\plots\\24v3exp"        # base output folder
DATASET_NAME = "snr_calc_24v3"                          # name used for output subfolder

# ===================== ECHO & SIGNAL OPTIONS =====================
PLOT_ECHOS = 0       # save per-echo time + spectrum plots

USE_IQ   = True              # True: use I + jQ if Q is present; False: analytic signal from I via Hilbert
DEMOD_ENABLED = True
F0_HZ = 79.3e3                 # IF to mix down (Hz)  <-- patched from 80e3
FIX_TIME_FACTOR_2X = False   # multiply recorded time by 2 if your timestamps are halved

# Front-end bandpass (on raw I/Q before demod); set to False to disable
DIGITAL_FILTER = False
F_LOW = 70e3                  # Hz   <-- patched
F_HIGH = 90e3                # Hz   <-- patched

# Target FE samples per echo after decimation (bin-averaging).
# If None, will choose based on the minimum available echo length across files.
N_FE_TARGET = 64

# SNR threshold for optional zero-filling (applies after building k-space rows)
SNR_THRESHOLD = 0

# Whether filenames already reflect the correct ky order (acquisition order)
KY_FROM_FILENAMES = True   # True: use file numeric order; False: impose centered symmetric ky

# Apodization
APPLY_HANN    = True
APPLY_HAMMING = False

# ===================== HARDWARE / GEOMETRY =====================
# Gradient calibration & constants (adjust to your setup)
G_CONST_TPM_PER_A = 42e-3      # 0.042 T/m per Amp (example)
GAMMA_CYC = 42.58e6            # cycles/(T·s) (proton, not rad/s/T)

# Readout (x) gradient during FE; DAC → A conversion
A_PER_UNIT_X        = 0.200/2048.0 # A per DAC (example: 1200 DAC → 1 A)
X_GRADIENT_UNITS_RX =  1000     # DAC units applied during readout  <-- confirmed

# Phase-encode (y) gradient; DAC → A, step size, and lobe duration
A_PER_UNIT_Y        = 0.175 / 2048.0 # A per DAC
GY_UNITS_PER_STEP   = 4096//128           # DAC increment per ky line      <-- patched from 256
TAU_PE_S            = 4000e-6       # PE lobe duration (s)           <-- patched from 400e-6

# ===================== ROI SETTINGS (20 mm × 20 mm) =====================
ENABLE_ROI = True
ROI_MM_X = 15.0  # width along FE (x)  <-- patched from 40.0
ROI_MM_Y = 15.0  # height along PE (y) <-- patched from 40.0
ROI_CENTER_PIX = None  # (y, x); None → image center

# ===================== Slicing time domain echo =====================
ECHO_SLICE_ON = 0
ECHO_SLICE_START = 2600 # unit us 
ECHO_SLICE_END = 18000 # unit us
# ===================== Visualization setup =====================
enhance_clip = 99.5 # percentile for clipping in enhanced images

# ===================== HELPERS =====================
def list_echo_files(path):  
    files = []
    for name in os.listdir(path):
        if name.endswith('.txt') and name[:-4].isdigit():
            files.append((int(name[:-4]), os.path.join(path, name)))
    files.sort(key=lambda x: x[0])
    return files

def robust_dt_from_time(t_s):
    d = np.diff(t_s)
    d = d[d > 0]
    return float(np.median(d)) if d.size else np.nan

def make_complex(i, q, use_iq=True):
    return (i + 1j*q) if (use_iq and q is not None) else hilbert(i)

def crop_roi(img, dx_m, dy_m, roi_mm_x, roi_mm_y, center_pix=None):
    """Crop a roi_mm_y × roi_mm_x window from img using voxel sizes dx_m, dy_m.
       Returns (roi_img, (y0,y1,x0,x1))."""
    if not np.isfinite(dx_m) or not np.isfinite(dy_m) or dx_m <= 0 or dy_m <= 0:
        raise ValueError("Invalid voxel size; cannot crop ROI.")
    H, W = img.shape
    roi_px_x = max(1, int(round((roi_mm_x / 1000.0) / dx_m)))
    roi_px_y = max(1, int(round((roi_mm_y / 1000.0) / dy_m)))
    cy = H // 2 if center_pix is None else int(center_pix[0])
    cx = W // 2 if center_pix is None else int(center_pix[1])
    half_y = roi_px_y // 2
    half_x = roi_px_x // 2
    y0 = max(0, cy - half_y); y1 = min(H, y0 + roi_px_y); y0 = max(0, y1 - roi_px_y)
    x0 = max(0, cx - half_x); x1 = min(W, x0 + roi_px_x); x0 = max(0, x1 - roi_px_x)
    return img[y0:y1, x0:x1], (y0, y1, x0, x1)

# ===================== MAIN =====================
def main():
    echo_list = list_echo_files(ECHO_FOLDER)
    if len(echo_list) == 0:
        raise FileNotFoundError(f"No numeric .txt files found in {ECHO_FOLDER}")
    os.makedirs(OUTPUT_BASE, exist_ok=True)
    out_dir = os.path.join(OUTPUT_BASE, f"{DATASET_NAME}_plots")
    os.makedirs(out_dir, exist_ok=True)
    echo_plot_dir = os.path.join(out_dir, "echoes")
    os.makedirs(echo_plot_dir, exist_ok=True)

    # Probe a first echo for sampling rate & determine N_FE/M
    lengths = []
    for _, fp in echo_list:
        df = pd.read_csv(fp, header=None)
        t_s = df.iloc[:,0].astype(float).values * 1e-6
        if FIX_TIME_FACTOR_2X:
            t_s *= 2.0
        dt = robust_dt_from_time(t_s)
        L = len(df)
        if not (np.isfinite(dt) and dt > 0 and L > 0):
            continue
        lengths.append(L)
    if not lengths:
        raise RuntimeError("Could not infer echo lengths / dt from files.")
    L_min = min(lengths)

    # Target FE samples
    if N_FE_TARGET is None:
        N_FE = max(64, min(2048, L_min // 4))
    else:
        N_FE = int(N_FE_TARGET)

    # Prepare accumulators
    NR_ECHOS = len(echo_list)
    krows = np.zeros((NR_ECHOS, N_FE), dtype=np.complex128)
    snr_list = []
    fs_list = []

    # Process echoes in order
    for idx, (echo_id, fp) in enumerate(echo_list):
        df = pd.read_csv(fp, header=None)
        time_s = df.iloc[:,0].astype(float).values * 1e-6
        I_raw  = df.iloc[:,1].astype(float).values
        Q_raw  = df.iloc[:,2].astype(float).values if df.shape[1] > 2 else None
        
        if FIX_TIME_FACTOR_2X:
            time_s *= 2.0
        dt = robust_dt_from_time(time_s)
        fs = 1.0/dt if (dt and dt > 0) else np.nan
        fs_list.append(fs)

        if ECHO_SLICE_ON: 
            I_raw = I_raw[ np.where( (time_s>=ECHO_SLICE_START*1e-6) )] 
            Q_raw = Q_raw[ np.where( (time_s>=ECHO_SLICE_START*1e-6) )] 
            time_s = time_s[ np.where( (time_s>=ECHO_SLICE_START*1e-6) )]
            # slice again to a given end time
            I_raw = I_raw[ np.where( (time_s<=(ECHO_SLICE_END*1e-6) ))]
            Q_raw = Q_raw[ np.where( (time_s<=(ECHO_SLICE_END*1e-6) ))]
            time_s = time_s[ np.where( (time_s<=(ECHO_SLICE_END*1e-6) ))]

        # Per-echo SNR on raw I (pre-demod)
        N_seg = len(I_raw)
        freqs = np.fft.fftfreq(N_seg, d=dt)
        mag_I = np.abs(np.fft.fft(I_raw))

        # Choose SNR bands depending on whether IF is expected
        if np.isfinite(fs) and (F_LOW > 0) and (F_HIGH > F_LOW) and (F_HIGH < fs/2):
            mask_sig = (np.abs(freqs) >= F_LOW) & (np.abs(freqs) <= F_HIGH)
        else:
            cutoff = 0.1 * (fs/2) if np.isfinite(fs) else 0
            mask_sig = np.abs(freqs) <= cutoff
        mask_noise = (np.abs(freqs) >= 400e3) & (np.abs(freqs) <= 500e3) if np.isfinite(fs) else np.zeros_like(freqs, dtype=bool)

        noise_rms = np.sqrt(np.mean(mag_I[mask_noise]**2)) if np.any(mask_noise) else (np.std(mag_I) + 1e-12)
        sig_peak = np.max(mag_I[mask_sig]) if np.any(mask_sig) else 0.0
        snr = float(sig_peak / (noise_rms if noise_rms > 0 else 1.0))
        snr_list.append(snr)

        # Optional bandpass on raw channels
        I_filt, Q_filt = I_raw.copy(), (Q_raw.copy() if Q_raw is not None else None)
        if DIGITAL_FILTER and np.isfinite(fs):
            low = F_LOW / (fs/2.0)
            high = F_HIGH / (fs/2.0)
            if 0 < low < 1 and 0 < high < 1 and high > low:
                sos = butter(N=4, Wn=[low, high], btype='bandpass', output='sos')
                I_filt = sosfiltfilt(sos, I_filt)
                if Q_filt is not None:
                    Q_filt = sosfiltfilt(sos, Q_filt)

        # Complex signal and optional demod
        sig = make_complex(I_filt, Q_filt, USE_IQ)
        if DEMOD_ENABLED and np.isfinite(fs):
            sig = sig * np.exp(-1j * 2*np.pi * F0_HZ * time_s)

        # Echo-centering & anti-aliased decimation (bin-averaging)
        L = len(sig)
        M = max(1, L // N_FE)         # decimation factor
        halfW = (N_FE * M) // 2
        c = int(np.argmax(np.abs(sig)))
        start = max(0, c - halfW)
        end   = min(L, start + 2*halfW)
        start = end - 2*halfW
        if (end - start) < 2*halfW:
            pad_left = max(0, 2*halfW - (end - start)) // 2
            pad_right = 2*halfW - (end - start) - pad_left
            seg = np.pad(sig[start:end], (pad_left, pad_right), mode='constant')
        else:
            seg = sig[start:end]
        seg = seg.reshape(N_FE, M).mean(axis=1)
        krows[idx, :] = seg

        if PLOT_ECHOS:
            # Save time-domain plot
            plt.figure(figsize=(10, 4))
            t_us = (np.arange(N_seg) * dt) * 1e6
            plt.plot(t_us, I_raw, lw=0.9)
            plt.xlabel("Time (µs)"); plt.ylabel("I amplitude")
            plt.title(f"Echo {echo_id} time-domain I (SNR={snr:.2f})")
            plt.tight_layout()
            plt.savefig(os.path.join(echo_plot_dir, f"echo{echo_id:04d}_time.png"), dpi=150)
            plt.close()

            # Save spectrum plot
            plt.figure(figsize=(10, 4))
            if np.isfinite(fs):
                fk = np.fft.fftfreq(N_seg, d=dt)
                mag = np.abs(np.fft.fft(I_raw))
                f_lim = max(50e3, 1.5*F_HIGH)
                mask = (fk >= -f_lim) & (fk <= f_lim)
                plt.plot(fk[mask]*1e-3, mag[mask], lw=0.9)
                plt.xlabel("Frequency (kHz)"); plt.ylabel("|FFT(I)|")
                plt.title(f"Echo {echo_id} spectrum (±{f_lim/1e3:.0f} kHz)")
            else:
                plt.text(0.5, 0.5, "fs unknown → spectrum skipped", ha='center', va='center')
            plt.tight_layout()
            plt.savefig(os.path.join(echo_plot_dir, f"echo{echo_id:04d}_fft.png"), dpi=150)
            plt.close()

            # Save a truncated spectrum plot at center = 80KHZ, SPAN = 10kHZ, single side
            if np.isfinite(fs):
                fk = np.fft.fftfreq(N_seg, d=dt)
                mag = np.abs(np.fft.fft(I_raw))
                f_center = 80e3
                f_span = 10e3
                mask = (fk >= (f_center - f_span/2)) & (fk <= (f_center + f_span/2))
                plt.figure(figsize=(6, 4))
                plt.plot(fk[mask]*1e-3, mag[mask], lw=0.9)
                # add more ticks on x-axis
                # plt.xticks(np.arange(-f_lim/1e3, f_lim/1e3+1, 40))
                plt.scatter( fk[mask]*1e-3, mag[mask], s=10, color='red' )
                plt.xlabel("Frequency (kHz)"); plt.ylabel("|FFT(I)|")
                plt.title(f"Echo {echo_id} spectrum ({f_center/1e3:.0f}±{f_span/2/1e3:.0f} kHz)")
                plt.tight_layout()
                plt.savefig(os.path.join(echo_plot_dir, f"echo{echo_id:04d}_fft_trunc.png"), dpi=150)
                plt.close()
            

    # Zero-fill low-SNR echoes
    invalid_idx = [i for i, s in enumerate(snr_list) if s < SNR_THRESHOLD]
    if invalid_idx:
        krows[invalid_idx, :] = 0.0

    # k-space ky ordering
    if KY_FROM_FILENAMES:
        kspace = krows.copy()
    else:
        ky_idx = np.arange(NR_ECHOS) - (NR_ECHOS // 2)  # -N/2 ... +N/2-1
        ky_units = ky_idx * GY_UNITS_PER_STEP
        ky_order = np.argsort(ky_units)
        kspace = krows[ky_order, :]

    # Optional apodization
    if APPLY_HAMMING:
        wy = np.hamming(kspace.shape[0])[:, None]
        wx = np.hamming(kspace.shape[1])[None, :]
        kspace = kspace * wy * wx
    if APPLY_HANN:
        wy = np.hanning(kspace.shape[0])[:, None]
        wx = np.hanning(kspace.shape[1])[None, :]
        kspace = kspace * wy * wx

    # Recon
    img = np.fft.ifftshift(np.fft.ifft2(np.fft.fftshift(kspace, axes=(0, 1))), axes=(0, 1))
    img_mag = np.abs(img)

    # Sampling & geometry info
    fs_med = np.median([f for f in fs_list if np.isfinite(f)]) if fs_list else np.nan
    # gradient strengths
    Gx_Tpm = G_CONST_TPM_PER_A * (A_PER_UNIT_X * X_GRADIENT_UNITS_RX)     # T/m
    Gy_step_Tpm = G_CONST_TPM_PER_A * (A_PER_UNIT_Y * GY_UNITS_PER_STEP)  # T/m
    # effective dt after decimation (approx with M from last echo; small variation is OK)
    L_med = int(np.median(lengths))
    M_eff = max(1, L_med // N_FE)
    dt_eff = (1.0 / fs_med) * M_eff if np.isfinite(fs_med) else np.nan
    delta_kx = GAMMA_CYC * Gx_Tpm * (dt_eff if np.isfinite(dt_eff) else 0.0)      # cyc/m per FE sample
    delta_ky = GAMMA_CYC * Gy_step_Tpm * TAU_PE_S                                 # cyc/m per PE step
    FOVx = 1.0 / delta_kx if (delta_kx and delta_kx != 0) else np.inf
    FOVy = 1.0 / delta_ky if (delta_ky and delta_ky != 0) else np.inf
    dx = FOVx / kspace.shape[1] if np.isfinite(FOVx) else np.inf
    dy = FOVy / kspace.shape[0] if np.isfinite(FOVy) else np.inf

    print(f"NR_ECHOS={NR_ECHOS}, N_FE={N_FE}")
    print(f"fs_med={fs_med/1e3:.2f} kHz  dt_eff={dt_eff*1e6 if np.isfinite(dt_eff) else np.nan:.2f} µs")
    print(f"Gx={Gx_Tpm*1e3:.2f} mT/m  Δkx={delta_kx:.3e} cyc/m  → FOVx={FOVx*1e3:.2f} mm, dx={dx*1e3:.3f} mm")
    print(f"Gy_step={Gy_step_Tpm*1e3:.3f} mT/m  Δky={delta_ky:.3e} cyc/m  → FOVy={FOVy*1e3:.2f} mm, dy={dy*1e3:.3f} mm")
    if invalid_idx:
        print(f"Zero-filled echoes: {len(invalid_idx)} / {NR_ECHOS} (SNR < {SNR_THRESHOLD})")

    # Save k-space magnitude
    plt.figure(figsize=(8, 6))
    plt.imshow(np.abs(kspace), cmap='cividis', origin='lower', aspect='auto', interpolation='nearest')
    plt.title('k-space |magnitude|')
    plt.xlabel('kx'); plt.ylabel('ky'); plt.colorbar(label='|kspace|')
    plt.tight_layout()
    plt.savefig(os.path.join(out_dir, f"{DATASET_NAME}_kspace.png"), dpi=200)
    plt.close()

    # Save full image (absolute)
    plt.figure(figsize=(8, 6))
    imh = plt.imshow(img_mag, cmap='cividis', origin='lower', aspect='auto', interpolation='nearest')
    plt.title('Reconstructed Image (|image|)')
    plt.xlabel('x (FE)'); plt.ylabel('y (PE)')
    plt.colorbar(imh, label='|image|')
    plt.tight_layout()
    plt.savefig(os.path.join(out_dir, f"{DATASET_NAME}_image_abs.png"), dpi=200)
    plt.close()
    
    # Export raw image data for snr analysis
    np.savetxt(os.path.join(out_dir, f"{DATASET_NAME}_image_abs_raw.txt"), img_mag, delimiter = ","  )


    # Save enhanced image
    p99 = np.percentile(img_mag, enhance_clip)
    clipped = np.clip(img_mag, 0, p99)
    if p99 > 0:
        clipped = clipped / p99
    plt.figure(figsize=(8, 6))
    plt.imshow(clipped, cmap='cividis', origin='lower', aspect='auto', interpolation='nearest', vmin=0.0, vmax=1.0)
    plt.title('Reconstructed Image (enhanced)')
    plt.xlabel('x (FE)'); plt.ylabel('y (PE)')
    plt.colorbar(label='clipped |image| / p85')
    plt.tight_layout()
    plt.savefig(os.path.join(out_dir, f"{DATASET_NAME}_image_enhanced.png"), dpi=200)
    plt.close()

    # Optional ROI crops (20×20 mm) with mm axes
    if ENABLE_ROI:
        try:
            roi_abs, (y0, y1, x0, x1) = crop_roi(img_mag, dx, dy, ROI_MM_X, ROI_MM_Y, center_pix=ROI_CENTER_PIX)

            # mm extent centered around 0 for nicer reading (since crop is centered)
            extent_mm = [-ROI_MM_X/2.0, ROI_MM_X/2.0, -ROI_MM_Y/2.0, ROI_MM_Y/2.0]

            plt.figure(figsize=(5.5, 5.5))
            imr = plt.imshow(roi_abs, cmap='cividis', origin='lower', aspect='equal',
                             interpolation='nearest', extent=extent_mm)
            plt.title(f'ROI {ROI_MM_X:.0f}×{ROI_MM_Y:.0f} mm (abs)')
            plt.xlabel('x (mm)'); plt.ylabel('y (mm)')
            plt.colorbar(imr, label='|image|')
            plt.tight_layout()
            plt.savefig(os.path.join(out_dir, f"{DATASET_NAME}_roi_abs.png"), dpi=220)
            plt.close()

            p95_roi = np.percentile(roi_abs, enhance_clip)
            roi_enh = np.clip(roi_abs, 0, p95_roi)
            if p95_roi > 0:
                roi_enh = roi_enh / p95_roi

            plt.figure(figsize=(5.5, 5.5))
            plt.imshow(roi_enh, cmap='cividis', origin='lower', aspect='equal',
                       interpolation='nearest', extent=extent_mm, vmin=0.0, vmax=1.0)
            plt.title(f'ROI {ROI_MM_X:.0f}×{ROI_MM_Y:.0f} mm (enhanced)')
            plt.xlabel('x (mm)'); plt.ylabel('y (mm)')
            plt.colorbar(label='clipped |image| / p85(ROI)')
            plt.tight_layout()
            plt.savefig(os.path.join(out_dir, f"{DATASET_NAME}_roi_enhanced.png"), dpi=220)
            plt.close()

            print(f"ROI crop pixels: y={y0}:{y1}  x={x0}:{x1}  (~{ROI_MM_Y}×{ROI_MM_X} mm)")
        except Exception as e:
            print(f"ROI crop skipped: {e}")

    # Save SNR list
    snr_csv = os.path.join(out_dir, f"{DATASET_NAME}_echo_snr.csv")
    pd.DataFrame({"file_order": [e[0] for e in echo_list], "snr": snr_list}).to_csv(snr_csv, index=False)

    print(f"Done. Outputs in: {out_dir}")

if __name__ == "__main__":
    main()
