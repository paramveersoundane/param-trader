"""Editable template for the NIFTY ATM weekly CE/PE support-resistance strategy.

Copy this module to add another strategy as ``backtest_<name>.py``. Keep the
``STRATEGY_NAME`` constant and implement ``run(context)`` to return a
``BacktestResult``. The runner supplies only local cached three-minute candles.
"""
from __future__ import annotations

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

STRATEGY_NAME = "NIFTY ATM Weekly EMA/VWAP + Support/Resistance"
STRATEGY_DESCRIPTION = (
    "Premium EMA(9/20) crossover and volume VWAP with prior-session NIFTY levels."
)
OHLCV = ["open", "high", "low", "close", "volume"]


def run(context: StrategyContext) -> BacktestResult:
    """Run this editable strategy against cached, session-aligned three-minute bars."""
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
    if not np.isfinite(near_atr) or not np.isfinite(far_atr) \
            or near_atr < 0 or far_atr < 0:
        raise ValueError("near_atr and far_atr must be finite and nonnegative")
    if not np.isfinite(reward_risk) or not np.isfinite(slippage_bps) \
            or not np.isfinite(fee_bps) or reward_risk <= 0 \
            or slippage_bps < 0 or fee_bps < 0:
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

    ce_fast, ce_slow = ema(ce["close"], fast), ema(ce["close"], slow)
    pe_fast, pe_slow = ema(pe["close"], fast), ema(pe["close"], slow)
    ce_vwap, pe_vwap = vwap(ce), vwap(pe)
    ce_atr, pe_atr = atr(ce, atr_length), atr(pe, atr_length)

    near_support = (
        spot["close"].sub(nearest_support).le(spot_atr * near_atr)
        & nearest_support.notna()
        & spot_atr.gt(0)
    )
    far_from_resistance = (
        nearest_resistance.isna()
        | nearest_resistance.sub(spot["close"]).ge(spot_atr * far_atr)
    )
    near_resistance = (
        nearest_resistance.sub(spot["close"]).le(spot_atr * near_atr)
        & nearest_resistance.notna()
        & spot_atr.gt(0)
    )
    far_from_support = (
        nearest_support.isna()
        | spot["close"].sub(nearest_support).ge(spot_atr * far_atr)
    )

    ce_cross = ce_fast.gt(ce_slow) & ce_fast.shift(1).le(ce_slow.shift(1))
    pe_cross = pe_fast.gt(pe_slow) & pe_fast.shift(1).le(pe_slow.shift(1))
    ce_signal = (
        ce_cross & ce["close"].gt(ce_vwap) & near_support & far_from_resistance
    ).fillna(False) & stable_contract_bars(ce)
    pe_signal = (
        pe_cross & pe["close"].gt(pe_vwap) & near_resistance & far_from_support
    ).fillna(False) & stable_contract_bars(pe)

    bars = pd.DataFrame({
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
    }, index=common_index)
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
