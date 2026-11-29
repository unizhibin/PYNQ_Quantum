"""Check this deployment without loading an overlay or writing registers."""
import argparse
import hashlib
import importlib
import importlib.util
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parent


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--board', action='store_true', help='Also require the PYNQ package and sufficient free RAM.')
    args = parser.parse_args()
    report = {'passed': False, 'hardware_access': False, 'python': sys.version.split()[0]}
    try:
        if sys.version_info < (3, 10):
            raise RuntimeError('This software requires Python 3.10 or newer.')
        metadata = json.loads((ROOT / 'VERSION.json').read_text(encoding='utf-8'))
        report['version'] = metadata['version']
        manifest = json.loads((ROOT / 'verification/release_manifest.json').read_text(encoding='utf-8'))
        for name, expected in manifest.items():
            path = (ROOT / name).resolve()
            if not path.is_relative_to(ROOT) or not path.is_file() or sha256(path) != expected:
                raise RuntimeError(f'Missing or modified release file: {name}')
        report['verified_files'] = len(manifest)
        overlay = json.loads((ROOT / 'overlay_manifest.json').read_text(encoding='utf-8'))
        for suffix, entry in overlay['artifacts'].items():
            path = ROOT / 'src_v3_9' / f'Unified_NMR_v2.0.{suffix}'
            if sha256(path) != entry['sha256']:
                raise RuntimeError(f'Overlay checksum mismatch: {path.name}')
        packages = ('numpy', 'scipy', 'pandas', 'matplotlib', 'ipywidgets', 'plotly', 'IPython')
        report['packages'] = {}
        for name in packages:
            module = importlib.import_module(name)
            report['packages'][name] = getattr(module, '__version__', 'available')
        # Plotly 6 also needs anywidget; constructing the actual widget checks this.
        from src_v3_9.gui_plot_panel import PlotPanel
        from src_v3_9.runtime_resources import close_widget_tree, memory_snapshot, ensure_memory_budget, MIB
        panel = PlotPanel()
        close_widget_tree(panel.widget)
        report['figure_widget'] = 'created and closed'
        report['memory'] = memory_snapshot()
        report['pynq_available'] = importlib.util.find_spec('pynq') is not None
        if args.board:
            if not report['pynq_available']:
                raise RuntimeError('PYNQ is unavailable in this Python environment. Select the board PYNQ kernel.')
            ensure_memory_budget(128 * MIB, label='Board preflight')
        report['passed'] = True
    except Exception as exc:
        report['error'] = f'{type(exc).__name__}: {exc}'
    print(json.dumps(report, indent=2))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
