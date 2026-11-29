"""Physics-aware host validation for constrained paired-GRE B0 mapping."""
from copy import deepcopy
from pathlib import Path
import json
import ast
import sys
import threading
import numpy as np
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src_v3_9 import b0_mapping as b
from src_v3_9 import fpga_mri


HISTORICAL_40MHZ = dict(rf_tx_mhz=40., rf_rx_mhz=40., demo_mixed_rms_ppm=40.,
                        xy_max_gradient_ut_per_mm=10., dwell_us=320.,
                        te1_ms=8., te2_ms=8.05, pe_us=2500.)


def small(**extra):
    return dict(matrix_x=8, matrix_y=8, subvoxel_factor=1, demo_mixed_rms_ppm=0,
                **extra)


def test_default_hardware_constraints_and_scan_schedule():
    plan=b.build_mapping_plan(); p=plan['params'];m=plan['metadata']
    assert p['rf_tx_mhz']==10
    assert p['tube_diameter_mm']==5
    assert m['sample_field_rms_hz']==100
    assert m['scan_count']==32
    assert m['xy_max_gradient_ut_per_mm']==50
    assert m['z_max_gradient_ut_per_mm']==100 and not m['z_encoding_used']
    assert m['gradient_hz_per_mm_dac']==pytest.approx(50*42.577478461/2047)
    assert m['readout_gradient_ut_per_mm']<50
    assert m['readout_dac_delta']==1878
    assert m['te1_ms']==pytest.approx(1.7)
    assert m['te2_ms']==pytest.approx(1.9)
    assert m['unambiguous_hz']==pytest.approx(2500)
    assert m['adc_nyquist_hz']==pytest.approx(7812.5)
    assert m['expected_rms_displacement_mm']==pytest.approx(.0512,abs=.0001)
    assert not m['geometry_precondition_limited']
    for i,schedule in enumerate(plan['scan_schedule']):
        assert schedule['pe_index']==i//2
        assert schedule['echo_index']==i%2
        assert schedule['te_ms']==pytest.approx([1.7,1.9][i%2])


def test_paired_explicit_gradients_and_independent_area_integration():
    plan=b.build_mapping_plan()
    for i,(seq,trajectory) in enumerate(zip(plan['sequences'],plan['trajectories'])):
        sections=seq['SectionConfig']; reset=sections['StartReset']
        assert reset['section_type']==2 and reset['rstn']==0
        assert all(reset[f'{a}_{kind}']==0 for a in 'xyz' for kind in ['gradient','ref'])
        assert sum(s['section_type']==0 for s in sections.values())==1
        assert sum(s['section_type']==1 for s in sections.values())==1
        area={a:0.0 for a in 'xy'};before=None
        for sec in sections.values():
            assert len(fpga_mri.section_words(sec))==15
            if sec['section_type']==1:before=dict(area)
            for a in 'xy':
                assert abs(sec[f'{a}_gradient']-sec[f'{a}_ref'])<=2047
                area[a]+=(sec[f'{a}_gradient']-sec[f'{a}_ref'])*(int(sec['delay']*100)/100)
        assert area==pytest.approx(dict(x=0,y=0),abs=1e-7)
        assert before['x']==pytest.approx(-1878*16*64/2)
        assert np.allclose(trajectory['final_moment_per_mm'],0)
        if i%2:
            assert np.allclose(trajectory['k_per_mm'],plan['trajectories'][i-1]['k_per_mm'])


def test_actual_te_and_adc_quantization():
    plan=b.build_mapping_plan(small(te1_ms=8.123456,te2_ms=8.173457,dwell_us=320.01))
    m=plan['metadata']
    assert m['adc_clock_div']==32001
    assert abs(m['te1_ms']-8.123456)<.00002
    assert abs(m['te2_ms']-8.173457)<.00002
    assert np.diff(plan['kx_per_mm'])==pytest.approx(np.full(7,1/m['fov_x_mm']))
    assert np.allclose(plan['sample_times_s'][1]-plan['sample_times_s'][0],m['delta_te_ms']*.001)
    for seq in plan['sequences']:
        assert sum(int(s['delay']*100) for s in seq['SectionConfig'].values())/1e5==pytest.approx(100)


def test_optional_dual_echo_mode_requires_real_rewind_time():
    with pytest.raises(ValueError,match='WaitTE2'):
        b.build_mapping_plan({'acquisition_mode':'dual_gre'})
    plan=b.build_mapping_plan(small(acquisition_mode='dual_gre',te2_ms=14))
    assert len(plan['sequences'])==8
    assert all(sum(s['section_type']==1 for s in seq['SectionConfig'].values())==2 for seq in plan['sequences'])
    assert np.allclose(plan['trajectories'][0]['k_per_mm'][0],plan['trajectories'][0]['k_per_mm'][1])


