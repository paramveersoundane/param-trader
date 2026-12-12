"""Indicators on OHLCV DataFrames (index = candle time, columns open/high/low/close/volume)."""
import pandas as pd


def ema(series: pd.Series, length: int) -> pd.Series:
    """Exponential moving average."""
    return series.ewm(span=length, adjust=False).mean()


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
    tr = true_range(df)
    if len(tr) < length:
        return pd.Series(float("nan"), index=df.index)
    seeded = tr.copy()
    seeded.iloc[: length - 1] = float("nan")
    seeded.iloc[length - 1] = tr.iloc[:length].mean()
    return seeded.ewm(alpha=1 / length, adjust=False).mean()


def vwap(df: pd.DataFrame) -> pd.Series:
    """Session VWAP, reset every trading day. Needs non-zero volume; otherwise NaN."""
    typical = (df["high"] + df["low"] + df["close"]) / 3
    day = df.index.date
    cum_pv = (typical * df["volume"]).groupby(day).cumsum()
    cum_v = df["volume"].groupby(day).cumsum()
    return cum_pv / cum_v.where(cum_v > 0)
