"""Opening-range breakout in the trend direction, filtered for strike-roll room.

The simulator closes a position when the rolling ATM strike changes, so an entry
is taken only if the target can plausibly be reached before that happens.
"""
from __future__ import annotations

from datetime import time

import pandas as pd

from analysis.backtest import (BacktestResult, calculate_metrics, empty_backtest,
                               simulate_atm_options)
from analysis.indicators import ema, vwap
from strategies.contracts import StrategyContext

STRATEGY_NAME = "NIFTY Opening Range Trend (roll-aware)"
STRATEGY_DESCRIPTION = (
    "First 09:15-09:45 range breakout with EMA trend and option VWAP confirmation; "
    "one trade a day, skipped when a strike roll would likely cut the target short."
)

RANGE_END = time(9, 45)
LAST_SIGNAL = time(13, 30)
STRIKE_STEP = 50
OPTION_DELTA = 0.5  # rough ATM premium move per spot point


def run(context: StrategyContext) -> BacktestResult:
    spot, calls, puts = context.underlying, context.calls, context.puts
    if not 0 < context.fast < context.slow or context.atr_length < 1:
        raise ValueError("Need 0 < fast < slow and a positive atr_length")
    if context.reward_risk <= 0 or context.slippage_bps < 0 or context.fee_bps < 0:
        raise ValueError("reward_risk must be positive and costs nonnegative")
    if spot.empty or calls.empty or puts.empty:
        return empty_backtest(spot)
    index = spot.index.intersection(calls.index).intersection(puts.index).sort_values()
    if index.empty:
        return empty_backtest(spot)

    fast = ema(spot["close"], context.fast).reindex(index)
    slow = ema(spot["close"], context.slow).reindex(index)
    s, ce, pe = spot.reindex(index), calls.reindex(index), puts.reindex(index)
    day = index.normalize()
    clock = pd.Series(index.time, index=index)

    opening = s[clock < RANGE_END]
    by_day = opening.groupby(opening.index.normalize())
    high = pd.Series(day.map(by_day["high"].max()), index=index)
    low = pd.Series(day.map(by_day["low"].min()), index=index)

    body = s["close"] - s["open"]
    strong = body.abs() >= 0.5 * (s["high"] - s["low"])
    window = (clock >= RANGE_END) & (clock <= LAST_SIGNAL)

    # Median candle range ignores the price jumps at strike changes.
    ce_risk = (ce["high"] - ce["low"]).rolling(context.atr_length).median()
    pe_risk = (pe["high"] - pe["low"]).rolling(context.atr_length).median()

    def room_ok(option: pd.DataFrame, risk: pd.Series, direction: int) -> pd.Series:
        if "strike" not in option:
            return pd.Series(True, index=index)
        boundary = option["strike"] + direction * STRIKE_STEP / 2
        room = (boundary - s["close"]) * direction
        return room * OPTION_DELTA >= risk * context.reward_risk

    def signal(option, risk, direction, level) -> pd.Series:
        beyond = (s["close"] - level) * direction > 0
        crossed = beyond & ~((s["close"].shift() - level) * direction > 0)
        raw = (window & crossed & strong & (body * direction > 0)
               & ((fast - slow) * direction > 0)
               & (option["close"] > vwap(option))
               & (option["close"] > option["open"])
               & (risk > 0) & room_ok(option, risk, direction))
        return raw.fillna(False).astype(bool)

    ce_raw = signal(ce, ce_risk, 1, high)
    pe_raw = signal(pe, pe_risk, -1, low)
    first = (ce_raw | pe_raw).astype(int).groupby(day).cumsum() == 1

    bars = pd.DataFrame({
        "spot_close": s["close"],
        "spot_atr": (s["high"] - s["low"]).rolling(context.atr_length).mean(),
        "nearest_support": low,
        "nearest_resistance": high,
        "ce_close": ce["close"], "pe_close": pe["close"],
        "ce_vwap": vwap(ce), "pe_vwap": vwap(pe),
        "ce_entry_signal": ce_raw & first,
        "pe_entry_signal": pe_raw & first,
    }, index=index)

    if context.start is not None:
        bars = bars.loc[bars.index >= context.start]
    keep = bars.index
    trades = simulate_atm_options(
        bars, ce.reindex(keep), pe.reindex(keep),
        ce_risk.reindex(keep), pe_risk.reindex(keep),
        reward_risk=context.reward_risk,
        slippage_bps=context.slippage_bps, fee_bps=context.fee_bps)
    return BacktestResult(bars, trades, calculate_metrics(trades))