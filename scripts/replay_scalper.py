"""Replay the paper_scalper strategy on sessions saved by the recorder in data/live/<date>/.

    python scripts/replay_scalper.py                    # every recorded day
    python scripts/replay_scalper.py --date 2026-12-17  # one day
    python scripts/replay_scalper.py --vwap spot        # no Dhan call at all

Works on today too: it uses what the recorder has saved so far, so re-run it after the session.
Same entry rules, limits and charges as paper_scalper.py. Output: data/replay/<date>.csv
(same columns as the live log) and data/replay/summary.csv. Places no orders.

How it differs from the live run (read these before trusting the numbers):
* The recorder keeps only 1-minute candles, which is what the 1-minute strategy uses.
  Entry is the OPEN of the 1-minute option candle
  in which the signal fires; stops and targets are checked against each minute's low and high.
  If one minute touches both the stop and the target, the STOP is taken (pessimistic).
* The recorder does not record NIFTY futures. --vwap dhan (default) downloads that day's
  futures candles from Dhan for a true VWAP; if that is not possible (contract expired and
  gone from the instrument list, or no token) it falls back to the running average price of
  the index, which is NOT a true VWAP, and says so for that day.
* Spread is read from depth_log.csv (every 5 s). Without a row, the spread is not checked.
"""
import argparse
import sys
from datetime import datetime, timedelta, time as clock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))          # paper_scalper.py
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd

import paper_scalper as ps
from analysis.backtest import aggregate_intraday
from analysis.costs import round_trip_charges
from analysis.indicators import ema, session_anchor, vwap
from config import settings
from core import instruments
from core import live_recorder as rec
from core.market_data import load_cached

OUT = settings.DATA_DIR / "replay"
MINUTE = timedelta(minutes=1)


def index_bars(folder: Path, history: pd.DataFrame | None, future=None) -> tuple[list, str]:
    """Closed bars (ps.TIMEFRAME_MIN minutes) of one recorded day with EMA and VWAP, and the VWAP source used."""
    day = rec.load_day(folder, "NIFTY")
    if day.empty:
        return [], "no NIFTY data"
    ohlcv = ["open", "high", "low", "close", "volume"]
    five = aggregate_intraday(day[ohlcv], ps.TIMEFRAME_MIN).dropna(subset=["open"])
    # Drop the unfinished tail (today, mid-session) and bars the recorder barely saw.
    five = five[five.index + ps.CANDLE <= day.index[-1] + MINUTE]
    closes = five["close"]
    if history is not None and len(history):
        closes = pd.concat([history["close"], closes])
    table = five[["open", "high", "low", "close"]].assign(
        ema7=ema(closes, 7).reindex(five.index), ema20=ema(closes, 20).reindex(five.index))
    if future is not None and len(future):
        joined = future.assign(vwap=vwap(future))[["close", "vwap"]].rename(
            columns={"close": "fut_close"})
        table, source = table.join(joined, how="left"), "Dhan futures VWAP"
    else:
        table = table.assign(fut_close=table["close"], vwap=session_anchor(five))
        source = "index running average (NOT a true VWAP)"
    before = len(table)
    table = table.dropna()
    if len(table) < before:   # e.g. the futures download had no candles for those minutes
        source += f"; {before - len(table)} of {before} bars dropped: no futures data for them"
    return [{"start": t.to_pydatetime(), **r} for t, r in table.to_dict("index").items()], source


def depth_rows(folder: Path) -> pd.DataFrame:
    path = folder / "depth_log.csv"
    if not path.exists():
        return pd.DataFrame()
    frame = rec.read_shared(lambda: pd.read_csv(path))
    frame["time"] = pd.to_datetime(frame["time"], utc=True).dt.tz_convert(rec.IST)
    return frame.sort_values("time")


def book_at(depth: pd.DataFrame, name: str, when, within=30) -> dict | None:
    """The last logged bid/ask for this option at or before `when` (at most `within` s old)."""
    if depth.empty:
        return None
    rows = depth[(depth["name"] == name) & (depth["time"] <= when)]
    if rows.empty or (when - rows["time"].iloc[-1]).total_seconds() > within:
        return None
    row = rows.iloc[-1]
    return {"bid": float(row["bid"]), "ask": float(row["ask"]), "ltp": float(row["ltp"])}


