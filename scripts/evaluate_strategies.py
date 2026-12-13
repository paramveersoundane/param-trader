"""Compare strategies on local caches, older data vs. held-out recent data. No network."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd

from analysis.backtest import aggregate_intraday
from core import instruments
from core.market_data import load_cached
from core.option_history import load_rolling_option_history
from strategies.contracts import StrategyContext
from strategies.registry import available_strategies, load_strategy

HOLDOUT_START = pd.Timestamp("2026-08-01", tz="Asia/Kolkata")


def summary(trades: pd.DataFrame) -> str:
    if trades.empty:
        return "no trades"
    net = trades["net_points"]
    loss = -net[net < 0].sum()
    factor = net[net > 0].sum() / loss if loss else float("inf")
    return (f"trades {len(net):3d}  win {100 * (net > 0).mean():5.1f}%  "
            f"net {net.sum():8.2f}  per trade {net.mean():6.2f}  PF {factor:4.2f}")


def main() -> None:
    frames = [load_cached(instruments.NIFTY, 1),
              load_rolling_option_history("CE", 1),
              load_rolling_option_history("PE", 1)]
    if any(f is None for f in frames):
        sys.exit("Local caches are missing under data/.")
    context = StrategyContext(*(aggregate_intraday(f, 3) for f in frames),
                              slippage_bps=20)
    for name in available_strategies():
        trades = load_strategy(name).run(context).trades
        print(f"\n{name}")
        recent = pd.to_datetime(trades["entry_time"], utc=True) >= HOLDOUT_START
        print("  earlier  ", summary(trades[~recent]))
        print("  held-out ", summary(trades[recent]))
        if not trades.empty:
            print("  exits    ", trades["exit_reason"].value_counts().to_dict())


if __name__ == "__main__":
    main()
