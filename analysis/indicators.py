"""Indicators on OHLCV DataFrames (index = candle time, columns open/high/low/close/volume)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class VolumeProfile:
    bins: pd.DataFrame
    point_of_control: float | None
    value_area_high: float | None
    value_area_low: float | None


def _validate_length(length: int) -> None:
    if length < 1:
        raise ValueError("length must be at least 1")


def ema(series: pd.Series, length: int) -> pd.Series:
    """Exponential moving average."""
    _validate_length(length)
    return series.ewm(span=length, adjust=False).mean()


def sma(series: pd.Series, length: int) -> pd.Series:
    """Simple moving average; values appear once a full window is available."""
    _validate_length(length)
    return series.rolling(window=length, min_periods=length).mean()


def bollinger_bands(
    series: pd.Series, length: int = 20, deviations: float = 2.0
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Return middle, upper and lower Bollinger bands."""
    _validate_length(length)
    if deviations <= 0:
        raise ValueError("deviations must be positive")
    middle = sma(series, length)
    spread = series.rolling(window=length, min_periods=length).std(ddof=0) * deviations
    return middle, middle + spread, middle - spread


def true_range(df: pd.DataFrame) -> pd.Series:
    prev_close = df["close"].shift(1)
    ranges = pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - prev_close).abs(),
            (df["low"] - prev_close).abs(),
        ],
        axis=1,
    )
    return ranges.max(axis=1)


def atr(df: pd.DataFrame, length: int = 14) -> pd.Series:
    """Average True Range, Wilder smoothing. Result is in price points.

    The first value (at candle number `length`) is the plain average of the first `length`
    true ranges; earlier candles are NaN. This avoids a misleading spike at the start.
    """
    _validate_length(length)
    tr = true_range(df)
    if len(tr) < length:
        return pd.Series(float("nan"), index=df.index)
    seeded = tr.copy()
    seeded.iloc[: length - 1] = float("nan")
    seeded.iloc[length - 1] = tr.iloc[:length].mean()
    return seeded.ewm(alpha=1 / length, adjust=False).mean()


def supertrend(
    df: pd.DataFrame, length: int = 10, multiplier: float = 3.0
) -> pd.DataFrame:
    """Return Supertrend line and direction (1 bullish, -1 bearish)."""
    _validate_length(length)
    if multiplier <= 0:
        raise ValueError("multiplier must be positive")

    average_range = atr(df, length)
    midpoint = (df["high"] + df["low"]) / 2
    basic_upper = midpoint + multiplier * average_range
    basic_lower = midpoint - multiplier * average_range
    upper = pd.Series(float("nan"), index=df.index, dtype="float64")
    lower = pd.Series(float("nan"), index=df.index, dtype="float64")
    trend = pd.Series(float("nan"), index=df.index, dtype="float64")
    direction = pd.Series(float("nan"), index=df.index, dtype="float64")
    valid = average_range.first_valid_index()
    if valid is None:
        return pd.DataFrame({"supertrend": trend, "direction": direction})

    start = df.index.get_loc(valid)
    upper.iloc[start] = basic_upper.iloc[start]
    lower.iloc[start] = basic_lower.iloc[start]
    direction.iloc[start] = 1
    trend.iloc[start] = lower.iloc[start]
    for i in range(start + 1, len(df)):
        upper.iloc[i] = (
            basic_upper.iloc[i]
            if basic_upper.iloc[i] < upper.iloc[i - 1]
            or df["close"].iloc[i - 1] > upper.iloc[i - 1]
            else upper.iloc[i - 1]
        )
        lower.iloc[i] = (
            basic_lower.iloc[i]
            if basic_lower.iloc[i] > lower.iloc[i - 1]
            or df["close"].iloc[i - 1] < lower.iloc[i - 1]
            else lower.iloc[i - 1]
        )
        if df["close"].iloc[i] > upper.iloc[i - 1]:
            direction.iloc[i] = 1
        elif df["close"].iloc[i] < lower.iloc[i - 1]:
            direction.iloc[i] = -1
        else:
            direction.iloc[i] = direction.iloc[i - 1]
        trend.iloc[i] = lower.iloc[i] if direction.iloc[i] == 1 else upper.iloc[i]
    return pd.DataFrame({"supertrend": trend, "direction": direction})


def rsi(series: pd.Series, length: int = 14) -> pd.Series:
    """Relative Strength Index with Wilder smoothing and a length-change seed."""
    _validate_length(length)
    result = pd.Series(float("nan"), index=series.index, dtype="float64")
    if len(series) <= length:
        return result

    changes = series.diff()
    gains = changes.clip(lower=0)
    losses = -changes.clip(upper=0)
    average_gain = gains.iloc[1 : length + 1].mean()
    average_loss = losses.iloc[1 : length + 1].mean()

    def value(gain: float, loss: float) -> float:
        if loss == 0:
            return 50.0 if gain == 0 else 100.0
        return 100 - 100 / (1 + gain / loss)

    result.iloc[length] = value(average_gain, average_loss)
    for i in range(length + 1, len(series)):
        average_gain = ((length - 1) * average_gain + gains.iloc[i]) / length
        average_loss = ((length - 1) * average_loss + losses.iloc[i]) / length
        result.iloc[i] = value(average_gain, average_loss)
    return result