def walk_trade(options: pd.DataFrame, start, entry: float, log, symbol: str):
    """Follow one paper trade minute by minute. Returns (exit time, price, reason, position)."""
    pos = {"symbol": symbol, "entry": entry, "stop": round(entry - ps.STOP_POINTS, 2),
           "target": round(entry + ps.TARGET_POINTS, 2), "trailed": False}
    for t, c in options[options.index >= start].iterrows():
        if t.time() >= ps.SQUARE_OFF:
            return t, float(c["open"]), "TIME_EXIT", pos
        stop_name = "BREAKEVEN_STOP" if pos["trailed"] else "STOP_LOSS"
        if c["open"] <= pos["stop"]:                      # gapped through the stop
            return t, float(c["open"]), stop_name, pos
        if c["low"] <= pos["stop"]:
            return t + MINUTE, pos["stop"], stop_name, pos
        if not pos["trailed"] and c["high"] >= entry + ps.TRAIL_TRIGGER:
            pos.update(stop=round(entry + ps.TRAIL_LOCK, 2), trailed=True)
            log("TRAIL_SL", pos, symbol=symbol, price=entry + ps.TRAIL_TRIGGER, stop=pos["stop"])
            if c["low"] <= pos["stop"]:                   # same minute: assume the dip came last
                return t + MINUTE, pos["stop"], "BREAKEVEN_STOP", pos
        if c["high"] >= pos["target"]:
            return t + MINUTE, pos["target"], "TARGET", pos
    last = options.iloc[-1]
    return options.index[-1] + MINUTE, float(last["close"]), "DATA_END", pos


def replay_day(folder: Path, history=None, future=None, out: Path | None = None) -> dict:
    day = folder.name
    clock_now = [datetime.fromisoformat(f"{day}T09:15:00").replace(tzinfo=rec.IST)]
    log = ps.Log(out or OUT / f"{day}.csv", lambda: clock_now[0])
    if log.path.exists():
        log.path.unlink()
    bars, source = index_bars(folder, history, future)
    summary = dict(date=day, trades=0, wins=0, points=0.0, charges_rs=0.0, net_rs=0.0,
                   net_bidask_rs=0.0, vwap=source, note="")
    first = [b for b in bars if b["start"].time() < clock(9, 30)]
    if len(first) < ps.OR_MINUTES // ps.TIMEFRAME_MIN:
        summary["note"] = "opening range incomplete"
        return summary
    high, low = max(b["high"] for b in first), min(b["low"] for b in first)
    engine = ps.OrbEngine(high, low, log)
    log("ORB_LOCKED", f"OR_High={high} OR_Low={low} vwap={source}")
    depth = depth_rows(folder)
    trades, losses, busy_until = 0, 0, None

    for bar in (b for b in bars if b["start"].time() >= clock(9, 30)):
        moment = bar["start"] + ps.CANDLE + timedelta(seconds=2)
        clock_now[0] = moment
        side = engine.on_bar(bar)
        if not side:
            continue
        if busy_until and moment < busy_until:
            log("SKIP", "signal while a trade was open"); continue
        if (trades >= ps.MAX_TRADES or losses >= ps.MAX_CONSECUTIVE_LOSSES
                or not ps.ENTRY_FROM <= moment.time() <= ps.ENTRY_TO):
            log("SKIP", "limit reached or outside the entry window"); continue

        atm = int(bar["close"] / 50 + 0.5) * 50
        strike = atm - 50 if side == "CE" else atm + 50
        symbol = f"{side}_{strike}"
        options = rec.load_day(folder, symbol)
        minute = moment.replace(second=0)
        options = options[options["partial"] == 0] if "partial" in options else options
        ahead = options[(options.index >= minute) & (options.index <= minute + 2 * MINUTE)]
        if ahead.empty:
            log("SKIP", "option candles not recorded for that minute", symbol=symbol); continue
        entry = float(ahead["open"].iloc[0])
        book = book_at(depth, symbol, moment)
        if entry < ps.MIN_PREMIUM or (book and (book["bid"] <= 0 or book["ask"] <= 0
                                                or book["ask"] - book["bid"] > ps.MAX_SPREAD + 1e-9)):
            log("SKIP", f"liquidity filter: entry={entry} book={book}", symbol=symbol); continue
        ask = book["ask"] if book else entry
        spread = (book["ask"] - book["bid"]) if book else 0.0
        trades += 1
        position = {"symbol": symbol, "entry": entry, "stop": round(entry - ps.STOP_POINTS, 2),
                    "target": round(entry + ps.TARGET_POINTS, 2), "spread_known": bool(book)}
        log("ENTRY", position, symbol=symbol, price=entry, spot=bar["close"],
            stop=position["stop"], target=position["target"])

        when, price, reason, pos = walk_trade(options, ahead.index[0], entry, log, symbol)
        clock_now[0], busy_until = when, when
        points = round(price - entry, 2)
        charges = round_trip_charges(entry, price, ps.QTY)
        exit_book = book_at(depth, symbol, when)
        bid = min(exit_book["bid"], price) if exit_book and exit_book["bid"] > 0 else price - spread
        harsh = round((bid - ask) * ps.QTY - round_trip_charges(ask, bid, ps.QTY), 2)
        net = round(points * ps.QTY - charges, 2)
        log("EXIT", reason, symbol=symbol, price=price, stop=pos["stop"], target=pos["target"],
            points=points, charges_rs=round(charges, 2), net_rs=net, net_bidask_rs=harsh)
        losses = losses + 1 if points < 0 else 0
        summary["wins"] += net > 0
        summary["points"] += points
        summary["charges_rs"] += charges
        summary["net_rs"] += net
        summary["net_bidask_rs"] += harsh
    summary["trades"] = trades
    return {k: round(v, 2) if isinstance(v, float) else v for k, v in summary.items()}


