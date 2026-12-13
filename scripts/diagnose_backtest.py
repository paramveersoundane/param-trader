"""Compare random entries with real strategies, and show results by exit reason. No network."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from datetime import time

import numpy as np
import pandas as pd

from analysis.backtest import aggregate_intraday, simulate_atm_options
from core import instruments
from core.market_data import load_cached
from core.option_history import load_rolling_option_history
from strategies.contracts import StrategyContext
from strategies.registry import available_strategies, load_strategy


def random_trades(spot, calls, puts, seeds=20, slippage_bps=0.0) -> pd.DataFrame:
    """About one coin-flip entry a day, same stop/target style, many repeats."""
    index = spot.index.intersection(calls.index).intersection(puts.index)
    ce, pe = calls.reindex(index), puts.reindex(index)
    window = (index.time >= time(9, 30)) & (index.time <= time(14, 30))
    risks = [(o["high"] - o["low"]).rolling(14).median() * 1.25 for o in (ce, pe)]
    out = []
    for seed in range(seeds):
        rng = np.random.default_rng(seed)
        pick = window & (rng.random(len(index)) < 1 / 100)
        is_call = rng.random(len(index)) < 0.5
        signals = pd.DataFrame({
            "ce_entry_signal": pick & is_call, "pe_entry_signal": pick & ~is_call,
        }, index=index)
        out.append(simulate_atm_options(signals, ce, pe, *risks, reward_risk=2.0,
                                        slippage_bps=slippage_bps, fee_bps=0.0))
    return pd.concat(out)


def report(name: str, trades: pd.DataFrame) -> None:
    print(f"\n{name}: {len(trades)} trades, average {trades['net_points'].mean():.2f} points")
    if not trades.empty:
        print(trades.groupby("exit_reason")["net_points"].agg(["count", "mean"]).round(2))


def main() -> None:
    frames = [load_cached(instruments.NIFTY, 1),
              load_rolling_option_history("CE", 1),
              load_rolling_option_history("PE", 1)]
    if any(f is None for f in frames):
        sys.exit("Local caches are missing under data/.")
    spot, calls, puts = (aggregate_intraday(f, 3) for f in frames)
    report("RANDOM ENTRIES, no costs", random_trades(spot, calls, puts))
    report("RANDOM ENTRIES, 20 bps", random_trades(spot, calls, puts, slippage_bps=20))
    for name in available_strategies():
        context = StrategyContext(spot, calls, puts, slippage_bps=20)
        report(name, load_strategy(name).run(context).trades)


if __name__ == "__main__":
    main()
