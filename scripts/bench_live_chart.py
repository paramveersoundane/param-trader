"""Time what the live chart server does on every refresh, with different .env speed switches.

Run it on your own recorded data (data/live), ideally while the market is closed:
    python scripts/bench_live_chart.py
No data yet? `python scripts/bench_live_chart.py --synthetic` makes a week of fake candles in a
temporary folder. Reads files only. Places no orders, touches no .env.
"""
import argparse
import json
import statistics
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import settings, underlying
from core import live_recorder as rec
from core import live_view

PRESETS = {   # name -> (settings to apply, ask for the LLM table?)
    "all on, no file cache (closest to the old chart)": (dict(
        LIVECHART_RSI=True, LIVECHART_SPOT_PANE=True, LIVECHART_SPOT_INDICATORS=True,
        LIVECHART_LLM_PROMPT=True, LIVECHART_FILE_CACHE=False), True),
    "all on, file cache": (dict(
        LIVECHART_RSI=True, LIVECHART_SPOT_PANE=True, LIVECHART_SPOT_INDICATORS=True,
        LIVECHART_LLM_PROMPT=False, LIVECHART_FILE_CACHE=True), False),
    "shipped defaults": (dict(
        LIVECHART_RSI=True, LIVECHART_SPOT_PANE=True, LIVECHART_SPOT_INDICATORS=False,
        LIVECHART_LLM_PROMPT=False, LIVECHART_FILE_CACHE=True), False),
    "lean: no RSI, no NIFTY pane": (dict(
        LIVECHART_RSI=False, LIVECHART_SPOT_PANE=False, LIVECHART_SPOT_INDICATORS=False,
        LIVECHART_LLM_PROMPT=False, LIVECHART_FILE_CACHE=True), False),
}


def synthetic(root: Path, expiry: str, atm: int, days: int = 7) -> None:
    import numpy as np
    import pandas as pd
    rng = np.random.default_rng(1)
    today = datetime.now(rec.IST)
    for d in range(days):
        day = today - timedelta(days=days - 1 - d)
        folder = root / f"{day:%Y-%m-%d}"
        folder.mkdir(parents=True, exist_ok=True)
        times = [day.replace(hour=9, minute=15, second=0, microsecond=0) + timedelta(minutes=m) for m in range(375)]
        names = {underlying.ACTIVE.name: (atm, ""), "VIX": (14, "")}
        for k in range(-10, 11):
            for side in ("CE", "PE"):
                names[f"{side}_{atm + underlying.ACTIVE.strike_step * k}"] = (100, expiry)
        for name, (base, exp) in names.items():
            walk = base + np.cumsum(rng.normal(0, base * 0.0007 + .02, len(times)))
            rows = [(t.isoformat(), c, c + .1, c - .1, c, int(rng.integers(0, 5000)),
                     int(name[3:]) if name[:2] in ("CE", "PE") else "", exp, 0) for t, c in zip(times, walk)]
            pd.DataFrame(rows, columns=rec.FIELDS).to_csv(folder / f"{name}.csv", index=False)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--synthetic", action="store_true", help="use made-up data in a temporary folder")
    parser.add_argument("--runs", type=int, default=15)
    args = parser.parse_args()

    tmp = None
    if args.synthetic:
        tmp = tempfile.TemporaryDirectory()
        rec.LIVE_DIR = Path(tmp.name)
        expiry = (datetime.now(rec.IST).date() + timedelta(days=4)).isoformat()
        synthetic(rec.LIVE_DIR, expiry, 25000)
    folders = live_view.day_folders()
    if not folders:
        sys.exit(f"No recorded days in {rec.LIVE_DIR}. Record a session first, or use --synthetic.")
    info = live_view.contracts()
    if not info["strikes"] or not info["expiry"]:
        sys.exit("No option candles found in the latest day folder.")
    strike = min(info["strikes"], key=lambda k: abs(k - (info["atm"] or k)))
    now = datetime.now(rec.IST)
    print(f"data: {rec.LIVE_DIR}  ({len(folders)} day folders, strike {strike}, expiry {info['expiry']})")
    print(f"{'setting':52s} {'median ms':>10s} {'worst ms':>9s}")
    original = {k: getattr(settings, k) for p, _ in PRESETS.values() for k in p}
    try:
        for name, (changes, ask_prompt) in PRESETS.items():
            for key, value in changes.items():
                setattr(settings, key, value)
            rec._day_cache.clear()
            run = lambda: live_view.payload("CE", strike, info["expiry"], 1, "", now=now, prompt=ask_prompt)
            run()  # warm-up
            times = []
            for _ in range(args.runs):
                start = time.perf_counter()
                run()
                times.append((time.perf_counter() - start) * 1000)
            print(f"{name:52s} {statistics.median(times):10.0f} {max(times):9.0f}")
    finally:
        for key, value in original.items():
            setattr(settings, key, value)
        if tmp:
            tmp.cleanup()
    print("\nThe chart asks for this once per LIVECHART_POLL_SECONDS (default 1 s) on the same Python process "
          "that sends your orders, so a smaller number means less competition for it.")


if __name__ == "__main__":
    main()
