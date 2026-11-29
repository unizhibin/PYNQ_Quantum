"""Launch or run the independent B0 mapping workflow without PYNQ or FPGA I/O."""
from __future__ import annotations

import argparse
import logging
from logging.handlers import RotatingFileHandler

from src_v3_9.gui_b0_workflow_panel import B0MappingPanel


def configure_logging(log_file=None):
    logger = logging.getLogger('b0mapping')
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
        handler.close()
    handlers = [logging.StreamHandler()]
    if log_file:
        handlers.append(RotatingFileHandler(log_file, maxBytes=2 * 1024 * 1024,
                                           backupCount=2, encoding='utf-8'))
    formatter = logging.Formatter('%(asctime)s %(levelname)s %(name)s %(message)s')
    for handler in handlers:
        handler.setFormatter(formatter)
        logger.addHandler(handler)


def build_demo():
    return B0MappingPanel()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, help='New output folder for sequences and mapping results.')
    parser.add_argument('--params', help='Path to name=value or JSON parameter prompt.')
    parser.add_argument('--log', default='b0_demo.log')
    args = parser.parse_args()
    configure_logging(args.log)
    panel = build_demo()
    try:
        if args.params:
            from pathlib import Path
            panel.parameter_prompt.value = Path(args.params).read_text(encoding='utf-8')
        panel._on_run(None)
        if panel._thread is not None:
            panel._thread.join()
        if panel.result is None:
            raise SystemExit(panel.last_error or 'Mapping did not complete.')
        print(panel.save_outputs(args.output))
    finally:
        panel.close(timeout=2)


if __name__ == '__main__':
    main()
