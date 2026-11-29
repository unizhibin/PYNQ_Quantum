"""Host-only contract tests. No PYNQ import, FPGA download or physical I/O."""
import ast
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings

os.environ.setdefault('MPLBACKEND', 'Agg')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src_v3_9 import fpga_mri as m, core_api, gui_sequence_panel as panel, mri_overlay


class FakeIP:
    # Literal hardware contract, independent of driver constants.
    fields = (0x0C, 0x10, 0x14, 0x28, 0x2C, 0x30, 0x34, 0x38,
              0x54, 0x58, 0x5C, 0x60, 0x64, 0x68, 0x7C)

    def __init__(self):
        self.reg = {0: 0, 0x44: 2, 0x48: 2048, 0x4C: 15}
        self.ram, self.writes, self.commits = {}, [], []
        self.corrupt = False

    def write(self, addr, value):
        assert 0 <= addr < 128 and addr % 4 == 0
        assert isinstance(value, int) and 0 <= value < 2**32
        self.writes.append((addr, value))
        self.reg[addr] = value
        if addr == 0x6C:
            assert self.reg[0] == 0, 'Commit while enabled'
            sid = self.reg[8]
            self.ram[sid] = tuple(self.reg[a] for a in self.fields)
            self.commits.append(sid)

    def read(self, addr):
        if addr == 0x78:
            return self.ram[self.reg[0x70]][self.reg[0x74]] ^ int(self.corrupt)
        return self.reg.get(addr, 0)


def fixture():
    sections = {}
    for i in range(4):
        sections[f's{i}'] = dict(section_id=i, section_type=2 if i in (0, 3) else i-1,
            delay=5.25, mux=i % 2, phase_ch0=180, frequency_ch0=7.5,
            phase_ch1=90, frequency_ch1=1.25, rstn=1,
            x_gradient=100+i, y_gradient=200+i, z_gradient=300+i,
            x_ref=400+i, y_ref=500+i, z_ref=600+i, trigger_mode=i)
    return dict(ExpConfig=dict(nr_sections=4, start_repeat_pointer=1,
                end_repeat_pointer=2, cycle_repetition_number=2,
                experiment_repetition_number=1), SectionConfig=sections)


def obj(ip, data=None):
    return core_api.sequence_object_from_dict(ip, data or fixture(), '')


