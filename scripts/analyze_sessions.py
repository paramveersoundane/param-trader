"""Write a report by VIX level, VIX change, time of day and expiry day.

  python scripts/analyze_sessions.py               # local caches only
  python scripts/analyze_sessions.py --fetch-vix   # first fetch missing India VIX candles
"""
import argparse
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd

from analysis import session_report as report
from analysis.backtest import aggregate_intraday
from analysis.costs import after_charges
from config import settings
from core import instruments
from core.instrument_master import restore_india_vix
from core.market_data import get_history, load_cached
from core.option_history import load_rolling_option_history
from strategies.contracts import StrategyContext
from strategies.registry import available_strategies, load_strategy


def table(frame: pd.DataFrame) -> str:
    return "```\n" + frame.to_string() + "\n```"


def load_vix():
    """1-minute VIX if cached, else daily. Returns (frame, candle minutes, source)."""
    if instruments.VIX is None:
        return None, 0, "none (fetch the instrument list in the portal)"
    for interval, minutes in ((1, 1), (5, 5), ("D", 0)):
        frame = load_cached(instruments.VIX, interval)
        if frame is not None and not frame.empty:
            return frame, minutes, f"{interval}{'' if interval == 'D' else '-minute'} candles"
    return None, 0, "none (run with --fetch-vix)"


def build(spot, calls, puts, vix, vix_minutes, vix_source, lots: int) -> str:
    expiries = report.expiry_dates(spot.index.date)
    days = sorted(set(spot.index.date))
    gaps = report.data_gaps(spot)
    lines = ["# Session report", "",
             f"NIFTY sessions: {len(days)} ({days[0]} to {days[-1]}). India VIX: {vix_source}.",
             f"'weak' = under {report.WEAK_SAMPLES} samples or {report.WEAK_DAYS} days. "
             "These are descriptions of the past, not forecasts. With this many groups, "
             "some will look good by chance.", "",
             "## Data gaps", "",
             table(gaps.set_index("date")) if len(gaps) else "No short NIFTY sessions.", "",
             "## Next 15-minute NIFTY move as % of ATM straddle price", ""]
    samples = report.market_samples(spot, calls, puts)
    labels = report.label(samples.index, vix, vix_minutes, expiries)
    for group in report.GROUPS:
        summary = report.summarise(samples["move_pct_of_straddle"], labels, group)
        lines += [f"### By {group}", table(summary.drop(columns="positive_pct")), ""]

    context = StrategyContext(*(aggregate_intraday(f, 3) for f in (spot, calls, puts)),
                              slippage_bps=20)
    lines += [f"## Strategy trades, points after 20 bps slippage and charges ({lots} lot(s))", ""]
    for name in available_strategies():
        try:
            trades = after_charges(load_strategy(name).run(context).trades, lots)
        except Exception as exc:  # noqa: BLE001 - report one broken strategy, keep going
            lines += [f"### {name}", f"Failed: {exc}", ""]
            continue
        lines += [f"### {name}: {len(trades)} trades"]
        if trades.empty:
            lines += [""]
            continue
        entries = pd.DatetimeIndex(pd.to_datetime(trades["entry_time"], utc=True)).tz_convert(
            "Asia/Kolkata")
        labels = report.label(entries, vix, vix_minutes, expiries)
        for group in report.GROUPS:
            lines += [f"By {group}",
                      table(report.summarise(trades["net_after_charges"], labels, group))]
        lines += [""]
    return "\n".join(lines)


def main() -> None:
    args = argparse.ArgumentParser(description=__doc__,
                                   formatter_class=argparse.RawTextHelpFormatter)
    args.add_argument("--fetch-vix", action="store_true")
    args.add_argument("--lots", type=int, default=1)
    options = args.parse_args()

    spot = load_cached(instruments.NIFTY, 1)
    calls = load_rolling_option_history("CE", 1)
    puts = load_rolling_option_history("PE", 1)
    if spot is None or calls is None or puts is None:
        sys.exit("Local caches are missing under data/.")
    restore_india_vix()
    if options.fetch_vix:
        if instruments.VIX is None:
            sys.exit("Fetch the Dhan instrument list in the Market Portal first.")
        get_history(instruments.VIX, 1, spot.index[0].date(), spot.index[-1].date())
    vix, minutes, source = load_vix()

    folder = settings.DATA_DIR / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"session_report_{datetime.now():%Y%m%d_%H%M}.md"
    path.write_text(build(spot, calls, puts, vix, minutes, source, options.lots),
                    encoding="utf-8")
    print(f"Saved {path}")


if __name__ == "__main__":
    main()
