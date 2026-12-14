"""Straddle expansion breakout (untested idea). Fixed 10-point stop, 15-point target.

Buy when the same-strike CE+PE premium breaks out above its VWAP while India VIX
rises, in the direction of the NIFTY opening-range break.
"""
from __future__ import annotations

from datetime import time

import numpy as np
import pandas as pd

from analysis.backtest import (BacktestResult, TRADE_COLUMNS, _close_option_trade,
                               calculate_metrics, empty_backtest)
from analysis.indicators import vwap
from strategies.contracts import StrategyContext

STRATEGY_NAME = "Straddle Expansion Breakout"
STRATEGY_DESCRIPTION = "Rising straddle and VIX, NIFTY opening-range break; SL 10, target 15."

USE_VIX = True  # set False to measure what the VIX filter adds
STOP, TARGET, MAX_BARS, LOOKBACK, MAX_PER_DAY = 10.0, 15.0, 5, 10, 2


def load_vix() -> pd.Series:
    """One-minute VIX closes from the local cache plus anything recorded live."""
    from core.instrument_master import restore_india_vix
    from core.live_view import series
    from core.market_data import load_cached

    instrument = restore_india_vix()
    cached = load_cached(instrument, 1) if instrument else None
    parts = [f["close"] for f in (cached, series("VIX")) if f is not None and len(f)]
    if not parts:
        raise ValueError("No India VIX candles. Run: python scripts/fetch_vix.py")
    out = pd.concat(parts)
    return out[~out.index.duplicated(keep="last")].sort_index()


def signals(spot: pd.DataFrame, ce: pd.DataFrame, pe: pd.DataFrame,
            vix: pd.Series | None) -> pd.DataFrame:
    index = spot.index
    day = pd.Series(index.date, index=index)
    out = pd.DataFrame({"spot_close": spot["close"], "ce_close": ce["close"],
                        "pe_close": pe["close"], "ce_entry_signal": False,
                        "pe_entry_signal": False}, index=index)
    strike = ce["strike"].where(ce["strike"] == pe["strike"])
    straddle = pd.DataFrame({k: ce[k] + pe[k] for k in ("high", "low", "close")})
    straddle["volume"] = ce["volume"] + pe["volume"]
    # Every series below is computed inside one day and one strike.
    ready = pd.Series(False, index=index)
    ce_above, pe_above = ready.copy(), ready.copy()
    for _, group in strike.dropna().groupby([day[strike.notna()], strike.dropna()]):
        rows = group.index
        part = straddle.loc[rows]
        high_close = part["close"].shift(1).rolling(LOOKBACK).max()
        ready.loc[rows] = (part["close"] > high_close) & (part["close"] > vwap(part))
        ce_above.loc[rows] = ce.loc[rows, "close"] > vwap(ce.loc[rows])
        pe_above.loc[rows] = pe.loc[rows, "close"] > vwap(pe.loc[rows])

    opening = spot[[t < time(9, 30) for t in index.time]].groupby(lambda t: t.date())
    above = spot["close"] > day.map(opening["high"].max())
    below = spot["close"] < day.map(opening["low"].min())
    window = pd.Series([time(9, 45) <= t <= time(14, 30) for t in index.time], index=index)
    window &= index.weekday != 1  # Tuesday expiry; holiday-shifted expiries are not handled
    setup = window & ready
    if vix is not None:
        # Value known at each candle's close, compared with 15 minutes earlier.
        closed = vix.resample("3min", origin="start_day").last().reindex(index)
        out["vix"] = closed
        setup &= closed > closed.groupby(day).shift(5)
    out["ce_entry_signal"] = setup & above & ce_above
    out["pe_entry_signal"] = setup & below & pe_above
    return out


def simulate(bars: pd.DataFrame, ce: pd.DataFrame, pe: pd.DataFrame,
             slippage_bps: float, fee_bps: float) -> pd.DataFrame:
    """Next-bar-open entry, stop first, exit after MAX_BARS candles."""
    index, trades, position, taken = bars.index, [], None, {}
    for i, now in enumerate(index):
        entered = False
        if position is None and i and index[i - 1].date() == now.date():
            side = ("CE" if bars.ce_entry_signal.iloc[i - 1]
                    else "PE" if bars.pe_entry_signal.iloc[i - 1] else None)
            if side and taken.get(now.date(), 0) < MAX_PER_DAY:
                frame = ce if side == "CE" else pe
                if frame.strike.iloc[i] == frame.strike.iloc[i - 1]:
                    price = frame.open.iloc[i] * (1 + slippage_bps / 10_000)
                    position = dict(
                        signal_time=index[i - 1], entry_time=now, entry_price=price,
                        risk_points=STOP, stop_price=price - STOP, target_price=price + TARGET,
                        option_type=side, contract_strike=float(frame.strike.iloc[i]),
                        held=0, mark=(now, price))
                    taken[now.date()] = taken.get(now.date(), 0) + 1
                    entered = True
        if position is None:
            continue
        bar = (ce if position["option_type"] == "CE" else pe).iloc[i]
        when, price, reason = now, None, ""
        if bar.strike != position["contract_strike"]:
            (when, price), reason = position["mark"], "contract boundary"
        else:
            position["held"] += 1
            if not entered and bar.open <= position["stop_price"]:
                price, reason = bar.open, "stop"
            elif bar.low <= position["stop_price"]:
                price, reason = position["stop_price"], "stop"
            elif bar.high >= position["target_price"]:
                price, reason = position["target_price"], "target"
            elif position["held"] >= MAX_BARS:
                price, reason = bar.close, "time exit"
            elif i == len(index) - 1 or index[i + 1].date() != now.date():
                price, reason = bar.close, "session close"
            position["mark"] = (now, float(bar.close))
        if price is not None:
            trades.append(_close_option_trade(position, when, float(price), reason,
                                              slippage_bps, fee_bps))
            position = None
    return pd.DataFrame(trades, columns=TRADE_COLUMNS + ["option_type", "contract_strike"])


def run(context: StrategyContext) -> BacktestResult:
    spot, calls, puts = context.underlying, context.calls, context.puts
    if spot.empty or calls.empty or puts.empty:
        return empty_backtest(spot)
    if "strike" not in calls or "strike" not in puts:
        raise ValueError("CE and PE candles need strike metadata.")
    index = spot.index.intersection(calls.index).intersection(puts.index).sort_values()
    if index.empty:
        return empty_backtest(spot)
    ce, pe = calls.reindex(index), puts.reindex(index)
    bars = signals(spot.reindex(index), ce, pe, load_vix() if USE_VIX else None)
    if context.start is not None:
        bars = bars.loc[bars.index >= context.start]
    trades = simulate(bars, ce.loc[bars.index], pe.loc[bars.index],
                      context.slippage_bps, context.fee_bps)
    return BacktestResult(bars, trades, calculate_metrics(trades))
