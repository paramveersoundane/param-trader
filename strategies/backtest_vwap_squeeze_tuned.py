"""Tuned VWAP Pullback + Volatility Squeeze Breakout for Rolling ATM Options.

Calibrated for 3-minute NIFTY candles with dynamic ATR pullback zones, realistic
compression thresholds, and strike-roll-safe profit targets.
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

STRATEGY_NAME = "NIFTY ATM VWAP Pullback + Squeeze (Tuned)"
STRATEGY_DESCRIPTION = (
    "Tuned 3-min VWAP/EMA pullback with volatility expansion release, dynamic ATR "
    "proximity, minimum option risk floor, and roll-safe profit targets."
)

SESSION_START = time(9, 45)
SESSION_END = time(14, 15)
STRIKE_STEP = 50
OPTION_DELTA = 0.52
MAX_EFFECTIVE_RR = 1.35  # Prevents targets from sitting beyond the 25-pt roll boundary
MIN_OPTION_RISK = 3.0    # Minimum option points for stop-loss to avoid spread noise


def _squeeze_release(high: pd.Series, low: pd.Series, length: int) -> pd.Series:
    """Detect expansion out of a mild 2-bar volatility contraction."""
    bar_range = high - low
    avg_range = bar_range.rolling(length).mean()
    was_compressed = (bar_range.shift(1) < 0.90 * avg_range.shift(1)) & (
        bar_range.shift(2) < 0.95 * avg_range.shift(2)
    )
    is_expanding = bar_range > 1.05 * avg_range
    return was_compressed & is_expanding


def run(context: StrategyContext) -> BacktestResult:
    """Run the tuned VWAP Squeeze Release strategy."""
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

    # Cap reward_risk so take-profit is reachable before a 50-pt ATM strike roll
    effective_rr = min(context.reward_risk, MAX_EFFECTIVE_RR)

    # Indicators
    spot_fast = ema(s["close"], context.fast)
    spot_slow = ema(s["close"], context.slow)
    spot_vwap = session_anchor(s)  # index volume is 0, so plain VWAP is NaN
    spot_atr = atr(s, context.atr_length)

    ce_vwap = vwap(ce)
    pe_vwap = vwap(pe)

    # Median option range with a floor to survive bid-ask/tick noise
    ce_raw_risk = (ce["high"] - ce["low"]).rolling(context.atr_length).median()
    pe_raw_risk = (pe["high"] - pe["low"]).rolling(context.atr_length).median()
    ce_risk = ce_raw_risk.clip(lower=MIN_OPTION_RISK)
    pe_risk = pe_raw_risk.clip(lower=MIN_OPTION_RISK)

    # Volatility expansion & directional close conviction
    squeeze_triggered = _squeeze_release(s["high"], s["low"], context.atr_length)
    candle_span = (s["high"] - s["low"]).replace(0, np.nan)
    bull_close_pos = (s["close"] - s["low"]) / candle_span >= 0.65
    bear_close_pos = (s["high"] - s["close"]) / candle_span >= 0.65

    # Dynamic ATR pullback check over the last 5 bars
    pullback_buffer = 0.20 * spot_atr
    near_support_zone = (
        s["low"].rolling(5).min() <= np.maximum(spot_fast, spot_vwap) + pullback_buffer
    )
    near_resistance_zone = (
        s["high"].rolling(5).max() >= np.minimum(spot_fast, spot_vwap) - pullback_buffer
    )

    in_window = (clock >= SESSION_START) & (clock <= SESSION_END)

    def has_strike_room(option: pd.DataFrame, risk: pd.Series, direction: int) -> pd.Series:
        if "strike" not in option.columns:
            return pd.Series(True, index=index)
        roll_boundary = option["strike"] + direction * (STRIKE_STEP / 2)
        spot_headroom = (roll_boundary - s["close"]) * direction
        projected_option_gain = spot_headroom * OPTION_DELTA
        required_target = risk * effective_rr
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
        & (ce_raw_risk > 0)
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
        & (pe_raw_risk > 0)
        & has_strike_room(pe, pe_risk, direction=-1)
    ).fillna(False).astype(bool)

    # Allow up to 2 high-conviction signals per day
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
        reward_risk=effective_rr,
        slippage_bps=context.slippage_bps,
        fee_bps=context.fee_bps,
    )
    return BacktestResult(bars, trades, calculate_metrics(trades))
