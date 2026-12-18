"""Turn recorded and backfilled candles into the Live Chart payload. Places no orders."""
import json
from datetime import date, datetime, timedelta

import pandas as pd

from analysis.backtest import aggregate_intraday
from analysis.indicators import (atr, bollinger_bands, ema, previous_day_pivots, rsi,
                                 supertrend, vwap)
from config import settings, underlying
from core import live_recorder as rec
from strategies.contracts import StrategyContext
from strategies.registry import available_strategies, load_strategy

IST = rec.IST


def _u():
    return underlying.ACTIVE


def _strategies() -> list:
    # the bundled ones are NIFTY-tuned; LIVECHART_SIGNALS=0 turns the whole feature off
    return available_strategies() if _u().strategies and settings.LIVECHART_SIGNALS else []

IST_SHIFT = 19800  # Lightweight Charts draws UTC, so shift to show IST clock time.
_signals = {}


def day_folders() -> list:
    return sorted(p for p in rec.LIVE_DIR.glob("????-??-??") if p.is_dir())[-settings.LIVECHART_HISTORY_DAYS:]


def contracts() -> dict:
    """Known strikes, current ATM and expiry, from the recorder or a REST backfill."""
    files = [p for d in day_folders()[-1:] + [rec.LIVE_DIR / "backfill"] for p in d.glob("CE_*.csv")]
    names = {p.stem for p in files}
    folders = day_folders()
    live = folders[-1] / "forming.json" if folders else None
    if live and live.exists():
        names |= {n for n in json.loads(rec.read_shared(live.read_text)) if n.startswith("CE_")}
    strikes = sorted(int(n[3:]) for n in names)
    step = _u().strike_step
    spot = series(_u().name)
    atm = int(round(spot["close"].iloc[-1] / step) * step) if len(spot) else None
    expiry = ""
    if strikes and atm:
        near = min(strikes, key=lambda k: abs(k - atm))
        expiry = str(series(f"CE_{near}")["expiry"].iloc[-1])
    return {"strikes": strikes, "expiry": expiry, "atm": atm,
            "strategies": _strategies(), "underlying": _u().info(expiry)}


def series(name: str, expiry: str = "") -> pd.DataFrame:
    """1-minute candles. Backfilled (official) minutes replace recorded ones."""
    frames = [rec.load_day(folder, name, forming=True) for folder in day_folders()]
    fill = rec.LIVE_DIR / "backfill" / f"{name}.csv"
    if fill.exists():
        frame = rec.read_shared(lambda: pd.read_csv(fill, index_col="time"))
        frame.index = pd.to_datetime(frame.index, utc=True).tz_convert(IST)
        frames.append(frame)
    frames = [f for f in frames if not f.empty]
    if not frames:
        return pd.DataFrame(columns=rec.FIELDS[1:], index=pd.DatetimeIndex([], tz=IST))
    out = pd.concat(frames)
    if expiry:  # never join two weekly contracts that share a strike
        out = out[out["expiry"].astype(str) == expiry]
    out = out[~out.index.duplicated(keep="last")].sort_index()
    out.index = pd.DatetimeIndex(out.index).tz_convert(IST)
    return out.astype({c: float for c in ("open", "high", "low", "close", "volume", "partial")})


