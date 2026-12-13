"""Intraday option-premium backtesting helpers."""
from __future__ import annotations

from dataclasses import dataclass
import numpy as np
import pandas as pd

from analysis.indicators import atr, ema, vwap

OHLCV = ["open", "high", "low", "close", "volume"]
TRADE_COLUMNS = [
    "signal_time",
    "entry_time",
    "exit_time",
    "entry_price",
    "stop_price",
    "target_price",
    "exit_price",
    "exit_reason",
    "risk_points",
    "gross_points",
    "fees_points",
    "net_points",
    "r_multiple",
]


@dataclass(frozen=True)
class BacktestResult:
    bars: pd.DataFrame
    trades: pd.DataFrame
    metrics: dict[str, float | int | None]


def aggregate_intraday(candles: pd.DataFrame, minutes: int = 3) -> pd.DataFrame:
    """Aggregate session bars and mark bars containing mixed strikes."""
    if minutes < 1:
        raise ValueError("minutes must be positive")
    missing = set(OHLCV) - set(candles.columns)
    if missing:
        raise ValueError(f"Missing OHLCV columns: {', '.join(sorted(missing))}")
    if not isinstance(candles.index, pd.DatetimeIndex) or candles.index.tz is None:
        raise ValueError("candles must have a timezone-aware DatetimeIndex")
    if candles.empty:
        columns = OHLCV + (["strike"] if "strike" in candles.columns else [])
        return candles.loc[:, columns].copy()

    ordered = candles.sort_index()
    sessions = []
    for _, session in ordered.groupby(ordered.index.date, sort=True):
        bars = session.resample(
            f"{minutes}min",
            origin="start_day",
            offset="15min",
            label="left",
            closed="left",
        ).agg({
            "open": "first",
            "high": "max",
            "low": "min",
            "close": "last",
            "volume": "sum",
        })
        if "strike" in session.columns:
            bars["strike"] = session["strike"].resample(
                f"{minutes}min",
                origin="start_day",
                offset="15min",
                label="left",
                closed="left",
            ).apply(
                lambda values: (
                    values.iloc[0]
                    if values.notna().all() and values.nunique() == 1
                    else float("nan")
                )
            )
        sessions.append(bars.dropna(subset=["open", "high", "low", "close"]))
    result = pd.concat(sessions).sort_index()
    result.index.name = candles.index.name
    columns = OHLCV + (["strike"] if "strike" in result.columns else [])
    return result[columns]


def stable_contract_bars(candles: pd.DataFrame) -> pd.Series:
    """Mark bars whose option strike matches the preceding bar."""
    if "strike" not in candles.columns:
        return pd.Series(True, index=candles.index, dtype=bool)
    strike = candles["strike"]
    return (strike.notna() & strike.eq(strike.shift())).fillna(False)


def _close_trade(
    position: dict,
    exit_time: pd.Timestamp,
    raw_exit: float,
    reason: str,
    slippage_bps: float,
    fee_bps: float,
) -> dict:
    exit_price = raw_exit * (1 - slippage_bps / 10_000)
    gross = exit_price - position["entry_price"]
    fees = (position["entry_price"] + exit_price) * fee_bps / 10_000
    net = gross - fees
    return {
        "signal_time": position["signal_time"],
        "entry_time": position["entry_time"],
        "exit_time": exit_time,
        "entry_price": position["entry_price"],
        "stop_price": position["stop_price"],
        "target_price": position["target_price"],
        "exit_price": exit_price,
        "exit_reason": reason,
        "risk_points": position["risk_points"],
        "gross_points": gross,
        "fees_points": fees,
        "net_points": net,
        "r_multiple": net / position["risk_points"],
    }


def _close_option_trade(
    position: dict,
    exit_time: pd.Timestamp,
    exit_price: float,
    reason: str,
    slippage_bps: float,
    fee_bps: float,
) -> dict:
    trade = _close_trade(
        position, exit_time, exit_price, reason, slippage_bps, fee_bps
    )
    trade["option_type"] = position["option_type"]
    trade["contract_strike"] = position.get("contract_strike")
    return trade