def test_independent_complex_fourier_oracle():
    plan=b.build_mapping_plan(small());nx=ny=8
    x=(np.arange(nx)-nx//2)*plan['metadata']['fov_x_mm']/nx
    y=(np.arange(ny)-ny//2)*plan['metadata']['fov_y_mm']/ny
    xx,yy=np.meshgrid(x,y);field=-17+.2*xx-.1*yy
    phase=.4+.03*xx;rho=.8+.1*np.cos(xx)
    data=np.zeros((2,ny,nx),complex)
    for e,te in enumerate([plan['metadata']['te1_ms']*.001,plan['metadata']['te2_ms']*.001]):
        image=rho*np.exp(1j*(phase+2*np.pi*field*te))
        for j,ky in enumerate(plan['ky_per_mm']):
            for i,kx in enumerate(plan['kx_per_mm']):
                data[e,j,i]=np.sum(image*np.exp(-2j*np.pi*(kx*xx+ky*yy)))/(nx*ny)
    result=b.reconstruct_b0(data,plan)
    assert result['mask'].all()
    assert result['field_hz']==pytest.approx(field,abs=1e-8)
    assert result['metrics']['slope_x_hz_per_mm']==pytest.approx(.2,abs=1e-8)


@pytest.mark.parametrize('offset',[27.,-38.])
def test_uniform_frequency_sign_and_local_decay(offset):
    result=b.simulate_mapping(small(demo_noise=0,demo_offset_hz=offset,
        demo_gx_hz_per_mm=0,demo_gy_hz_per_mm=0,demo_curvature_hz_per_mm2=0))
    assert result['metrics']['mean_hz']==pytest.approx(offset,abs=1e-8)
    expected=np.exp(-result['plan']['metadata']['delta_te_ms']/result['plan']['params']['demo_t2star_ms'])
    ratio=np.abs(result['images'][1][result['mask']]/result['images'][0][result['mask']])
    assert np.allclose(ratio,expected,atol=1e-10)


def test_historical_40mhz_severe_field_remains_a_failed_quantitative_map():
    result=b.simulate_mapping(HISTORICAL_40MHZ);m=result['metrics']
    assert m['demo_truth_rms_ppm']==pytest.approx(40,abs=1e-10)
    assert m['demo_truth_rms_hz']==pytest.approx(1600,abs=1e-8)
    assert m['demo_fold_fraction']>.5
    assert m['demo_receiver_frequency_alias_fraction']>.1
    assert m['demo_rms_displacement_mm']>4
    assert m['valid_map'] is False
    assert m['quality_status'] in ['failed_signal','geometry_limited']
    assert m['demo_signal_mask_tube_fraction']<.5
    assert result['object_mask'].any()
    assert np.isfinite(result['truth_hz'][result['object_mask']]).all()
    assert any('diagnostic' in note.lower() for note in result['annotations'])
    assert any('1 degree' in note for note in result['annotations']) or m['quality_status']=='failed_signal'


def test_underresolved_subvoxels_are_not_claimed_accurate():
    result=b.simulate_mapping(dict(HISTORICAL_40MHZ,subvoxel_factor=4,demo_noise=0))
    assert result['metrics']['quality_status']=='numerical_resolution_limited'
    assert result['metrics']['demo_max_isochromat_phase_step_rad']>np.pi
    assert result['metrics']['valid_map'] is False
    report=b.subvoxel_convergence(dict(HISTORICAL_40MHZ,subvoxel_factor=4),factors=(4,8))
    assert not report['converged']
    assert report['rows'][1]['relative_change_from_previous']>1


def test_subvoxel_linear_dephasing_matches_analytic_sinc():
    # Independent exact voxel integral: this catches the false coherence/sign
    # produced by treating 4 subvoxels as adequate at 40 ppm/40 MHz.
    width,slope,te=.5,1280.,.008
    exact=np.sinc(slope*width*te)
    estimates=[]
    for n in [4,16,32,64]:
        coords=((np.arange(n)+.5)/n-.5)*width
        estimates.append(np.mean(np.exp(2j*np.pi*slope*coords*te)).real)
    assert estimates[0]>0 and exact<0
    assert abs(estimates[-1]-exact)<abs(estimates[-2]-exact)<abs(estimates[1]-exact)
    assert abs(estimates[-1]-exact)<.0003


@pytest.mark.parametrize('params,match',[
 ({'dwell_us':320.001},'ADC clocks'),({'dwell_us':40},'full-scale'),
 ({'te1_ms':1},'WaitTE1'),({'tr_ms':1},'TRRecovery'),
 ({'reference_dac':20},'DAC range'),({'gradient_guard_us':4.99},'gradient_guard_us'),
 ({'matrix_y':9},'even'),({'not_a_parameter':1},'Unknown'),
 ({'rf_tx_mhz':float('nan')},'rf_tx_mhz'),({'subvoxel_factor':64,'matrix_x':64},'isochromats'),
 ({'tube_diameter_mm':8},'Tube'),({'acquisition_mode':'invented'},'acquisition_mode')])
def test_invalid_plans_rejected(params,match):
    with pytest.raises(ValueError,match=match):b.build_mapping_plan(params)


@pytest.mark.parametrize('seed',range(3))
def test_pure_noise_rejected_without_fabricated_fit(seed):
    plan=b.build_mapping_plan(small());rng=np.random.default_rng(seed)
    data=rng.normal(size=(2,8,8))+1j*rng.normal(size=(2,8,8))
    with pytest.raises(ValueError,match='signal-to-noise'):b.reconstruct_b0(data,plan)
    result=b.reconstruct_b0(data,plan,allow_diagnostics=True)
    assert not result['metrics']['valid_map']
    assert result['metrics']['quality_status']=='failed_signal'
    assert np.isnan(result['field_hz']).all()
    assert np.isfinite(result['magnitude']).all()


def test_absent_echo_and_noncomplex_data_rejected():
    plan=b.build_mapping_plan(small())
    with pytest.raises(ValueError,match='complex'):b.reconstruct_b0(np.ones((2,8,8)),plan)
    with pytest.raises(ValueError,match='No usable'):b.reconstruct_b0(np.zeros((2,8,8),complex),plan)


@pytest.mark.parametrize('key',['delta_te_ms','te1_ms','te2_ms','fov_x_mm','fov_y_mm','sample_dwell_us'])
def test_forged_plan_metadata_rejected(key):
    plan=b.build_mapping_plan(small());plan['metadata'][key]*=1.1
    with pytest.raises(ValueError,match='metadata'):b.reconstruct_b0(np.ones((2,8,8),complex),plan)


def test_modified_samples_sections_and_schedule_rejected():
    for mutation in ['times','sections','schedule','ky']:
        plan=b.build_mapping_plan(small())
        if mutation=='times':plan['sample_times_s'][1]+=.0001
        elif mutation=='sections':plan['sequences'][0]['SectionConfig']['Echo1']['x_gradient']+=1
        elif mutation=='schedule':plan['scan_schedule'][0]['echo_index']=1
        else:plan['ky_per_mm'][:]=0
        with pytest.raises(ValueError):b.reconstruct_b0(np.ones((2,8,8),complex),plan)


def test_cancel_export_and_protection(tmp_path):
    event=threading.Event();events=[]
    def progress(item):events.append(item);event.set()
    with pytest.raises(b.MappingCancelled):b.simulate_mapping(small(),progress=progress,cancel=event)
    assert len(events)==1
    plan=b.build_mapping_plan(small());paths=b.export_mapping_plan(plan,tmp_path)
    assert len(paths)==16 and 'paired_gre' in paths[0]
    metadata=json.loads((tmp_path/'mapping_manifest.json').read_text())
    assert len(metadata['scan_schedule'])==16
    with pytest.raises(FileExistsError):b.export_mapping_plan(plan,tmp_path)
    for path in paths:fpga_mri.normalize_sequence(json.loads(Path(path).read_text()))


def test_short_rf_has_neutral_guard_before_gradient_change():
    plan=b.build_mapping_plan(small(rf_us=1))
    seq=plan['sequences'][0]['SectionConfig']
    assert seq['Excitation']['delay']==1
    assert seq['PostRFGuard']['delay']>=5


def test_unsupported_z_and_hardware_loop_rejected():
    plan=b.build_mapping_plan(small());seq=plan['sequences'][0]
    seq['ExpConfig']['cycle_repetition_number']=2
    with pytest.raises(ValueError,match='single-pass'):b.sequence_trajectory(seq,plan['params'])
    seq['ExpConfig']['cycle_repetition_number']=1
    seq['SectionConfig']['Echo1']['z_gradient']+=1
    with pytest.raises(ValueError,match='Z encoding'):b.sequence_trajectory(seq,plan['params'])


def test_defaults_match_the_previously_validated_parameter_file():
    path=Path(__file__).resolve().parents[1]/'verification/b0_10mhz_10ppm_50utmm_params.txt'
    params={}
    for node in ast.parse(path.read_text()).body:
        params[node.targets[0].id]=ast.literal_eval(node.value)
    assert b.DEFAULT_PARAMS==params


def test_blocked_default_preserves_verified_full_array_complex_signal():
    # This artifact was acquired by the prior full-array integration, before
    # memory blocking. It checks the complete default physics result independently.
    path=Path(__file__).resolve().parents[1]/'verification/b0_10mhz_10ppm_50utmm_demo/mapping_data.npz'
    with np.load(path,allow_pickle=False) as archive:
        expected=archive['kspace'].copy()
    actual=b.simulate_mapping()
    assert np.allclose(actual['kspace'],expected,rtol=2e-12,atol=1e-14)
    assert actual['metrics']['demo_fold_fraction']==0
    assert actual['metrics']['demo_truth_rms_hz']==pytest.approx(100,abs=1e-10)
    assert actual['metrics']['simulation_isochromats']==1048576
    assert actual['metrics']['simulation_max_block_cells']<=32768
    assert actual['metrics']['simulation_estimated_peak_bytes']<48*1024**2


def test_block_boundaries_preserve_signal_truth_and_gradient_diagnostics(monkeypatch):
    params=dict(small(),subvoxel_factor=8)
    reference=b.simulate_mapping(params)
    observed=[];original=b._shape_block
    def observe(xs,ys,p):
        observed.append(len(xs)*len(ys))
        return original(xs,ys,p)
    monkeypatch.setattr(b,'_MAX_BLOCK_CELLS',256)
    monkeypatch.setattr(b,'_shape_block',observe)
    actual=b.simulate_mapping(params)
    assert max(observed)<=256
    assert np.allclose(actual['kspace'],reference['kspace'],rtol=1e-12,atol=1e-14)
    assert np.allclose(actual['truth_hz'],reference['truth_hz'],equal_nan=True,rtol=1e-12,atol=1e-12)
    for key in ['demo_max_abs_slope_over_read_gradient','demo_max_isochromat_phase_step_rad',
                'demo_fold_fraction','demo_receiver_frequency_alias_fraction','demo_truth_rms_hz']:
        assert actual['metrics'][key]==pytest.approx(reference['metrics'][key],abs=1e-11)


def test_low_memory_fails_before_spatial_arrays(monkeypatch):
    from src_v3_9 import runtime_resources as resources
    monkeypatch.setattr(resources,'memory_snapshot',lambda:dict(available_bytes=100*1024**2))
    def unexpected(*args):
        raise AssertionError('Spatial integration must not allocate before resource admission.')
    monkeypatch.setattr(b,'_shape_block',unexpected)
    with pytest.raises(MemoryError,match='system reserve'):
        b.simulate_mapping()


def test_available_ram_drop_is_checked_between_blocks(monkeypatch):
    from src_v3_9 import runtime_resources as resources
    checks=[]
    def snapshot():
        checks.append(1)
        return dict(available_bytes=(1024 if len(checks)<3 else 100)*1024**2)
    monkeypatch.setattr(resources,'memory_snapshot',snapshot)
    with pytest.raises(MemoryError):b.simulate_mapping()
    assert len(checks)==3


@pytest.mark.parametrize('factor',[True,3,128.5,129,-1,'64'])
def test_unvalidated_integration_factor_cannot_bypass_budget(factor):
    with pytest.raises(ValueError,match='Integration factor'):
        b.estimate_peak_bytes(integration_factor=factor)


def test_estimate_scales_with_bounded_workspace_not_entire_spin_grid():
    estimates=[b.estimate_peak_bytes(integration_factor=n) for n in [32,64,128]]
    assert all(isinstance(n,int) for n in estimates)
    assert max(estimates)<48*1024**2
    # 4x more spins from 64 to 128 only increases the small partial/coordinate
    # buffers; it does not quadruple full-frame truth/evolution allocations.
    assert estimates[-1]<estimates[1]*1.1
    with pytest.raises(ValueError,match='isochromats'):
        b.estimate_peak_bytes(dict(small(),matrix_x=64,matrix_y=64),integration_factor=128)


def test_cancel_during_normalization_before_first_progress_event(monkeypatch):
    monkeypatch.setattr(b,'_MAX_BLOCK_CELLS',256)
    checks=[];events=[]
    def cancel():
        checks.append(1)
        return len(checks)>=4
    with pytest.raises(b.MappingCancelled):
        b.simulate_mapping(dict(small(),subvoxel_factor=8),cancel=cancel,progress=events.append)
    assert not events


def test_convergence_validates_every_factor_before_starting(monkeypatch):
    def unexpected(*args,**kwargs):
        raise AssertionError('No partial run should start for an invalid factors list.')
    monkeypatch.setattr(b,'_simulate_mapping',unexpected)
    with pytest.raises(ValueError,match='Integration factor'):
        b.subvoxel_convergence(factors=(32,3))
