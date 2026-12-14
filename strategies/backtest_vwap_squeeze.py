"""VWAP Pullback + Volatility Squeeze Breakout for Rolling ATM Options.

Enters on low-volatility compression releases aligned with intraday VWAP and EMA
trend, maximizing room before a 50-point NIFTY ATM strike roll closes the trade.
"""
from __future__ import annotations

from datetime import time

import numpy as np
import pandas as pd

from analysis.backtest import (
    BacktestResult,
    calculate_metrics,
    empty_backtest,
    simulate_atm_options,
)
from analysis.indicators import atr, ema, session_anchor, vwap
from strategies.contracts import StrategyContext

STRATEGY_NAME = "NIFTY ATM VWAP Pullback + Squeeze Release"
STRATEGY_DESCRIPTION = (
    "Intraday VWAP trend pullback combined with Bollinger/ATR volatility compression "
    "release, filtered for ATM strike-roll headroom."
)

SESSION_START = time(9, 45)
SESSION_END = time(14, 15)
STRIKE_STEP = 50
OPTION_DELTA = 0.52


def _squeeze_release(close: pd.Series, high: pd.Series, low: pd.Series, length: int) -> pd.Series:
    """Detect when bar range expands out of a recent volatility contraction."""
    bar_range = high - low
    avg_range = bar_range.rolling(length).mean()
    # Prior bars were compressed (below 80% of average range), current bar expands
    was_compressed = (bar_range.shift(1) < 0.8 * avg_range.shift(1)) & (
        bar_range.shift(2) < 0.85 * avg_range.shift(2)
    )
    is_expanding = bar_range > 1.15 * avg_range
    return was_compressed & is_expanding


def run(context: StrategyContext) -> BacktestResult:
    """Run the VWAP Squeeze Release strategy on cached intraday bars."""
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

    s = spot.reindex(index)
    ce = calls.reindex(index)
    pe = puts.reindex(index)
    day = index.normalize()
    clock = pd.Series(index.time, index=index)

    # Trend & Mean-Reversion Anchors
    spot_fast = ema(s["close"], context.fast)
    spot_slow = ema(s["close"], context.slow)
    spot_vwap = session_anchor(s)  # index volume is 0, so plain VWAP is NaN
    spot_atr = atr(s, context.atr_length)

    ce_vwap = vwap(ce)
    pe_vwap = vwap(pe)

    # Median option range avoids artificial ATR spikes when the rolling strike jumps
    ce_risk = (ce["high"] - ce["low"]).rolling(context.atr_length).median()
    pe_risk = (pe["high"] - pe["low"]).rolling(context.atr_length).median()

    # Volatility Squeeze + Expansion Trigger on Spot
    squeeze_triggered = _squeeze_release(s["close"], s["high"], s["low"], context.atr_length)

    # Strong directional candle body (closes in top/bottom 25% of range)
    candle_span = (s["high"] - s["low"]).replace(0, np.nan)
    bull_close_pos = (s["close"] - s["low"]) / candle_span >= 0.75
    bear_close_pos = (s["high"] - s["close"]) / candle_span >= 0.75

    # Pullback check: price recently tested near fast EMA or VWAP within last 3 bars
    near_support_zone = (
        s["low"].rolling(3).min() <= np.maximum(spot_fast, spot_vwap) * 1.0005
    )
    near_resistance_zone = (
        s["high"].rolling(3).max() >= np.minimum(spot_fast, spot_vwap) * 0.9995
    )

    in_window = (clock >= SESSION_START) & (clock <= SESSION_END)

    def has_strike_room(option: pd.DataFrame, risk: pd.Series, direction: int) -> pd.Series:
        if "strike" not in option.columns:
            return pd.Series(True, index=index)
        # Distance from current spot to the 25-point boundary that triggers a strike roll
        roll_boundary = option["strike"] + direction * (STRIKE_STEP / 2)
        spot_headroom = (roll_boundary - s["close"]) * direction
        projected_option_gain = spot_headroom * OPTION_DELTA
        required_target = risk * context.reward_risk
        return projected_option_gain >= required_target

    # Call (Bullish) Signal
    ce_raw = (
        in_window
        & squeeze_triggered
        & bull_close_pos
        & near_support_zone
        & (s["close"] > spot_vwap)
        & (spot_fast > spot_slow)
        & (ce["close"] > ce_vwap)
        & (ce["close"] > ce["open"])
        & (ce_risk > 0)
        & has_strike_room(ce, ce_risk, direction=1)
    ).fillna(False).astype(bool)

    # Put (Bearish) Signal
    pe_raw = (
        in_window
        & squeeze_triggered
        & bear_close_pos
        & near_resistance_zone
        & (s["close"] < spot_vwap)
        & (spot_fast < spot_slow)
        & (pe["close"] > pe_vwap)
        & (pe["close"] > pe["open"])
        & (pe_risk > 0)
        & has_strike_room(pe, pe_risk, direction=-1)
    ).fillna(False).astype(bool)

    # Cap at maximum 2 trades per day to avoid chop overtrading
    daily_signal_count = (ce_raw | pe_raw).astype(int).groupby(day).cumsum()
    valid_count = daily_signal_count <= 2

    bars = pd.DataFrame(
        {
            "spot_close": s["close"],
            "spot_atr": spot_atr,
            "nearest_support": spot_vwap,
            "nearest_resistance": spot_vwap,
            "ce_close": ce["close"],
            "ce_vwap": ce_vwap,
            "ce_atr": ce_risk,
            "ce_entry_signal": ce_raw & valid_count,
            "pe_close": pe["close"],
            "pe_vwap": pe_vwap,
            "pe_atr": pe_risk,
            "pe_entry_signal": pe_raw & valid_count,
        },
        index=index,
    )

    if context.start is not None:
        bars = bars.loc[bars.index >= context.start]

    keep = bars.index
    trades = simulate_atm_options(
        bars,
        ce.reindex(keep),
        pe.reindex(keep),
        ce_risk.reindex(keep),
        pe_risk.reindex(keep),
        reward_risk=context.reward_risk,
        slippage_bps=context.slippage_bps,
        fee_bps=context.fee_bps,
    )
    return BacktestResult(bars, trades, calculate_metrics(trades))