def backfill(days: int = 7) -> dict:
    """User-triggered REST fetch: the index, VIX and CE/PE for five strikes around ATM."""
    from core import instruments
    from core.instrument_master import (load_security_master, option_expiries,
                                        resolve_option_contract, restore_india_vix)
    from core.market_data import fetch_intraday

    master = load_security_master()
    if master is None:
        raise RuntimeError("Fetch the instrument list from the Market Portal first.")
    today = datetime.now(IST).date()
    folder = rec.LIVE_DIR / "backfill"
    folder.mkdir(parents=True, exist_ok=True)
    counts = {}

    def save(name, contract, strike="", expiry=""):
        bars = fetch_intraday(contract, 1, today - timedelta(days=days), today)
        bars = bars[bars.index < pd.Timestamp.now(tz=IST).floor("1min")]
        counts[name] = len(bars)
        if not bars.empty:
            bars[["open", "high", "low", "close", "volume"]].assign(
                strike=strike, expiry=expiry, partial=0
            ).to_csv(folder / f"{name}.csv", index_label="time")
        return bars

    spot = save(_u().name, instruments.active_index())
    if spot.empty:
        raise RuntimeError(f"Dhan returned no {_u().name} candles.")
    vix = restore_india_vix()
    if vix:
        save("VIX", vix)
    step = _u().strike_step
    atm = int(round(spot["close"].iloc[-1] / step) * step)
    expiry = min(e for e in option_expiries(master, _u().name) if e >= today)
    for strike in range(atm - 2 * step, atm + 2 * step + 1, step):
        for side in ("CE", "PE"):
            save(f"{side}_{strike}",
                 resolve_option_contract(master, expiry, strike, side, _u().name),
                 strike, expiry.isoformat())
    return counts


def signal_times(strategy: str, spot, calls, puts, side: str, now) -> list:
    """Run the strategy on closed 3-minute candles only; skip incomplete candles."""
    cutoff = pd.Timestamp(now).floor("3min")
    frames = [f[f.index < cutoff] for f in (spot.drop(columns="strike", errors="ignore"), calls, puts)]
    if any(f.empty for f in frames):
        return []
    key = (strategy, side, cutoff, tuple((len(f), f.close.sum(), f.volume.sum()) for f in frames))
    if key not in _signals:
        three = [aggregate_intraday(f, 3) for f in frames]
        result = load_strategy(strategy).run(StrategyContext(*three))
        column = f"{side.lower()}_entry_signal"
        hits = result.bars.index[result.bars[column].astype(bool)] if column in result.bars else []
        bad = {t.floor("3min") for f in frames for t in f.index[f.partial > 0]}
        _signals.clear()
        _signals[key] = [t for t in hits if t not in bad]
    return _signals[key]


def _points(values: pd.Series) -> list:
    return [{"time": int(t.timestamp()) + IST_SHIFT, "value": round(float(v), 2)}
            for t, v in values.items() if pd.notna(v)]


def _candle_time(t) -> int:
    return int(t.timestamp()) + IST_SHIFT


def _indicators(bars: pd.DataFrame, with_rsi: bool = True) -> pd.DataFrame:
    _, upper, lower = bollinger_bands(bars.close)
    trend = supertrend(bars)
    return bars.assign(ema9=ema(bars.close, 9), ema20=ema(bars.close, 20), vwap=vwap(bars),
                       bbu=upper, bbl=lower, st=trend.supertrend, stdir=trend.direction,
                       rsi=rsi(bars.close) if with_rsi else float("nan"))


def _chart(bars: pd.DataFrame, minutes: int, indicators: bool = True, with_rsi: bool = True) -> dict:
    """Candles, indicator lines and pivot levels. indicators=False draws candles and pivots only."""
    keys = ("ema9", "ema20", "vwap", "bbu", "bbl", "st", "rsi")
    if bars.empty:
        return {"candles": [], "levels": {}, "atr": None, **{k: [] for k in keys}}
    full = aggregate_intraday(bars[["open", "high", "low", "close", "volume"]], minutes)
    if indicators:
        full = _indicators(full, with_rsi)
    shown = full[full.index >= full.index[-1].normalize() - timedelta(days=1)]
    level = atr(full[["high", "low", "close"]], 14).iloc[-1]
    out = {"atr": round(float(level), 2) if pd.notna(level) else None,
           "candles": [{"time": _candle_time(t), "open": r.open, "high": r.high, "low": r.low,
                        "close": r.close} for t, r in shown.iterrows()]}
    for k in keys:
        out[k] = _points(shown[k]) if indicators and (k != "rsi" or with_rsi) else []
    if indicators:
        for point, (_, row) in zip(out["st"], shown[shown.st.notna()].iterrows()):
            point["color"] = "#2fb67c" if row.stdir > 0 else "#e5534b"
    pivots = previous_day_pivots(full).iloc[-1].dropna()
    out["levels"] = {k: round(float(x), 2) for k, x in pivots.items() if k in ("P", "R1", "R2", "S1", "S2")}
    return out


