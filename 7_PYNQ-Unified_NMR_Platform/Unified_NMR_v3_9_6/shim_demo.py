"""Run the Auto-Shim panel or its Bayesian strategy locally with simulated hardware."""

import argparse
import logging

import numpy as np

from src_v3_9.gui_shim_panel import ShimPanel
from src_v3_9.shim_algorithms import SHIM_CHANNEL_NAMES


LOG = logging.getLogger('autoshim.demo')


class SimulatedShim:
    """Generate a real ADC trace whose T2* depends on coupled shim settings."""

    def __init__(self):
        self.dac = np.zeros(len(SHIM_CHANNEL_NAMES), dtype=int)
        self.fs_hz = 1_000_000
        self._time = np.arange(120_000) / self.fs_hz
        self._rng = np.random.default_rng(17)
        self._optimum = np.array([260, 185, 320, 115, 230, 290, 160, 340])

    def set_dac(self, channel, value):
        self.dac[channel] = value

    def acquire_fid(self, averages, stop_event, *, tr_ms=0):
        # A brief, cancelable wait lets the operator exercise Stop during acquisition.
        for scan in range(averages):
            if stop_event.wait(0.06):
                return None, None, self.fs_hz
            if scan + 1 < averages and stop_event.wait(tr_ms / 1000):
                return None, None, self.fs_hz
        offset = (self.dac - self._optimum) / 500
        coupled = offset + 0.2 * np.roll(offset, 1)
        t2_ms = 1 / (1 / 12 + 0.45 * np.mean(coupled**2))
        decay = np.exp(-self._time / (t2_ms * 1e-3))
        phase = 2 * np.pi * 79_321 * self._time + 0.45
        # The long, high-SNR synthetic FID resolves the low-height linewidths.
        noise = self._rng.normal(0, 0.0008 / np.sqrt(averages), (2, len(phase)))
        noise[0] += decay * np.cos(phase)
        noise[1] += decay * np.sin(phase)
        noise[:, :85] += 20.0  # Switching spike excluded by start_us=100.
        return noise[0], noise[1], self.fs_hz


def configure_logging(log_file=None):
    logger = logging.getLogger('autoshim')
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
        handler.close()
    handlers = [logging.StreamHandler()]
    if log_file:
        handlers.append(logging.FileHandler(log_file, encoding='utf-8'))
    formatter = logging.Formatter('%(asctime)s %(levelname)s %(name)s %(message)s')
    for handler in handlers:
        handler.setFormatter(formatter)
        logger.addHandler(handler)


def build_demo(evaluations=32, rounds=1, strategy_name='Bounded Bayesian Optimization'):
    """Return the standard panel with simulated acquisition and shim DAC callbacks."""
    hardware = SimulatedShim()
    panel = ShimPanel(hardware.acquire_fid, hardware.set_dac)
    panel.strategy_choice.value = strategy_name
    strategy = panel._strategies[panel.strategy_choice.value]
    params = strategy.parse_parameters(panel.parameter_prompt.value)
    params.update(max_iter=evaluations, rounds=rounds, tr_ms=0, settle_s=0,
                  search_range=[(0, 500)] * len(params['channels']))
    panel.parameter_prompt.value = '\n'.join(
        f'{name} = {strategy.format_value(name, value)}' for name, value in params.items())
    return panel


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--log-file', default='shim_demo.log', help='Append a copy of the live log here.')
    parser.add_argument('--evaluations', type=int, default=32, help='Per-round search budget (per channel for Golden Section).')
    parser.add_argument('--rounds', type=int, default=1, help='Number of complete searches, 1–100.')
    parser.add_argument('--strategy', choices=['Golden Section', 'Nelder-Mead', 'Bounded Bayesian Optimization'],
                        default='Bounded Bayesian Optimization')
    args = parser.parse_args()
    if args.evaluations < 1:
        parser.error('--evaluations must be at least 1')
    if not 1 <= args.rounds <= 100:
        parser.error('--rounds must be between 1 and 100')
    configure_logging(args.log_file)
    LOG.info('Local simulation only. Log file=%s', args.log_file)
    panel = build_demo(args.evaluations, args.rounds, args.strategy)
    panel.run_shim_btn.click()
    worker = panel._shim_thread
    try:
        if worker is not None:
            worker.join()
    except KeyboardInterrupt:
        panel.stop_shim_btn.click()
        worker.join()
        return 130
    return 0 if panel.last_score is not None else 1


if __name__ == '__main__':
    raise SystemExit(main())