def simulate_long_only(
    candles: pd.DataFrame,
    entry_signals: pd.Series,
    risk_distance: pd.Series,
    *,
    reward_risk: float = 2.0,
    slippage_bps: float = 0.0,
    fee_bps: float = 0.0,
) -> pd.DataFrame:
    """Enter on the next bar open; stop-first when both stop and target trade in one bar."""
    if reward_risk <= 0 or slippage_bps < 0 or fee_bps < 0:
        raise ValueError("reward_risk must be positive; costs cannot be negative")
    if candles.empty:
        return pd.DataFrame(columns=TRADE_COLUMNS)

    signals = entry_signals.reindex(candles.index).fillna(False).astype(bool).to_numpy()
    risks = risk_distance.reindex(candles.index).to_numpy(dtype="float64")
    trades = []
    position = None

    for i, (timestamp, bar) in enumerate(candles.iterrows()):
        day = timestamp.date()
        had_position = position is not None

        if position is not None:
            opening = float(bar["open"])
            low, high = float(bar["low"]), float(bar["high"])
            if opening <= position["stop_price"]:
                exit_price, reason = opening, "stop"
            elif opening >= position["target_price"]:
                exit_price, reason = opening, "target"
            elif low <= position["stop_price"] and high >= position["target_price"]:
                exit_price, reason = position["stop_price"], "stop"
            elif low <= position["stop_price"]:
                exit_price, reason = position["stop_price"], "stop"
            elif high >= position["target_price"]:
                exit_price, reason = position["target_price"], "target"
            else:
                exit_price, reason = None, ""

            if exit_price is not None:
                trades.append(_close_trade(
                    position, timestamp, exit_price, reason, slippage_bps, fee_bps
                ))
                position = None

        if position is not None and (
            i == len(candles) - 1 or candles.index[i + 1].date() != day
        ):
            trades.append(_close_trade(
                position, timestamp, float(bar["close"]), "session close",
                slippage_bps, fee_bps,
            ))
            position = None

        if had_position or position is not None or i == 0:
            continue
        signal_i = i - 1
        if not signals[signal_i] or candles.index[signal_i].date() != day:
            continue
        risk = risks[signal_i]
        if not np.isfinite(risk) or risk <= 0:
            continue

        entry_price = float(bar["open"]) * (1 + slippage_bps / 10_000)
        position = {
            "signal_time": candles.index[signal_i],
            "entry_time": timestamp,
            "entry_price": entry_price,
            "risk_points": float(risk),
            "stop_price": entry_price - float(risk),
            "target_price": entry_price + float(risk) * reward_risk,
        }

        opening = float(bar["open"])
        low, high = float(bar["low"]), float(bar["high"])
        if opening <= position["stop_price"]:
            exit_price, reason = opening, "stop"
        elif opening >= position["target_price"]:
            exit_price, reason = opening, "target"
        elif low <= position["stop_price"] and high >= position["target_price"]:
            exit_price, reason = position["stop_price"], "stop"
        elif low <= position["stop_price"]:
            exit_price, reason = position["stop_price"], "stop"
        elif high >= position["target_price"]:
            exit_price, reason = position["target_price"], "target"
        else:
            exit_price, reason = None, ""
        if exit_price is not None:
            trades.append(_close_trade(
                position, timestamp, exit_price, reason, slippage_bps, fee_bps
            ))
            position = None
        elif i == len(candles) - 1 or candles.index[i + 1].date() != day:
            trades.append(_close_trade(
                position, timestamp, float(bar["close"]), "session close",
                slippage_bps, fee_bps,
            ))
            position = None

    return pd.DataFrame(trades, columns=TRADE_COLUMNS)


def calculate_metrics(trades: pd.DataFrame) -> dict[str, float | int | None]:
    if trades.empty:
        return {
            "trades": 0,
            "wins": 0,
            "losses": 0,
            "win_rate_pct": 0.0,
            "net_points": 0.0,
            "expectancy_points": 0.0,
            "max_drawdown_points": 0.0,
            "profit_factor": None,
        }
    results = trades["net_points"]
    gains = float(results[results > 0].sum())
    losses = float(-results[results < 0].sum())
    equity = results.cumsum()
    drawdown = equity - equity.cummax().clip(lower=0)
    return {
        "trades": len(trades),
        "wins": int((results > 0).sum()),
        "losses": int((results < 0).sum()),
        "win_rate_pct": float((results > 0).mean() * 100),
        "net_points": float(results.sum()),
        "expectancy_points": float(results.mean()),
        "max_drawdown_points": float(-drawdown.min()),
        "profit_factor": gains / losses if losses else None,
    }


