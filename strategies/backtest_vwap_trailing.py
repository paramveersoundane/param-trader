"""VWAP Pullback + Squeeze Breakout with Dynamic ATR Trailing Stop-Loss.

Uses a custom bar-by-bar trailing stop engine inside run() to lock in option
gains before a 50-point NIFTY ATM strike roll forces an exit.
"""
from __future__ import annotations

from datetime import time

import numpy as np
import pandas as pd

from analysis.backtest import BacktestResult, calculate_metrics, empty_backtest
from analysis.indicators import atr, ema, vwap
from strategies.contracts import StrategyContext

STRATEGY_NAME = "NIFTY ATM VWAP Squeeze (Trailing SL)"
STRATEGY_DESCRIPTION = (
    "Intraday VWAP/EMA pullback squeeze breakout managed with a breakeven lock "
    "and dynamic ATR trailing stop-loss, exiting cleanly on ATM strike rolls."
)

SESSION_START = time(9, 45)
SESSION_END = time(14, 15)
EOD_EXIT = time(15, 15)
STRIKE_STEP = 50
OPTION_DELTA = 0.52
MIN_OPTION_RISK = 3.0

# Trailing Stop Parameters
BREAKEVEN_TRIGGER_R = 0.8   # Move SL to breakeven after +0.8R gain
TRAIL_START_R = 1.2         # Start active trailing after +1.2R gain
TRAIL_ATR_MULT = 1.2        # Trail distance in multiples of option risk


def _squeeze_release(high: pd.Series, low: pd.Series, length: int) -> pd.Series:
    """Detect expansion out of a 2-bar volatility contraction."""
    bar_range = high - low
    avg_range = bar_range.rolling(length).mean()
    was_compressed = (bar_range.shift(1) < 0.90 * avg_range.shift(1)) & (
        bar_range.shift(2) < 0.95 * avg_range.shift(2)
    )
    is_expanding = bar_range > 1.05 * avg_range
    return was_compressed & is_expanding


