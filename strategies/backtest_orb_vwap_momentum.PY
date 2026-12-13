"""NIFTY ATM Weekly High-Conviction Pivot Sweep & VWAP Reclaim strategy.

Save as ``strategies/backtest_orb_vwap_momentum.py``. Runs strictly on local
cached three-minute candles supplied via ``StrategyContext``.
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
    stable_contract_bars,
)
from analysis.indicators import atr, ema, previous_day_pivots, vwap
from strategies.contracts import StrategyContext

STRATEGY_NAME = "NIFTY ATM Weekly Filtered Pivot Reversal"
STRATEGY_DESCRIPTION = (
    "High-conviction reversal at prior-day pivot extremes with strike-jump filtering, "
    "spot EMA confirmation, option VWAP reclaim, and 1-trade-per-day cap."
)
OHLCV = ["open", "high", "low", "close", "volume"]


def run(context: StrategyContext) -> BacktestResult:
    """Run the Filtered Pivot Sweep & Option VWAP Reversal strategy."""
    underlying = context.underlying
    calls = context.calls
    puts = context.puts
    fast = context.fast
    slow = context.slow
    atr_length = context.atr_length
    near_atr = context.near_atr
    far_atr = context.far_atr
    reward_risk = context.reward_risk
    slippage_bps = context.slippage_bps
    fee_bps = context.fee_bps

    if fast < 1 or slow < 1 or fast >= slow:
        raise ValueError("fast and slow must be positive, with fast less than slow")
    if atr_length < 1:
        raise ValueError("atr_length must be positive")
    if (
        not np.isfinite(near_atr)
        or not np.isfinite(far_atr)
        or near_atr < 0
        or far_atr < 0
    ):
        raise ValueError("near_atr and far_atr must be finite and nonnegative")
    if (
        not np.isfinite(reward_risk)
        or not np.isfinite(slippage_bps)
        or not np.isfinite(fee_bps)
        or reward_risk <= 0
        or slippage_bps < 0
        or fee_bps < 0
    ):
        raise ValueError(
            "reward_risk must be finite and positive; costs must be finite and nonnegative"
        )

    if underlying.empty or calls.empty or puts.empty:
        return empty_backtest(underlying)

    for label, frame in (
        ("underlying", underlying),
        ("calls", calls),
        ("puts", puts),
    ):
        missing = set(OHLCV) - set(frame.columns)
        if missing:
            raise ValueError(
                f"{label} candles are missing: {', '.join(sorted(missing))}"
            )
        if not isinstance(frame.index, pd.DatetimeIndex) or frame.index.tz is None:
            raise ValueError(f"{label} candles need a timezone-aware DatetimeIndex")

    common_index = (
        underlying.index.intersection(calls.index)
        .intersection(puts.index)
        .sort_values()
    )
    if common_index.empty:
        return empty_backtest(underlying)

    spot = underlying.reindex(common_index)
    ce = calls.reindex(common_index)
    pe = puts.reindex(common_index)

    spot_atr = atr(underlying, atr_length).reindex(common_index)
    spot_fast = ema(spot["close"], fast)
    spot_slow = ema(spot["close"], slow)
    levels = previous_day_pivots(underlying).reindex(common_index)

    nearest_support = pd.Series(float("nan"), index=common_index)
    nearest_resistance = pd.Series(float("nan"), index=common_index)

    pivot_values = levels.to_numpy(dtype="float64")
    spot_values = spot["close"].to_numpy(dtype="float64")
    for i, (close, row) in enumerate(zip(spot_values, pivot_values)):
        valid = row[np.isfinite(row)]
        below = valid[valid <= close]
        above = valid[valid > close]
        if len(below):
            nearest_support.iloc[i] = float(below.max())
        if len(above):
            nearest_resistance.iloc[i] = float(above.min())

    # Option indicators
    ce_fast, ce_slow = ema(ce["close"], fast), ema(ce["close"], slow)
    pe_fast, pe_slow = ema(pe["close"], fast), ema(pe["close"], slow)
    ce_vwap, pe_vwap = vwap(ce), vwap(pe)

    # Use 1.25x ATR to absorb normal intrabar noise without over-widening the 2R target
    ce_atr = atr(ce, atr_length) * 1.25
    pe_atr = atr(pe, atr_length) * 1.25

    # Detect rolling-strike switches (abnormal gap between prior close and current open)
    ce_no_roll_gap = (
        stable_contract_bars(ce)
        & (ce["open"] - ce["close"].shift(1)).abs().le(ce_atr * 0.75)
    )
    pe_no_roll_gap = (
        stable_contract_bars(pe)
        & (pe["open"] - pe["close"].shift(1)).abs().le(pe_atr * 0.75)
    )

    # Focused morning reversal window (09:45 to 12:30)
    bar_times = common_index.time
    in_trade_window = pd.Series(
        (bar_times >= time(9, 45)) & (bar_times <= time(12, 30)),
        index=common_index,
    )

    valid_volatility = spot_atr.gt(0) & ce_atr.gt(0) & pe_atr.gt(0)

    # Ensure ample room to opposite pivot level
    room_above = nearest_resistance.isna() | nearest_resistance.sub(spot["close"]).ge(
        spot_atr * far_atr
    )
    room_below = nearest_support.isna() | spot["close"].sub(nearest_support).ge(
        spot_atr * far_atr
    )

    # Strong candle body requirement (body >= 50% of total bar range)
    spot_range = (spot["high"] - spot["low"]).replace(0, np.nan)
    spot_strong_green = (spot["close"] - spot["open"]).ge(spot_range * 0.5)
    spot_strong_red = (spot["open"] - spot["close"]).ge(spot_range * 0.5)

    # Bullish Reversal (CE): Swept support, closed back above support + spot fast EMA
    support_zone = nearest_support + (spot_atr * near_atr)
    bullish_sweep = (
        nearest_support.notna()
        & (spot["low"].le(support_zone) | spot["low"].shift(1).le(support_zone.shift(1)))
        & spot["close"].gt(nearest_support)
        & spot["close"].gt(spot_fast)
        & spot_strong_green
    )

    # Bearish Reversal (PE): Swept resistance, closed back below resistance + spot fast EMA
    resistance_zone = nearest_resistance - (spot_atr * near_atr)
    bearish_sweep = (
        nearest_resistance.notna()
        & (spot["high"].ge(resistance_zone) | spot["high"].shift(1).ge(resistance_zone.shift(1)))
        & spot["close"].lt(nearest_resistance)
        & spot["close"].lt(spot_fast)
        & spot_strong_red
    )

    # Option Momentum Confirmation: Option above VWAP, fast > slow EMA, and strong green option candle
    ce_confirm = (
        ce_no_roll_gap
        & ce["close"].gt(ce_vwap)
        & ce_fast.gt(ce_slow)
        & ce["close"].gt(ce["open"])
        & (ce["close"].shift(1).le(ce_vwap.shift(1)) | ce_fast.shift(1).le(ce_slow.shift(1)))
    )
    pe_confirm = (
        pe_no_roll_gap
        & pe["close"].gt(pe_vwap)
        & pe_fast.gt(pe_slow)
        & pe["close"].gt(pe["open"])
        & (pe["close"].shift(1).le(pe_vwap.shift(1)) | pe_fast.shift(1).le(pe_slow.shift(1)))
    )

    raw_ce = (
        in_trade_window
        & valid_volatility
        & bullish_sweep
        & room_above
        & ce_confirm
    ).fillna(False)

    raw_pe = (
        in_trade_window
        & valid_volatility
        & bearish_sweep
        & room_below
        & pe_confirm
    ).fillna(False)

    # Cap at 1 signal per direction per session to eliminate choppy re-entries
    session_dates = common_index.normalize()
    ce_signal = raw_ce & (raw_ce.groupby(session_dates).cumsum() == 1)
    pe_signal = raw_pe & (raw_pe.groupby(session_dates).cumsum() == 1)

    bars = pd.DataFrame(
        {
            "spot_close": spot["close"],
            "spot_atr": spot_atr,
            "nearest_support": nearest_support,
            "nearest_resistance": nearest_resistance,
            "ce_close": ce["close"],
            "ce_vwap": ce_vwap,
            "ce_atr": ce_atr,
            "ce_entry_signal": ce_signal,
            "pe_close": pe["close"],
            "pe_vwap": pe_vwap,
            "pe_atr": pe_atr,
            "pe_entry_signal": pe_signal,
        },
        index=common_index,
    )

    if context.start is not None:
        bars = bars.loc[bars.index >= context.start]
        common_index = bars.index
        ce, pe = ce.reindex(common_index), pe.reindex(common_index)

    trades = simulate_atm_options(
        bars,
        ce,
        pe,
        ce_atr.reindex(common_index),
        pe_atr.reindex(common_index),
        reward_risk=reward_risk,
        slippage_bps=slippage_bps,
        fee_bps=fee_bps,
    )
    return BacktestResult(bars, trades, calculate_metrics(trades))