def _book() -> dict:
    folders = day_folders()
    path = folders[-1] / "depth.json" if folders else None
    return json.loads(rec.read_shared(path.read_text)) if path and path.exists() else {}


def quote(name: str, expiry: str, book: dict, now) -> dict | None:
    """Live book if recorded, otherwise the last candle close (never treated as live)."""
    item = book.get(name)
    if item and item["expiry"] == expiry:
        age = int((now - datetime.fromisoformat(item["time"])).total_seconds())
        return {**item, "age": age, "live": age < 15}
    bars = series(name, expiry)
    return {"ltp": float(bars.close.iloc[-1]), "live": False} if len(bars) else None


def _recent(spot, option, vix) -> str:
    """Last twenty 3-minute candles as CSV text for the LLM prompt."""
    if option.empty:
        return ""
    table = _indicators(aggregate_intraday(option[["open", "high", "low", "close", "volume"]], 3))
    table = table[["open", "high", "low", "close", "volume", "ema9", "ema20", "vwap", "st", "rsi"]]
    for label, frame in ((_u().name.lower(), spot), ("vix", vix)):
        if len(frame):
            closes = frame.close.resample("3min", origin="start_day", offset="15min").last()
            table = table.join(closes.rename(label))
    table = table.tail(20).round(2)
    table.index = table.index.strftime("%d-%b %H:%M")
    return table.to_csv(index_label="time")


def payload(side: str, strike: int, expiry: str, minutes: int, strategy: str,
            now=None, held: str = "", prompt: bool = False) -> dict:
    """prompt=True also builds the table for the LLM prompt (only when that box is open)."""
    now = now or datetime.now(IST)
    name = f"{side}_{strike}"
    spot, vix = series(_u().name), series("VIX")
    calls, puts = series(f"CE_{strike}", expiry), series(f"PE_{strike}", expiry)
    option = calls if side == "CE" else puts
    book = _book()
    step = _u().strike_step
    atm = int(round(spot.close.iloc[-1] / step) * step) if len(spot) else strike
    chain = []
    for k in range(atm - 2 * step, atm + 2 * step + 1, step):
        pair = {s: quote(f"{s}_{k}", expiry, book, now) for s in ("CE", "PE")}
        chain.append({"strike": k, **{s: q["ltp"] if q else None for s, q in pair.items()}})
    today_vix = vix[vix.index.date == vix.index[-1].date()] if len(vix) else vix
    earlier = spot.close[spot.index.date < spot.index[-1].date()] if len(spot) else spot
    out = {"prev": float(earlier.iloc[-1]) if len(earlier) else None,
           "nifty": (_chart(spot, minutes, settings.LIVECHART_SPOT_INDICATORS, False)
                     if settings.LIVECHART_SPOT_PANE else _chart(spot.iloc[0:0], minutes)),
           "option": _chart(option, minutes, True, settings.LIVECHART_RSI), "atm": atm,
           "chain": chain, "markers": [], "error": "",
           "recent": _recent(spot, option, vix) if prompt and settings.LIVECHART_LLM_PROMPT else "",
           "spot": float(spot.close.iloc[-1]) if len(spot) else None,
           "vix": {"last": float(today_vix.close.iloc[-1]),
                   "change": float(today_vix.close.iloc[-1] - today_vix.open.iloc[0])} if len(vix) else None,
           "quote": quote(name, expiry, book, now),
           "held": quote(held, expiry, book, now) if held else None,
           "partial": int(option.partial.sum()) if len(option) else 0}
    if strategy in _strategies():
        try:
            for start in signal_times(strategy, spot, calls, puts, side, now):
                out["markers"].append(_candle_time(start + timedelta(minutes=2 if minutes == 1 else 0)))
        except Exception as exc:  # noqa: BLE001 - keep the chart alive
            out["error"] = f"Signals unavailable: {exc}"
    shown = {c["time"] for c in out["option"]["candles"]}
    out["markers"] = [t for t in out["markers"] if t in shown]
    return out