def backtest_ema_vwap(
    candles: pd.DataFrame,
    *,
    start: pd.Timestamp | None = None,
    fast: int = 9,
    slow: int = 21,
    atr_length: int = 14,
    reward_risk: float = 2.0,
    slippage_bps: float = 0.0,
    fee_bps: float = 0.0,
) -> BacktestResult:
    """Backtest long entries on an option premium's EMA cross above VWAP."""
    if fast < 1 or slow < 1 or fast >= slow:
        raise ValueError("fast and slow must be positive, with fast less than slow")
    if candles.empty:
        empty = candles.copy()
        trades = pd.DataFrame(columns=TRADE_COLUMNS)
        return BacktestResult(empty, trades, calculate_metrics(trades))

    fast_ema = ema(candles["close"], fast)
    slow_ema = ema(candles["close"], slow)
    average_range = atr(candles, atr_length)
    session_vwap = vwap(candles)
    cross_up = fast_ema.gt(slow_ema) & fast_ema.shift(1).le(slow_ema.shift(1))
    signals = (cross_up & candles["close"].gt(session_vwap)).fillna(False)

    selected = candles.index >= start if start is not None else np.ones(len(candles), dtype=bool)
    bars = candles.loc[selected].copy()
    bars["ema_fast"] = fast_ema.loc[bars.index]
    bars["ema_slow"] = slow_ema.loc[bars.index]
    bars["atr"] = average_range.loc[bars.index]
    bars["vwap"] = session_vwap.loc[bars.index]
    bars["entry_signal"] = signals.loc[bars.index]
    trades = simulate_long_only(
        bars,
        bars["entry_signal"],
        bars["atr"],
        reward_risk=reward_risk,
        slippage_bps=slippage_bps,
        fee_bps=fee_bps,
    )
    return BacktestResult(bars, trades, calculate_metrics(trades))


def backtest_atm_weekly_options(
    underlying: pd.DataFrame,
    calls: pd.DataFrame,
    puts: pd.DataFrame,
    *,
    start: pd.Timestamp | None = None,
    fast: int = 9,
    slow: int = 20,
    atr_length: int = 14,
    near_atr: float = 0.5,
    far_atr: float = 2.0,
    reward_risk: float = 2.0,
    slippage_bps: float = 0.0,
    fee_bps: float = 0.0,
) -> BacktestResult:
    """Compatibility wrapper for the editable NIFTY strategy script."""
    from strategies.backtest_n import run
    from strategies.contracts import StrategyContext

    return run(
        StrategyContext(
            underlying=underlying,
            calls=calls,
            puts=puts,
            start=start,
            fast=fast,
            slow=slow,
            atr_length=atr_length,
            near_atr=near_atr,
            far_atr=far_atr,
            reward_risk=reward_risk,
            slippage_bps=slippage_bps,
            fee_bps=fee_bps,
        )
    )


def empty_backtest(candles: pd.DataFrame) -> BacktestResult:
    trades = pd.DataFrame(columns=TRADE_COLUMNS + ["option_type"])
    return BacktestResult(candles.copy(), trades, calculate_metrics(trades))


