"""Step 2: download historical candles, cache them, and sanity-check what came back.

Examples (run from the project root):
  python scripts/fetch_history.py --interval 5 --days 30
  python scripts/fetch_history.py --interval 15 --days 90
  python scripts/fetch_history.py --interval D --days 365
"""
import argparse
import logging
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import instruments  # noqa: E402
from core.market_data import DataFetchError, cache_path, get_history  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--symbol", default="nifty")
    ap.add_argument("--interval", default="5", help="1, 5, 15, 25, 60 (minutes) or D for daily")
    ap.add_argument("--days", type=int, default=30, help="how many calendar days back")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    inst = instruments.get(args.symbol)
    interval = "D" if args.interval.upper() == "D" else int(args.interval)
    end = date.today()
    start = end - timedelta(days=args.days)

    try:
        df = get_history(inst, interval, start, end)
    except DataFetchError as exc:
        print(f"\nFAILED: {exc}")
        print("Check: token still valid? Data API access enabled on your Dhan account?")
        return 1

    if df.empty:
        print("\nNo candles came back for that range (holiday week, or no data access).")
        return 1

    print(f"\n{inst.name} {args.interval}: {len(df)} candles")
    print(f"  first: {df.index[0]}")
    print(f"  last : {df.index[-1]}")
    print(f"  saved: {cache_path(inst, interval)}")

    if interval != "D":
        per_day = df.groupby(df.index.date).size()
        typical = int(per_day.mode().iloc[0])
        odd = per_day[per_day != typical]
        print(f"  trading days: {len(per_day)}, typical candles/day: {typical}")
        if len(odd):
            print("  days with a different candle count (check: half-day, holiday, or gap):")
            for d, n in odd.items():
                print(f"    {d}: {n}")

    print("\nLast 5 candles:")
    print(df.tail(5).to_string())
    return 0


if __name__ == "__main__":
    sys.exit(main())
