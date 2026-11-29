"""Exercise all three standard GUI strategies with two physical FID demo rounds."""
from pathlib import Path
import argparse
import gc
import json
import logging
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ipywidgets.widgets.widget import _instances
from shim_demo import build_demo
from src_v3_9.runtime_resources import close_widget_tree, active_task


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-prefix', default='v3_9_3')
    args = parser.parse_args()
    log_path = ROOT / 'verification' / f'{args.output_prefix}_rounds_demo.log'
    handler = logging.FileHandler(log_path, encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(name)s %(message)s'))
    logger = logging.getLogger('autoshim')
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    baseline = len(_instances)
    reports = []
    for name in ('Golden Section', 'Nelder-Mead', 'Bounded Bayesian Optimization'):
        panel = build_demo(evaluations=3, rounds=2, strategy_name=name)
        try:
            started = time.monotonic()
            panel.run_shim_btn.click()
            worker = panel._shim_thread
            if worker is not None:
                worker.join(120)
                assert not worker.is_alive()
            assert active_task() is None
            assert panel.last_score is not None, panel.shim_status.value
            assert '2/2 rounds' in panel.shim_status.value
            figure = panel._score_fig
            assert list(figure.data[0].x) == list(range(1, len(figure.data[0].y)+1))
            annotations = [a.text for a in figure.layout.annotations]
            assert any('R1 ·' in text for text in annotations)
            assert any('R2 ·' in text for text in annotations)
            assert all('Round ' in text for text in figure.data[0].text)
            assert panel.shim_progress.value == 100
            assert 'Before / After Optimization' in panel._acceptance_result.value
            reports.append(dict(strategy=name, rounds=2, measurements=len(figure.data[0].y),
                final_t2star_ms=panel.last_score, final_dac=panel.get_dac_state()['current_dac'],
                annotations=annotations, elapsed_s=time.monotonic()-started))
        finally:
            close_widget_tree(panel.widget)
            panel = None
            gc.collect()
        assert len(_instances) == baseline
    logger.removeHandler(handler)
    handler.close()
    assert 'pynq' not in sys.modules
    result = dict(passed=True, board_tested=False, cases=reports,
                  widgets_before=baseline, widgets_after=len(_instances), log_file=str(log_path))
    (ROOT / 'verification' / f'{args.output_prefix}_rounds_validation.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
