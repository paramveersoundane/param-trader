import numpy as np
import pandas as pd
import pytest

from analysis.indicators import (
    atr,
    bollinger_bands,
    classic_pivots,
    ema,
    macd,
    opening_range,
    previous_day_pivots,
    rsi,
    sma,
    supertrend,
    volume_profile,
)


@pytest.fixture
def candles():
    times = pd.date_range("2026-12-10 09:15", periods=8, freq="5min", tz="Asia/Kolkata")
    times = times.append(
        pd.date_range("2026-12-11 09:15", periods=8, freq="5min", tz="Asia/Kolkata")
    )
    close = pd.Series(
        [100, 102, 101, 104, 103, 105, 107, 106, 108, 107, 110, 109, 112, 111, 114, 113],
        index=times,
        dtype="float64",
    )
    return pd.DataFrame({
        "open": close - 0.5,
        "high": close + 1,
        "low": close - 1,
        "close": close,
        "volume": 100,
    })


def test_sma_and_bollinger_bands_use_full_windows():
    values = pd.Series([1.0, 2.0, 3.0, 4.0])
    middle, upper, lower = bollinger_bands(values, length=3, deviations=2)
    assert sma(values, 3).iloc[:2].isna().all()
    assert middle.iloc[2] == pytest.approx(2)
    assert upper.iloc[2] == pytest.approx(2 + np.std([1, 2, 3], ddof=0) * 2)
    assert lower.iloc[2] == pytest.approx(2 - np.std([1, 2, 3], ddof=0) * 2)


def test_supertrend_is_warmed_up_and_reports_direction(candles):
    result = supertrend(candles, length=3, multiplier=2)
    assert list(result.columns) == ["supertrend", "direction"]
    assert result.iloc[:2].isna().all().all()
    assert set(result["direction"].dropna().unique()) <= {-1.0, 1.0}


def test_rsi_handles_seed_and_flat_prices():
    rising = rsi(pd.Series([1, 2, 3, 4, 5], dtype="float64"), length=3)
    flat = rsi(pd.Series([2, 2, 2, 2, 2], dtype="float64"), length=3)
    assert rising.iloc[:3].isna().all()
    assert rising.iloc[3] == 100
    assert flat.iloc[3] == 50


def test_macd_returns_line_signal_and_histogram():
    values = pd.Series(range(1, 40), dtype="float64")
    line, signal, histogram = macd(values)
    assert line.index.equals(values.index)
    pd.testing.assert_series_equal(histogram, line - signal)
    with pytest.raises(ValueError, match="fast length"):
        macd(values, fast=26, slow=12)


def test_classic_pivots_use_previous_trading_day(candles):
    levels = classic_pivots(candles)
    previous = candles.iloc[:8]
    pivot = (previous["high"].max() + previous["low"].min() + previous["close"].iloc[-1]) / 3
    assert set(levels) == {"P", "R1", "R2", "R3", "S1", "S2", "S3"}
    assert levels["P"] == pytest.approx(pivot)
    assert levels["R1"] == pytest.approx(2 * pivot - previous["low"].min())


def test_previous_day_pivots_are_lagged_for_each_session(candles):
    levels = previous_day_pivots(candles)
    first_day = candles.index.date[0]
    second_day = candles.index.date[-1]
    first_session = levels.loc[candles.index.date == first_day]
    second_session = levels.loc[candles.index.date == second_day]
    prior = candles.loc[candles.index.date == first_day]
    expected_pivot = (
        prior["high"].max() + prior["low"].min() + prior["close"].iloc[-1]
    ) / 3

    assert first_session.isna().all().all()
    assert second_session["P"].eq(expected_pivot).all()


def test_opening_range_only_appears_after_first_15_minutes(candles):
    levels = opening_range(candles, minutes=15)
    first_day = candles.index.date[0]
    day = candles.loc[candles.index.date == first_day]
    assert levels.loc[day.index[:3]].isna().all().all()
    assert levels.loc[day.index[3], "high"] == pytest.approx(day["high"].iloc[:3].max())
    assert levels.loc[day.index[3], "low"] == pytest.approx(day["low"].iloc[:3].min())


def test_existing_ema_and_atr_remain_index_aligned(candles):
    assert ema(candles["close"], 3).index.equals(candles.index)
    assert atr(candles, 3).index.equals(candles.index)


def test_volume_profile_finds_poc_and_seventy_percent_value_area():
    index = pd.date_range("2026-12-10 09:15", periods=3, freq="5min", tz="Asia/Kolkata")
    candles = pd.DataFrame(
        {
            "high": [101, 106, 111],
            "low": [99, 104, 109],
            "close": [100, 105, 110],
            "volume": [100, 300, 100],
        },
        index=index,
    )

    profile = volume_profile(candles, bins=3)

    assert profile.point_of_control == pytest.approx(105)
    assert profile.value_area_low == pytest.approx(101)
    assert profile.value_area_high == pytest.approx(105)
    assert profile.bins["volume"].tolist() == [100, 300, 100]


def test_volume_profile_returns_unavailable_levels_without_volume(candles):
    candles = candles.copy()
    candles["volume"] = 0

    profile = volume_profile(candles)

    assert profile.bins.empty
    assert profile.point_of_control is None
    assert profile.value_area_high is None
    assert profile.value_area_low is None


@pytest.mark.parametrize("function,args", [
    (sma, (pd.Series([1.0]), 0)),
    (ema, (pd.Series([1.0]), 0)),
])
def test_moving_averages_reject_nonpositive_lengths(function, args):
    with pytest.raises(ValueError, match="length"):
        function(*args)