class PulseGenTests(unittest.TestCase):
    def test_complete_records_exact_scaling_and_commit_order(self):
        ip = FakeIP(); seq = obj(ip).program()
        self.assertEqual(ip.commits, [0, 1, 2, 3])
        self.assertEqual(ip.ram[1], (0,525,1,2147483648,257697000,1073741824,
                                    42949500,1,101,201,301,401,501,601,1))
        for pos, (addr, _) in enumerate(ip.writes):
            if addr == 0x6C:
                self.assertEqual([a for a, _ in ip.writes[pos-16:pos]], [8, *FakeIP.fields])
        self.assertEqual(ip.reg[0], 0)
        self.assertTrue(seq.load_summary['verified'])
        seq.start_sequence(); self.assertEqual(ip.reg[0], 1)
        seq.stop_sequence(); self.assertEqual(ip.reg[0], 0)

    def test_missing_trigger_resets_stale_staging(self):
        d = fixture(); del d['SectionConfig']['s2']['trigger_mode']
        ip = FakeIP(); obj(ip,d).program()
        self.assertEqual(ip.ram[2][14], 0)

    def test_invalid_input_never_writes_hardware(self):
        mutations = [
            lambda d: d['SectionConfig']['s1'].pop('x_ref'),
            lambda d: d['SectionConfig']['s1'].update(trigger_mode=4),
            lambda d: d['SectionConfig']['s1'].update(delay=0.03),
            lambda d: d['SectionConfig']['s1'].update(delay=1e308),
            lambda d: d['SectionConfig']['s1'].update(delay=float('nan')),
            lambda d: d['SectionConfig']['s1'].update(frequency_ch0=float('inf')),
            lambda d: d['SectionConfig']['s1'].update(frequency_ch0=1e308),
            lambda d: d['SectionConfig']['s1'].update(frequency_ch0=-1),
            lambda d: d['SectionConfig']['s1'].update(x_gradient=4096),
            lambda d: d['SectionConfig']['s1'].update(x_gradient=-1),
            lambda d: d['SectionConfig']['s1'].update(x_ref=0.5),
            lambda d: d['SectionConfig']['s1'].update(section_id=0),
            lambda d: d['SectionConfig']['s1'].update(section_id=1.5),
            lambda d: d['SectionConfig']['s1'].update(rstn=True),
            lambda d: d['SectionConfig']['s1'].update(gradient_sweep_flag=8),
            lambda d: d['ExpConfig'].update(nr_sections=2049),
            lambda d: d['ExpConfig'].update(cycle_repetition_number=0),
            lambda d: d['ExpConfig'].update(experiment_repetition_number=2**32),
            lambda d: d['ExpConfig'].update(end_repeat_pointer=3),
            lambda d: d['ExpConfig'].update(start_repeat_pointer=3),
        ]
        for mutation in mutations:
            with self.subTest(mutation=mutations.index(mutation)):
                d=fixture(); mutation(d); ip=FakeIP()
                with self.assertRaises(ValueError): obj(ip,d).program()
                self.assertEqual(ip.writes, [])

    def test_inactive_legacy_migration_preserves_words(self):
        d=fixture(); expected=copy.deepcopy(d)
        d['ExpConfig']['gradient_y_sweep_step']=32
        for s in d['SectionConfig'].values():
            s.update(gradient_sweep_flag=0,y_sweep_offset=50,y_sweep_step_size=-3)
        with self.assertWarns(UserWarning): actual=m.normalize_sequence(d)
        self.assertEqual(actual,expected)
        self.assertIn('gradient_y_sweep_step',d['ExpConfig'])

    def test_duplicate_json_keys_rejected(self):
        with self.assertRaisesRegex(ValueError,'Duplicate JSON key'):
            m.loads_sequence('{"ExpConfig":{},"ExpConfig":{},"SectionConfig":{}}')

    def test_old_overlay_and_read_errors_fail_before_writes(self):
        for reg,value in ((0x4C,18),(0x48,1024),(0x44,1)):
            ip=FakeIP(); ip.reg[reg]=value
            with self.assertRaises(RuntimeError):obj(ip).program()
            self.assertEqual(ip.writes,[])
        ip=FakeIP()
        def broken(addr):raise OSError('bus failed')
        ip.read=broken
        with self.assertRaises(OSError):obj(ip).program()
        self.assertEqual(ip.writes,[])

    def test_readback_failure_blocks_old_and_new_objects(self):
        ip=FakeIP(); old=obj(ip).program(); ip.corrupt=True; new=obj(ip)
        with self.assertRaisesRegex(RuntimeError,'readback mismatch'):new.program()
        self.assertEqual(ip.reg[0],0)
        for seq in (old,new):
            with self.assertRaises(RuntimeError):seq.start_sequence()

    def test_later_full_program_invalidates_old_object(self):
        ip=FakeIP(); old=obj(ip).program(); new=obj(ip).program()
        self.assertFalse(old.is_programmed); self.assertTrue(new.is_programmed)
        with self.assertRaises(RuntimeError):old.start_sequence()

    def test_mutated_sequence_must_be_reprogrammed(self):
        ip=FakeIP(); seq=obj(ip).program()
        section = seq.SecList[1]
        section[section[:, 0] == 'delay', 1] = 6.25
        with self.assertRaises(RuntimeError):seq.start_sequence()

    def test_patch_updates_only_target_and_invalidates_cache(self):
        ip=FakeIP(); old=obj(ip).program(); before=copy.deepcopy(ip.ram)
        d=fixture();d['SectionConfig']['s2']['trigger_mode']=3
        self.assertEqual(core_api.write_one_section(ip,d,'s2',''),2)
        self.assertEqual(ip.ram[2][-1],3)
        for sid in (0,1,3):self.assertEqual(ip.ram[sid],before[sid])
        self.assertFalse(old.is_programmed)
        self.assertEqual(ip.commits,[0,1,2,3,2])

    def test_patch_rejects_changed_globals(self):
        ip=FakeIP(); obj(ip).program(); ip.writes.clear()
        d=fixture();d['ExpConfig']['cycle_repetition_number']=3
        with self.assertRaisesRegex(RuntimeError,'full sequence'):
            core_api.write_one_section(ip,d,1,'')
        self.assertEqual(ip.writes,[])

    def test_readback_and_status(self):
        ip=FakeIP();obj(ip).program()
        self.assertEqual(core_api.pulse_gen_section_word(ip,3,'trigger_mode'),3)
        for word in (-1,15,1.5):
            with self.assertRaises(ValueError):core_api.pulse_gen_section_word(ip,0,word)
        ip.reg[0x3C]=0xFFFF0001;ip.reg[0x40]=0xFFFF0000
        snap=core_api.pulse_gen_register_snapshot(ip)
        self.assertEqual((snap['busy'],snap['data_ready']),(1,0))

    def test_unordered_section_arrays_are_sorted(self):
        ip=FakeIP();seq=obj(ip);seq.SecList.reverse();seq.program()
        self.assertEqual(ip.commits,[0,1,2,3])
        result=seq.write_one_Section(1)
        self.assertEqual(int(result.section_id),1)

    def test_minimum_and_phase_wrap(self):
        s=fixture()['SectionConfig']['s1'];s.update(delay=.05,phase_ch0=360,phase_ch1=-90)
        words=m.section_words(s)
        self.assertEqual((words[1],words[3],words[5]),(5,0,3221225472))

    def test_all_bundled_sequences_and_builders(self):
        files=list((ROOT/'src_v3_9/Sequences').rglob('*.txt'))
        self.assertGreater(len(files), 0)
        for p in files:
            with self.subTest(file=p.name):
                e,s=m.parse_json(p);seq=m.MRI_Sequence(FakeIP(),e,s).program()
                self.assertTrue(seq.is_programmed)
        for d in (panel.build_fid_json(10,20,1000,7.5),
                  panel.build_cpmg_json(1,2000,10,20,100,7.5),
                  panel.build_cpmg_json(8,2000,10,20,100,7.5)):
            obj(FakeIP(),d).program()

    def test_plot_contains_explicit_triggers(self):
        figure=core_api.render_pulse_view(fixture(),'',show=False)
        self.assertEqual(len(figure.axes),6)
        self.assertEqual(figure.axes[-1].get_ylabel(),'Modulation trigger')
        timeline=panel.build_timeline_figure(fixture())
        self.assertTrue(any('Trigger: 3' in str(t.hovertemplate) for t in timeline.data))

    def test_hwh_pair_and_manifest(self):
        bit=ROOT/'src_v3_9/Unified_NMR_v2.0.bit'
        mri_overlay._validate_hwh(str(bit))
        manifest=json.loads((ROOT/'overlay_manifest.json').read_text())
        for ext,entry in manifest['artifacts'].items():
            self.assertEqual(hashlib.sha256(bit.with_suffix('.'+ext).read_bytes()).hexdigest(),entry['sha256'])
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'test.bit';p.touch()
            with self.assertRaises(FileNotFoundError):mri_overlay._validate_hwh(str(p))
            p.with_suffix('.hwh').write_text('<ROOT><MODULE INSTANCE="fpga_pulse_generator_0" VLNV="old:3.4"/></ROOT>')
            with self.assertRaises(RuntimeError):mri_overlay._validate_hwh(str(p))

    def test_python_and_notebook_code_compiles(self):
        for p in (ROOT/'src_v3_9').glob('*.py'):ast.parse(p.read_text(encoding='utf8'),str(p))
        for p in ROOT.glob('*.ipynb'):
            for i,c in enumerate(json.loads(p.read_text(encoding='utf8'))['cells']):
                if c['cell_type']=='code':
                    source=''.join(c['source'])
                    ast.parse(source,f'{p.name}:cell{i}')

    @patch('IPython.display.display')
    @patch('IPython.display.clear_output')
    def test_gui_json_file_and_quick_config_paths(self, _clear, _display):
        ip=FakeIP()
        def apply(data):
            obj(ip,data).program()
            return 'Verified.'
        gui=panel.SequencePanel(apply_sequence_callback=apply)
        gui.json_editor.value=json.dumps(fixture())
        gui._on_json_validate(None)
        self.assertEqual(ip.ram[3][14],3)
        self.assertIn('Verified',gui.json_status.value)
        gui._load_sequence_file(str(ROOT/'src_v3_9/Sequences/FID.txt'))
        self.assertEqual(len(gui.get_current_sequence()['SectionConfig']),14)
        gui._on_generate(None)
        self.assertTrue(all(s['trigger_mode']==0 for s in gui.get_current_sequence()['SectionConfig'].values()))
        before=len(ip.writes)
        d=fixture();d['SectionConfig']['s1']['gradient_sweep_flag']=1
        gui.json_editor.value=json.dumps(d)
        with self.assertRaises(ValueError):gui._on_json_validate(None)
        self.assertEqual(len(ip.writes),before)

    def test_acquisition_rejects_stale_object_before_dma(self):
        ip=FakeIP();sequence=obj(ip).program()
        hw=mri_overlay.MRIOverlay();hw.pulse_gen=ip
        def unexpected():raise AssertionError('DMA must not be armed')
        hw._ensure_dma=unexpected
        obj(ip).program()
        with self.assertRaises(RuntimeError):hw.acquire(sequence,1,10)

    def test_acquisition_metadata_matches_programmed_ram(self):
        from types import SimpleNamespace
        from src_v3_9.experiment_control import ExperimentConfig
        ip=FakeIP();sequence=obj(ip).program();d=fixture()
        d['SectionConfig']['s2']['delay']=100
        with self.assertRaisesRegex(RuntimeError,'differs from programmed RAM'):
            core_api.acquire_preprogrammed_scan(SimpleNamespace(pulse_gen=ip),sequence,d,
                ExperimentConfig.from_clock_div(10),fallback_samples=10)


if __name__=='__main__':unittest.main(verbosity=2)
