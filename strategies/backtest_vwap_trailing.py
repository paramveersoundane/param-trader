"""VWAP Pullback + Squeeze Breakout with Dynamic ATR Trailing Stop-Loss.

Uses a custom bar-by-bar trailing stop engine inside run() to lock in option
gains before a 50-point NIFTY ATM strike roll forces an exit.
"""
from __future__ import annotations

from datetime import time

import numpy as np
import pandas as pd

from analysis.backtest import BacktestResult, calculate_metrics, empty_backtest
from analysis.indicators import atr, ema, session_anchor, vwap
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
    pending: dict | None = None  # signal seen; fill at the next candle's open

    cost_rate = (slippage_bps + fee_bps) / 10000.0
    sides = {"CE": (ce, ce_risk), "PE": (pe, pe_risk)}

    def strike_at(frame: pd.DataFrame, ts) -> float | None:
        return float(frame.at[ts, "strike"]) if "strike" in frame.columns else None

    def close(exit_time, exit_price: float, reason: str) -> None:
        gross = exit_price - pos["entry_price"]
        costs = (pos["entry_price"] + exit_price) * cost_rate
        trades.append({
            "entry_time": pos["entry_time"], "exit_time": exit_time,
            "side": pos["side"], "strike": pos["strike"],
            "entry_price": pos["entry_price"], "exit_price": exit_price,
            "net_points": gross - costs, "exit_reason": reason,
        })

    for ts, row in bars.iterrows():
        current_day = ts.normalize()
        current_time = ts.time()

        # 1. Fill the previous candle's signal, only in the same session and contract.
        if pending is not None:
            frame, _ = sides[pending["side"]]
            if (pos is None and current_day == pending["day"] and current_time < EOD_EXIT
                    and strike_at(frame, ts) == pending["strike"]):
                entry_px = float(frame.at[ts, "open"])
                pos = {
                    **pending, "entry_time": ts, "entry_price": entry_px,
                    "highest_high": entry_px,
                    "stop_loss": entry_px - pending["init_risk"],
                    "be_locked": False, "is_trailing": False,
                    "last_close": entry_px, "last_time": ts,
                }
            pending = None

        # 2. Manage the open position.
        if pos is not None:
            opt_df, risk_series = sides[pos["side"]]
            o_open, o_high, o_low, o_close = (
                float(opt_df.at[ts, c]) for c in ("open", "high", "low", "close"))
            cur_risk = float(risk_series.at[ts])

            # A new session or ATM strike means this candle is not the held contract,
            # so exit at the held contract's last mark.
            if current_day != pos["day"]:
                close(pos["last_time"], pos["last_close"], "session_roll")
                pos = None
            elif strike_at(opt_df, ts) != pos["strike"]:
                close(pos["last_time"], pos["last_close"], "strike_roll")
                pos = None
            elif o_low <= pos["stop_loss"]:
                close(ts, min(o_open, pos["stop_loss"]),
                      "trailing_sl" if pos["is_trailing"] else "stop_loss")
                pos = None
            elif current_time >= EOD_EXIT:
                close(ts, o_close, "eod_exit")
                pos = None
            else:
                pos["last_close"], pos["last_time"] = o_close, ts
                # The raised stop applies from the next candle.
                pos["highest_high"] = max(pos["highest_high"], o_high)
                unrealized_r = (pos["highest_high"] - pos["entry_price"]) / pos["init_risk"]

                if unrealized_r >= BREAKEVEN_TRIGGER_R and not pos["be_locked"]:
                    be_level = pos["entry_price"] * (1.0 + 2.0 * cost_rate)
                    if be_level > pos["stop_loss"]:
                        pos["stop_loss"] = be_level
                        pos["be_locked"] = True

                if unrealized_r >= TRAIL_START_R:
                    trail_dist = TRAIL_ATR_MULT * (
                        cur_risk if np.isfinite(cur_risk) and cur_risk > 0
                        else pos["init_risk"])
                    new_sl = pos["highest_high"] - trail_dist
                    if new_sl > pos["stop_loss"]:
                        pos["stop_loss"] = new_sl
                        pos["is_trailing"] = True

        # 3. Look for a new signal when flat and inside the session window.
        if pos is None and SESSION_START <= current_time < SESSION_END:
            side = "CE" if row["ce_entry_signal"] else "PE" if row["pe_entry_signal"] else None
            if side:
                frame, risk_series = sides[side]
                init_r = float(risk_series.at[ts])
                if np.isfinite(init_r) and init_r > 0:
                    pending = {"side": side, "day": current_day,
                               "strike": strike_at(frame, ts), "init_risk": init_r}

    if pos is not None:
        close(pos["last_time"], pos["last_close"], "data_end")

    return pd.DataFrame(trades, columns=[
        "entry_time", "exit_time", "side", "strike", "entry_price", "exit_price",
        "net_points", "exit_reason",
    ])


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
    spot_vwap = session_anchor(s)  # index volume is 0, so plain VWAP is NaN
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