def _simulate_trailing_options(
    bars: pd.DataFrame,
    ce: pd.DataFrame,
    pe: pd.DataFrame,
    ce_risk: pd.Series,
    pe_risk: pd.Series,
    slippage_bps: float,
    fee_bps: float,
) -> pd.DataFrame:
    """Simulate long option trades with breakeven + dynamic trailing stop-loss."""
    trades: list[dict] = []
    pos: dict | None = None

    cost_rate = (slippage_bps + fee_bps) / 10000.0
    has_ce_strike = "strike" in ce.columns
    has_pe_strike = "strike" in pe.columns

    for ts, row in bars.iterrows():
        current_day = ts.normalize()
        current_time = ts.time()

        # 1. Manage Open Position
        if pos is not None:
            opt_df = ce if pos["side"] == "CE" else pe
            risk_series = ce_risk if pos["side"] == "CE" else pe_risk
            has_strike = has_ce_strike if pos["side"] == "CE" else has_pe_strike

            o_open = float(opt_df.at[ts, "open"])
            o_high = float(opt_df.at[ts, "high"])
            o_low = float(opt_df.at[ts, "low"])
            o_close = float(opt_df.at[ts, "close"])
            cur_strike = float(opt_df.at[ts, "strike"]) if has_strike else pos["strike"]
            cur_risk = float(risk_series.at[ts])

            exit_price: float | None = None
            exit_reason: str | None = None

            # Check forced exits first: new day, EOD, or ATM strike roll
            if current_day != pos["day"]:
                exit_price, exit_reason = o_open, "session_roll"
            elif has_strike and cur_strike != pos["strike"]:
                exit_price, exit_reason = o_open, "strike_roll"
            elif o_low <= pos["stop_loss"]:
                exit_price = min(o_open, pos["stop_loss"])
                exit_reason = "trailing_sl" if pos["is_trailing"] else "stop_loss"
            elif current_time >= EOD_EXIT:
                exit_price, exit_reason = o_close, "eod_exit"

            if exit_price is not None:
                gross_pnl = exit_price - pos["entry_price"]
                costs = (pos["entry_price"] + exit_price) * cost_rate
                net_pnl = gross_pnl - costs
                trades.append(
                    {
                        "entry_time": pos["entry_time"],
                        "exit_time": ts,
                        "side": pos["side"],
                        "strike": pos["strike"],
                        "entry_price": pos["entry_price"],
                        "exit_price": exit_price,
                        "net_points": net_pnl,
                        "exit_reason": exit_reason,
                    }
                )
                pos = None
            else:
                # Update trailing stop-loss using intrabar high
                if o_high > pos["highest_high"]:
                    pos["highest_high"] = o_high

                unrealized_r = (pos["highest_high"] - pos["entry_price"]) / pos["init_risk"]

                # Step A: Lock breakeven + costs
                if unrealized_r >= BREAKEVEN_TRIGGER_R and not pos["be_locked"]:
                    be_level = pos["entry_price"] * (1.0 + 2.0 * cost_rate)
                    if be_level > pos["stop_loss"]:
                        pos["stop_loss"] = be_level
                        pos["be_locked"] = True

                # Step B: Trail below highest high using dynamic option risk
                if unrealized_r >= TRAIL_START_R:
                    trail_dist = TRAIL_ATR_MULT * (
                        cur_risk if np.isfinite(cur_risk) and cur_risk > 0 else pos["init_risk"]
                    )
                    new_sl = pos["highest_high"] - trail_dist
                    if new_sl > pos["stop_loss"]:
                        pos["stop_loss"] = new_sl
                        pos["is_trailing"] = True

        # 2. Check New Entries (if flat and within session window)
        if pos is None and SESSION_START <= current_time < SESSION_END:
            if row["ce_entry_signal"]:
                entry_px = float(ce.at[ts, "close"])
                init_r = float(ce_risk.at[ts])
                strike = float(ce.at[ts, "strike"]) if has_ce_strike else np.nan
                pos = {
                    "side": "CE",
                    "day": current_day,
                    "entry_time": ts,
                    "strike": strike,
                    "entry_price": entry_px,
                    "init_risk": init_r,
                    "highest_high": entry_px,
                    "stop_loss": entry_px - init_r,
                    "be_locked": False,
                    "is_trailing": False,
                }
            elif row["pe_entry_signal"]:
                entry_px = float(pe.at[ts, "close"])
                init_r = float(pe_risk.at[ts])
                strike = float(pe.at[ts, "strike"]) if has_pe_strike else np.nan
                pos = {
                    "side": "PE",
                    "day": current_day,
                    "entry_time": ts,
                    "strike": strike,
                    "entry_price": entry_px,
                    "init_risk": init_r,
                    "highest_high": entry_px,
                    "stop_loss": entry_px - init_r,
                    "be_locked": False,
                    "is_trailing": False,
                }

    if not trades:
        return pd.DataFrame(
            columns=[
                "entry_time",
                "exit_time",
                "side",
                "strike",
                "entry_price",
                "exit_price",
                "net_points",
                "exit_reason",
            ]
        )
    return pd.DataFrame(trades)


def run(context: StrategyContext) -> BacktestResult:
    """Run the VWAP Squeeze strategy with dynamic trailing stop-loss."""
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

    # Indicators
    spot_fast = ema(s["close"], context.fast)
    spot_slow = ema(s["close"], context.slow)
    spot_vwap = vwap(s)
    spot_atr = atr(s, context.atr_length)

    ce_vwap = vwap(ce)
    pe_vwap = vwap(pe)

    ce_raw_risk = (ce["high"] - ce["low"]).rolling(context.atr_length).median()
    pe_raw_risk = (pe["high"] - pe["low"]).rolling(context.atr_length).median()
    ce_risk = ce_raw_risk.clip(lower=MIN_OPTION_RISK)
    pe_risk = pe_raw_risk.clip(lower=MIN_OPTION_RISK)

    squeeze_triggered = _squeeze_release(s["high"], s["low"], context.atr_length)
    candle_span = (s["high"] - s["low"]).replace(0, np.nan)
    bull_close_pos = (s["close"] - s["low"]) / candle_span >= 0.65
    bear_close_pos = (s["high"] - s["close"]) / candle_span >= 0.65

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
        # Ensure at least enough room to reach the trailing trigger (1.2R)
        return (spot_headroom * OPTION_DELTA) >= (risk * TRAIL_START_R)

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
    trades = _simulate_trailing_options(
        bars,
        ce.reindex(keep),
        pe.reindex(keep),
        ce_risk.reindex(keep),
        pe_risk.reindex(keep),
        slippage_bps=context.slippage_bps,
        fee_bps=context.fee_bps,
    )
    return BacktestResult(bars, trades, calculate_metrics(trades))