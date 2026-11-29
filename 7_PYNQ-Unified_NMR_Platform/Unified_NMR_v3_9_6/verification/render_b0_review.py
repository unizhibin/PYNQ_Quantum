"""Render a static scientific review from the exported local demo, without rerunning it."""
from pathlib import Path
import json
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np


def main(folder):
    folder = Path(folder)
    report = json.loads((folder / 'report.json').read_text(encoding='utf-8'))
    data = np.load(folder / 'mapping_data.npz', allow_pickle=False)
    p, meta, metrics = report['params'], report['metadata'], report['metrics']
    x, y = data['x_mm'], data['y_mm']
    dx, dy = np.diff(x).mean(), np.diff(y).mean()
    extent = [x[0]-dx/2, x[-1]+dx/2, y[0]-dy/2, y[-1]+dy/2]
    truth = np.where(data['object_mask'], data['truth_hz'], np.nan)
    field = data['field_hz']
    limit = max(float(np.nanmax(np.abs(truth))), 1)
    fig = plt.figure(figsize=(14, 9), layout='constrained')
    valid = bool(metrics.get('valid_map', False))
    gs = fig.add_gridspec(3, 4 if valid else 3, height_ratios=[1, .85, .35])
    maps = [(np.abs(data['images'][0]), 'Echo 1 magnitude', 'viridis', None),
            (truth, 'Simulator truth (Hz)', 'coolwarm', limit),
            (field, 'Reconstructed field (Hz)\nSimulation' if valid else 'Apparent field (Hz)\nNot quantitative', 'coolwarm', limit)]
    if valid:
        error = np.where(data['truth_mask'], field - truth, np.nan)
        maps.append((error, 'Error (Hz)\nValid tube pixels', 'coolwarm', max(float(np.nanmax(np.abs(error))), 1)))
    for col, (z, title, cmap, bound) in enumerate(maps):
        ax = fig.add_subplot(gs[0, col])
        im = ax.imshow(z, origin='lower', extent=extent, cmap=cmap,
                       vmin=-bound if bound else 0, vmax=bound)
        ax.add_patch(plt.Circle((0, 0), p['tube_diameter_mm']/2, fill=False,
                               color='black', linestyle='--', linewidth=.8))
        ax.set(xlabel='X (mm)', ylabel='Y (mm)' if col == 0 else '')
        ax.set_title(title, fontsize=10)
        fig.colorbar(im, cax=ax.inset_axes([1.04, 0, .045, 1]))
    contract = json.loads((folder / 'mapping_contract.json').read_text(encoding='utf-8'))
    # Exported sequence names are carried in the contract; accept the panel's
    # explicit sequence list and preserve its acquisition order.
    names = contract.get('sequence_files', [])
    if not names:
        names = sorted(path.name for path in folder.glob('*.json')
                       if path.name not in {'report.json', 'mapping_contract.json'})
    seq = json.loads((folder / names[0]).read_text(encoding='utf-8'))
    sec = sorted(seq['SectionConfig'].values(), key=lambda row: row['section_id'])
    edges = np.r_[0, np.cumsum([int(row['delay']*100)/1e5 for row in sec])]
    ax = fig.add_subplot(gs[1, :])
    for axis, color in zip('xyz', ['#d94343', '#2c9c66', '#3566dd']):
        values = [(row[f'{axis}_gradient']-row[f'{axis}_ref'])/row[f'{axis}_ref']
                  if row[f'{axis}_ref'] else 0 for row in sec]
        ax.step(edges, np.r_[values, values[-1]], where='post', color=color,
                label=axis.upper(), linewidth=1.5)
    for i, row in enumerate(sec):
        if row['section_type'] in (0, 1):
            ax.axvspan(edges[i], edges[i+1], alpha=.12,
                       color='purple' if row['section_type']==0 else 'orange')
    # Exclude the long final TR delay from this encoding detail view.
    ax.set(xlim=(0, edges[-2]+.2), ylim=(-1.05, 1.05), xlabel='Programmed time (ms)',
           ylabel='Normalized gradient', title='First scan: connected XYZ gradient preview (RF / RX shaded)')
    ax.legend(loc='upper right', ncols=3)
    ax.grid(alpha=.2)
    note = fig.add_subplot(gs[2, :]); note.axis('off')
    quality_note = (f"Map error {metrics['demo_rmse_hz']:.2f} Hz RMS on valid tube pixels; "
                    f"tube coverage {metrics['demo_signal_mask_tube_fraction']:.1%}; "
                    f"RMS displacement {metrics['demo_rms_displacement_mm']:.3f} mm."
                    if valid else f"Quality: {metrics['quality_status']}; RMS apparent displacement {metrics['demo_rms_displacement_mm']:.2f} mm.")
    note.text(0, 1, f"{p['rf_tx_mhz']:g} MHz | {p['demo_mixed_rms_ppm']:g} ppm RMS = {metrics['demo_truth_rms_hz']:.0f} Hz RMS | "
              f"{p['tube_diameter_mm']:g} mm tube | XY limit {p['xy_max_gradient_ut_per_mm']:g} uT/mm\n"
              f"TE {meta['te1_ms']:g}/{meta['te2_ms']:g} ms | {meta['scan_count']} separate scans | "
              f"phase interval +/-{meta['unambiguous_hz']:.0f} Hz | ADC Nyquist +/-{meta['adc_nyquist_hz']:.1f} Hz\n"
              f"{quality_note}\n"
              "No slice selection; Z-uniform simulation. Subvoxel convergence is qualified separately. No FPGA accessed.",
              va='top', fontsize=10, linespacing=1.7)
    fig.suptitle(f'v3.9 local B0 feasibility review — {p["rf_tx_mhz"]:g} MHz, {p["demo_mixed_rms_ppm"]:g} ppm RMS', fontsize=16)
    target = folder / 'physics_review.png'
    fig.savefig(target, dpi=150)
    print(target.resolve())


if __name__ == '__main__':
    main(sys.argv[1])
