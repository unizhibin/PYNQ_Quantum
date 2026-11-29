"""Reproduce this local scenario's numerical, noise and export checks; no FPGA."""
from pathlib import Path
import json
import sys

import numpy as np

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from src_v3_9 import b0_mapping as engine
from src_v3_9.gui_b0_mapping_panel import B0MappingPanel


def main():
    folder = BASE / 'verification/b0_10mhz_10ppm_50utmm_demo'
    report = json.loads((folder / 'report.json').read_text(encoding='utf-8'))
    params = report['params']
    assert params['rf_tx_mhz'] == params['rf_rx_mhz'] == 10
    assert params['demo_mixed_rms_ppm'] == 10
    assert params['xy_max_gradient_ut_per_mm'] == 50
    plan = engine.build_mapping_plan(params)
    engine.validate_mapping_plan(plan)
    contract = json.loads((folder / 'mapping_contract.json').read_text(encoding='utf-8'))
    assert len(contract['sequence_files']) == len(plan['sequences']) == 32
    for name, expected in zip(contract['sequence_files'], plan['sequences']):
        assert json.loads((folder / name).read_text(encoding='utf-8')) == expected
    max_moment = max(float(np.max(np.abs(t['final_moment_per_mm']))) for t in plan['trajectories'])
    assert max_moment < 1e-10
    # The public import reconstructs from complex data, independently of simulator truth.
    panel = B0MappingPanel()
    imported = panel.load_mapping_bytes((folder / 'mapping_data.npz').read_bytes())
    with np.load(folder / 'mapping_data.npz', allow_pickle=False) as arrays:
        assert np.array_equal(imported['mask'], arrays['mask'])
        assert np.allclose(imported['field_hz'], arrays['field_hz'], equal_nan=True)
    convergence = engine.subvoxel_convergence(params, factors=(32, 64, 128))
    last_change = convergence['rows'][-1]['relative_change_from_previous']
    # A stated numerical-resolution criterion for this scenario, not hardware certification.
    numerical_check = {'relative_kspace_tolerance': .01,
                       'relative_change_64_to_128': last_change,
                       'passes_tolerance': last_change < .01}
    seeds = []
    for seed in (0, 1, 2):
        result = engine.simulate_mapping(dict(params, seed=seed))
        m = result['metrics']
        seeds.append({key: m[key] for key in ('demo_rmse_hz', 'demo_signal_mask_tube_fraction',
                     'demo_fold_fraction', 'demo_receiver_frequency_alias_fraction') } | {'seed': seed})
    m = report['metrics']
    checks = {
        'truth_100_hz_rms': abs(m['demo_truth_rms_hz'] - 100) < 1e-9,
        'less_than_half_pixel_rms_displacement': m['demo_rms_displacement_mm'] < .25,
        'no_model_readout_folding': m['demo_fold_fraction'] == 0,
        'no_model_adc_alias': m['demo_receiver_frequency_alias_fraction'] == 0,
        'at_least_95_percent_tube_coverage': m['demo_signal_mask_tube_fraction'] >= .95,
        'field_rmse_below_15_hz_on_valid_tube_pixels': m['demo_rmse_hz'] < 15,
        'noise_seeds_meet_same_coverage_and_rmse': all(
            row['demo_signal_mask_tube_fraction'] >= .95 and row['demo_rmse_hz'] < 15 for row in seeds),
        'numerical_resolution_check': numerical_check['passes_tolerance'],
        'exported_scans_and_reimported_map_match': True,
    }
    output = dict(scenario=params, checks=checks, all_checks_passed=all(checks.values()),
        max_final_gradient_moment_per_mm=max_moment, baseline_metrics=m,
        convergence=convergence, numerical_resolution_check=numerical_check, noise_seed_checks=seeds,
        fpga_accessed=False, shim_dacs_written=False,
        scope='One synthetic mixed field and specified noise; no physical hardware accuracy certification. RMS field error is a measurement error, not a post-shimming residual.')
    (folder / 'validation.json').write_text(json.dumps(output, indent=2)+'\n', encoding='utf-8')
    print(json.dumps(dict(checks=checks, numerical=numerical_check, noise_seeds=seeds), indent=2))
    assert output['all_checks_passed'], checks


if __name__ == '__main__':
    main()
