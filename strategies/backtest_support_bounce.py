"""Support bounce to resistance (CE) and the mirror-image rejection (PE).

CE: spot tested a prior-day pivot support in the last 30 minutes, holds above it,
spot EMA fast > slow, and the CE premium is above its VWAP. PE is the mirror.
"""
from __future__ import annotations

from datetime import time

import numpy as np
import pandas as pd

from analysis.backtest import (BacktestResult, calculate_metrics, empty_backtest,
                               simulate_atm_options)
from analysis.indicators import atr, ema, previous_day_pivots, vwap
from strategies.contracts import StrategyContext

STRATEGY_NAME = "NIFTY Support Bounce to Resistance"
STRATEGY_DESCRIPTION = (
    "Prior-day pivot test, then EMA trend and option VWAP confirmation; "
    "up to two signals per side per day."
)

TOUCH_BARS = 10  # 30 minutes of three-minute bars
MAX_PER_DAY = 2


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

    s, ce, pe = spot.reindex(index), calls.reindex(index), puts.reindex(index)
    day = index.normalize()
    spot_atr = atr(spot, context.atr_length).reindex(index)
    trend = (ema(spot["close"], context.fast) - ema(spot["close"], context.slow)).reindex(index)
    levels = previous_day_pivots(spot).reindex(index).to_numpy(dtype="float64")

    support = np.full(len(index), np.nan)
    resistance = np.full(len(index), np.nan)
    for i, (close, row) in enumerate(zip(s["close"].to_numpy(), levels)):
        row = row[np.isfinite(row)]
        if (row <= close).any():
            support[i] = row[row <= close].max()
        if (row > close).any():
            resistance[i] = row[row > close].min()
    support, resistance = pd.Series(support, index), pd.Series(resistance, index)

    window = pd.Series((index.time >= time(9, 30)) & (index.time <= time(14, 30)), index)
    near = context.near_atr * spot_atr
    recent_low = s["low"].groupby(day).transform(lambda x: x.rolling(TOUCH_BARS, 1).min())
    recent_high = s["high"].groupby(day).transform(lambda x: x.rolling(TOUCH_BARS, 1).max())
    ce_touch = window & (recent_low <= support + near) & (resistance - s["close"] >= spot_atr)
    pe_touch = window & (recent_high >= resistance - near) & (s["close"] - support >= spot_atr)

    ce_vwap, pe_vwap = vwap(ce), vwap(pe)
    ce_setup = ce_touch & (trend > 0) & (ce["close"] > ce_vwap)
    pe_setup = pe_touch & (trend < 0) & (pe["close"] > pe_vwap)

    def first_bars(setup: pd.Series) -> pd.Series:
        """Signal only when a setup appears, capped per day."""
        setup = setup.fillna(False).astype(bool)
        new = setup & ~setup.groupby(day).shift(fill_value=False).astype(bool)
        return new & (new.astype(int).groupby(day).cumsum() <= MAX_PER_DAY)

    ce_risk = (ce["high"] - ce["low"]).rolling(context.atr_length).median() * 1.25
    pe_risk = (pe["high"] - pe["low"]).rolling(context.atr_length).median() * 1.25

    bars = pd.DataFrame({
        "spot_close": s["close"], "spot_atr": spot_atr,
        "nearest_support": support, "nearest_resistance": resistance,
        "ce_close": ce["close"], "pe_close": pe["close"],
        "ce_vwap": ce_vwap, "pe_vwap": pe_vwap,
        "ce_entry_signal": first_bars(ce_setup), "pe_entry_signal": first_bars(pe_setup),
        # Level test alone, used by the study script as a comparison.
        "ce_touch_signal": first_bars(ce_touch), "pe_touch_signal": first_bars(pe_touch),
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