def macd(
    series: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Return MACD line, signal line and histogram."""
    for length in (fast, slow, signal):
        _validate_length(length)
    if fast >= slow:
        raise ValueError("fast length must be less than slow length")
    line = ema(series, fast) - ema(series, slow)
    signal_line = ema(line, signal)
    return line, signal_line, line - signal_line


def classic_pivots(df: pd.DataFrame) -> dict[str, float]:
    """Classic pivot levels calculated from the most recent completed prior day."""
    if df.empty:
        return {}
    return previous_day_pivots(df).iloc[-1].dropna().to_dict()


def previous_day_pivots(df: pd.DataFrame) -> pd.DataFrame:
    """Return each candle's classic pivot levels from the previous completed session."""
    columns = ["P", "R1", "R2", "R3", "S1", "S2", "S3"]
    result = pd.DataFrame(float("nan"), index=df.index, columns=columns)
    if df.empty:
        return result
    missing = {"high", "low", "close"} - set(df.columns)
    if missing:
        raise ValueError(f"Missing OHLC columns: {', '.join(sorted(missing))}")
    if not isinstance(df.index, pd.DatetimeIndex):
        raise ValueError("df must have a DatetimeIndex")

    daily = df.groupby(df.index.date).agg(
        high=("high", "max"),
        low=("low", "min"),
        close=("close", "last"),
    )
    previous = daily.shift(1)
    pivot = (previous["high"] + previous["low"] + previous["close"]) / 3
    levels = pd.DataFrame({
        "P": pivot,
        "R1": 2 * pivot - previous["low"],
        "R2": pivot + previous["high"] - previous["low"],
        "R3": previous["high"] + 2 * (pivot - previous["low"]),
        "S1": 2 * pivot - previous["high"],
        "S2": pivot - previous["high"] + previous["low"],
        "S3": previous["low"] - 2 * (previous["high"] - pivot),
    }, index=daily.index)
    return levels.reindex(pd.Index(df.index.date)).set_axis(df.index)


def opening_range(df: pd.DataFrame, minutes: int = 15) -> pd.DataFrame:
    """Return each session's opening-range high/low after its first `minutes`."""
    _validate_length(minutes)
    result = pd.DataFrame(float("nan"), index=df.index, columns=["high", "low"])
    if df.empty:
        return result
    for _, session in df.groupby(df.index.date):
        boundary = session.index[0] + timedelta(minutes=minutes)
        opening = session.loc[session.index < boundary]
        after_opening = session.index >= boundary
        if not opening.empty and after_opening.any():
            later_times = session.index[after_opening]
            result.loc[later_times, "high"] = opening["high"].max()
            result.loc[later_times, "low"] = opening["low"].min()
    return result


def vwap(df: pd.DataFrame) -> pd.Series:
    """Session VWAP, reset every trading day. Needs non-zero volume; otherwise NaN."""
    typical = (df["high"] + df["low"] + df["close"]) / 3
    day = df.index.date
    cum_pv = (typical * df["volume"]).groupby(day).cumsum()
    cum_v = df["volume"].groupby(day).cumsum()
    return cum_pv / cum_v.where(cum_v > 0)


def session_anchor(df: pd.DataFrame) -> pd.Series:
    """Session VWAP, or the running average typical price where there is no volume.

    Index candles (NIFTY) report zero volume, so their VWAP is always NaN. The
    fallback is a time-weighted average, not a true VWAP.
    """
    typical = (df["high"] + df["low"] + df["close"]) / 3
    average = typical.groupby(df.index.date).expanding().mean().droplevel(0)
    weighted = vwap(df)
    return weighted.where(weighted.notna(), average.reindex(df.index))


def volume_profile(
    df: pd.DataFrame, bins: int = 24, value_area_pct: float = 0.70
) -> VolumeProfile:
    """Approximate volume-at-price using each candle's typical price and total volume."""
    _validate_length(bins)
    if not 0 < value_area_pct <= 1:
        raise ValueError("value_area_pct must be greater than 0 and at most 1")
    empty = pd.DataFrame(columns=["price", "volume"], dtype="float64")
    if df.empty:
        return VolumeProfile(empty, None, None, None)

    typical = (df["high"] + df["low"] + df["close"]) / 3
    volumes = pd.to_numeric(df["volume"], errors="coerce").fillna(0).clip(lower=0)
    valid = np.isfinite(typical.to_numpy()) & np.isfinite(volumes.to_numpy())
    typical_values = typical.to_numpy()[valid]
    volume_values = volumes.to_numpy()[valid]
    if not len(typical_values) or volume_values.sum() <= 0:
        return VolumeProfile(empty, None, None, None)

    low, high = float(df["low"].min()), float(df["high"].max())
    if not np.isfinite(low) or not np.isfinite(high):
        return VolumeProfile(empty, None, None, None)
    if high <= low:
        profile = pd.DataFrame({"price": [low], "volume": [float(volume_values.sum())]})
        return VolumeProfile(profile, low, low, low)

    weights, edges = np.histogram(
        typical_values, bins=bins, range=(low, high), weights=volume_values
    )
    prices = (edges[:-1] + edges[1:]) / 2
    profile = pd.DataFrame({"price": prices, "volume": weights.astype("float64")})
    point_index = int(np.argmax(weights))
    left = right = point_index
    accumulated = float(weights[point_index])
    target = float(weights.sum()) * value_area_pct
    while accumulated < target and (left > 0 or right < len(weights) - 1):
        lower_volume = weights[left - 1] if left > 0 else -1
        upper_volume = weights[right + 1] if right < len(weights) - 1 else -1
        if lower_volume >= upper_volume:
            left -= 1
            accumulated += float(weights[left])
        else:
            right += 1
            accumulated += float(weights[right])

    return VolumeProfile(
        bins=profile,
        point_of_control=float(prices[point_index]),
        value_area_high=float(prices[right]),
        value_area_low=float(prices[left]),
    )
