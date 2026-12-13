"""Does NIFTY reach the next level before breaking the tested one? Spot only, no network."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd

from analysis.backtest import aggregate_intraday
from core import instruments
from core.market_data import load_cached
from core.option_history import load_rolling_option_history
from strategies.contracts import StrategyContext
from strategies.registry import load_strategy


def outcomes(spot: pd.DataFrame, bars: pd.DataFrame, kind: str) -> pd.DataFrame:
    rows = []
    for side, way in (("ce", 1), ("pe", -1)):
        for when in bars.index[bars[f"{side}_{kind}_signal"]]:
            later = spot[(spot.index > when) & (spot.index.date == when.date())]
            if later.empty:
                continue
            bar = bars.loc[when]
            entry = later["open"].iloc[0]
            near = 0.5 * bar["spot_atr"]
            if way == 1:
                target, stop = bar["nearest_resistance"], bar["nearest_support"] - near
            else:
                target, stop = bar["nearest_support"], bar["nearest_resistance"] + near
            if (target - entry) * way <= 0 or (entry - stop) * way <= 0:
                continue
            result, points = "neither", (later["close"].iloc[-1] - entry) * way
            done = later.index[-1]
            for row in later.itertuples():
                done = row.Index
                worst, best = (row.low, row.high) if way == 1 else (row.high, row.low)
                if (worst - stop) * way <= 0:  # a bar touching both counts as stopped
                    result, points = "stopped", (stop - entry) * way
                    break
                if (best - target) * way >= 0:
                    result, points = "target", (target - entry) * way
                    break
            minutes = (done - later.index[0]).total_seconds() / 60 + 3
            rows.append((side, result, points, when, minutes))
    return pd.DataFrame(rows, columns=["side", "result", "points", "time", "minutes"])


def monthly(table: pd.DataFrame) -> None:
    """Rough option estimate: 0.5 delta, 0.5 premium points cost, no time decay."""
    estimate = table["points"] * 0.5 - 0.5
    daily = estimate.groupby(table["time"].dt.date).sum()
    margin = 2 * daily.std() * len(daily) ** 0.5 / len(table)
    print(f"\n  estimated option points per trade {estimate.mean():.2f} "
          f"(rough range +/- {margin:.2f}); average hold {table['minutes'].mean():.0f} min")
    month = table["time"].dt.strftime("%Y-%m")
    print(estimate.groupby([month, table["side"]]).sum().unstack().round(1).to_string())


def main() -> None:
    frames = [load_cached(instruments.NIFTY, 1),
              load_rolling_option_history("CE", 1),
              load_rolling_option_history("PE", 1)]
    if any(f is None for f in frames):
        sys.exit("Local caches are missing under data/.")
    spot, calls, puts = (aggregate_intraday(f, 3) for f in frames)
    bars = load_strategy("backtest_support_bounce").run(
        StrategyContext(spot, calls, puts)).bars
    for kind, label in (("touch", "level test only"), ("entry", "with EMA + VWAP")):
        table = outcomes(spot, bars, kind)
        print(f"\n{label}")
        for side, group in table.groupby("side"):
            share = group["result"].value_counts(normalize=True) * 100
            print(f"  {side.upper()}: setups {len(group):3d}  target {share.get('target', 0):5.1f}%  "
                  f"stopped {share.get('stopped', 0):5.1f}%  "
                  f"avg NIFTY points {group['points'].mean():7.2f}")

    monthly(table)


if __name__ == "__main__":
    main()