def simulate_atm_options(
    signals: pd.DataFrame,
    calls: pd.DataFrame,
    puts: pd.DataFrame,
    call_risk: pd.Series,
    put_risk: pd.Series,
    *,
    reward_risk: float,
    slippage_bps: float,
    fee_bps: float,
) -> pd.DataFrame:
    """Simulate long options and close at the last mark before a strike change."""
    if ("strike" in calls.columns) != ("strike" in puts.columns):
        raise ValueError("CE and PE candles must both include strike metadata.")
    has_contract_metadata = "strike" in calls.columns
    trades = []
    position = None

    for i, timestamp in enumerate(signals.index):
        day = timestamp.date()
        had_position = position is not None
        if position is not None:
            candles = calls if position["option_type"] == "CE" else puts
            bar = candles.iloc[i]
            strike = (
                float(bar["strike"])
                if has_contract_metadata and pd.notna(bar["strike"])
                else None
            )
            if has_contract_metadata and strike != position["contract_strike"]:
                # This bar belongs to a different contract; its OHLC cannot exit this position.
                trade = _close_option_trade(
                    position,
                    position["last_mark_time"],
                    position["last_mark_price"],
                    "contract boundary",
                    slippage_bps,
                    fee_bps,
                )
                trades.append(trade)
                position = None
            else:
                opening, low, high = (
                    float(bar["open"]),
                    float(bar["low"]),
                    float(bar["high"]),
                )
                if opening <= position["stop_price"]:
                    exit_price, reason = opening, "stop"
                elif opening >= position["target_price"]:
                    exit_price, reason = opening, "target"
                elif low <= position["stop_price"] and high >= position["target_price"]:
                    exit_price, reason = position["stop_price"], "stop"
                elif low <= position["stop_price"]:
                    exit_price, reason = position["stop_price"], "stop"
                elif high >= position["target_price"]:
                    exit_price, reason = position["target_price"], "target"
                else:
                    exit_price, reason = None, ""

                if exit_price is not None:
                    trades.append(
                        _close_option_trade(
                            position, timestamp, exit_price, reason,
                            slippage_bps, fee_bps,
                        )
                    )
                    position = None
                else:
                    position["last_mark_price"] = float(bar["close"])
                    position["last_mark_time"] = timestamp

        if position is not None and (
            i == len(signals) - 1 or signals.index[i + 1].date() != day
        ):
            candles = calls if position["option_type"] == "CE" else puts
            trade = _close_option_trade(
                position,
                timestamp,
                float(candles.iloc[i]["close"]),
                "session close",
                slippage_bps,
                fee_bps,
            )
            trades.append(trade)
            position = None

        if had_position or position is not None or i == 0:
            continue
        signal_i = i - 1
        if signals.index[signal_i].date() != day:
            continue
        ce_signal = bool(signals["ce_entry_signal"].iloc[signal_i])
        pe_signal = bool(signals["pe_entry_signal"].iloc[signal_i])
        if not ce_signal and not pe_signal:
            continue
        if ce_signal and pe_signal:
            ce_distance = (
                signals["spot_close"].iloc[signal_i]
                - signals["nearest_support"].iloc[signal_i]
            )
            pe_distance = (
                signals["nearest_resistance"].iloc[signal_i]
                - signals["spot_close"].iloc[signal_i]
            )
            spot_range = signals["spot_atr"].iloc[signal_i]
            option_type = "CE" if ce_distance / spot_range <= pe_distance / spot_range else "PE"
        else:
            option_type = "CE" if ce_signal else "PE"

        candles = calls if option_type == "CE" else puts
        risks = call_risk if option_type == "CE" else put_risk
        contract_strike = None
        if has_contract_metadata:
            signal_strike = candles["strike"].iloc[signal_i]
            entry_strike = candles["strike"].iloc[i]
            if (
                pd.isna(signal_strike)
                or pd.isna(entry_strike)
                or signal_strike != entry_strike
            ):
                continue
            contract_strike = float(entry_strike)
        risk = float(risks.iloc[signal_i])
        if not np.isfinite(risk) or risk <= 0:
            continue

        entry_price = float(candles.iloc[i]["open"]) * (1 + slippage_bps / 10_000)
        position = {
            "signal_time": signals.index[signal_i],
            "entry_time": timestamp,
            "entry_price": entry_price,
            "risk_points": risk,
            "stop_price": entry_price - risk,
            "target_price": entry_price + risk * reward_risk,
            "option_type": option_type,
            "contract_strike": contract_strike,
            "last_mark_price": float(candles.iloc[i]["close"]),
            "last_mark_time": timestamp,
        }

        bar = candles.iloc[i]
        opening, low, high = float(bar["open"]), float(bar["low"]), float(bar["high"])
        if opening <= position["stop_price"]:
            exit_price, reason = opening, "stop"
        elif opening >= position["target_price"]:
            exit_price, reason = opening, "target"
        elif low <= position["stop_price"] and high >= position["target_price"]:
            exit_price, reason = position["stop_price"], "stop"
        elif low <= position["stop_price"]:
            exit_price, reason = position["stop_price"], "stop"
        elif high >= position["target_price"]:
            exit_price, reason = position["target_price"], "target"
        else:
            exit_price, reason = None, ""
        if exit_price is not None:
            trade = _close_option_trade(
                position, timestamp, exit_price, reason, slippage_bps, fee_bps
            )
            trades.append(trade)
            position = None
        elif i == len(signals) - 1 or signals.index[i + 1].date() != day:
            trade = _close_option_trade(
                position,
                timestamp,
                float(bar["close"]),
                "session close",
                slippage_bps,
                fee_bps,
            )
            trades.append(trade)
            position = None

    return pd.DataFrame(
        trades, columns=TRADE_COLUMNS + ["option_type", "contract_strike"]
    )