def warmup(day) -> pd.DataFrame | None:
    """Index candles of earlier days, so EMA 20 starts warm like the live run."""
    cached = load_cached(instruments.NIFTY, ps.TIMEFRAME_MIN)
    if cached is not None and len(cached[cached.index.date < day]):
        return cached[cached.index.date < day].tail(500)
    earlier = [f for f in sorted(rec.LIVE_DIR.glob("????-??-??")) if f.name < str(day)]
    frames = [aggregate_intraday(rec.load_day(f, "NIFTY")[["open", "high", "low", "close", "volume"]],
                                ps.TIMEFRAME_MIN)
              for f in earlier[-5:]]
    frames = [f for f in frames if not f.empty]
    return pd.concat(frames) if frames else None


def dhan_future(day, market):
    try:
        contract, expiry = ps.find_future(market.master, day, with_expiry=True)
        if (expiry.year, expiry.month) != (day.year, day.month):
            return None   # the contract of that day is no longer listed
        frame = ps.fetch_intraday(contract, ps.TIMEFRAME_MIN, day, day)
        return frame if len(frame) and frame["volume"].sum() > 0 else None
    except Exception as exc:  # noqa: BLE001 - fall back, say so in the summary
        print(f"  futures unavailable for {day}: {str(exc)[:100]}")
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--date", help="YYYY-MM-DD; default every recorded day")
    parser.add_argument("--vwap", choices=("dhan", "spot"), default="dhan")
    args = parser.parse_args()
    folders = sorted(p for p in rec.LIVE_DIR.glob("????-??-??") if p.is_dir())
    if args.date:
        folders = [f for f in folders if f.name == args.date]
    if not folders:
        sys.exit(f"No recorded sessions found in {rec.LIVE_DIR}")
    market = None
    if args.vwap == "dhan":
        try:
            market = ps.Market()
        except Exception as exc:  # noqa: BLE001
            print(f"Dhan not available ({str(exc)[:100]}); using the index average instead.")
    OUT.mkdir(parents=True, exist_ok=True)
    results = []
    for folder in folders:
        day = datetime.strptime(folder.name, "%Y-%m-%d").date()
        print(f"--- {folder.name}")
        future = dhan_future(day, market) if market else None
        results.append(replay_day(folder, warmup(day), future))
    table = pd.DataFrame(results)
    table.to_csv(OUT / "summary.csv", index=False)
    print("\n" + table.to_string(index=False))
    done = table[table.trades > 0]
    if len(done):
        trades, wins = int(done.trades.sum()), int(done.wins.sum())
        print(f"\n{trades} trades, {wins} wins ({wins / trades:.0%}); "
              f"net Rs {done.net_rs.sum():.0f}; bid/ask view Rs {done.net_bidask_rs.sum():.0f}")
    print(f"Per-day event logs: {OUT}")


if __name__ == "__main__":
    main()
