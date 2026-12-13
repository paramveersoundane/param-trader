import pandas as pd
import pytest

from analysis.backtest import (
    aggregate_intraday,
    backtest_atm_weekly_options,
    backtest_ema_vwap,
    simulate_atm_options,
    simulate_long_only,
    stable_contract_bars,
)


def _bars(index):
    return pd.DataFrame({
        "open": [100.0] * len(index),
        "high": [101.0] * len(index),
        "low": [99.0] * len(index),
        "close": [100.0] * len(index),
        "volume": [10.0] * len(index),
    }, index=index)


def test_aggregate_intraday_uses_session_aligned_ohlcv_bars():
    index = pd.date_range(
        "2026-12-10 09:15", periods=5, freq="min", tz="Asia/Kolkata"
    )
    one_minute = _bars(index)
    one_minute["open"] = [10, 11, 12, 13, 14]
    one_minute["high"] = [11, 12, 13, 14, 15]
    one_minute["low"] = [9, 10, 11, 12, 13]
    one_minute["close"] = [10.5, 11.5, 12.5, 13.5, 14.5]
    result = aggregate_intraday(one_minute, 3)
    assert list(result.index.strftime("%H:%M")) == ["09:15", "09:18"]
    assert result.iloc[0].to_dict() == {
        "open": 10.0,
        "high": 13.0,
        "low": 9.0,
        "close": 12.5,
        "volume": 30.0,
    }
    assert result["volume"].tolist() == [30.0, 20.0]


def test_aggregate_intraday_marks_mixed_strike_bars_as_unusable():
    index = pd.date_range(
        "2026-12-10 09:15", periods=6, freq="min", tz="Asia/Kolkata"
    )
    candles = _bars(index)
    candles["strike"] = [25000.0, 25000.0, 25000.0, 25000.0, 25050.0, 25050.0]

    result = aggregate_intraday(candles, 3)

    assert result["strike"].iloc[0] == 25000.0
    assert pd.isna(result["strike"].iloc[1])
    assert stable_contract_bars(result).tolist() == [False, False]


def test_atm_simulator_closes_at_last_old_contract_close_on_strike_change():
    index = pd.date_range(
        "2026-12-10 09:15", periods=3, freq="3min", tz="Asia/Kolkata"
    )
    signals = pd.DataFrame(
        {
            "spot_close": [25000.0] * 3,
            "spot_atr": [10.0] * 3,
            "nearest_support": [24900.0] * 3,
            "nearest_resistance": [25100.0] * 3,
            "ce_entry_signal": [True, False, False],
            "pe_entry_signal": [False, False, False],
        },
        index=index,
    )
    calls = _bars(index)
    calls["open"] = [100.0, 100.0, 50.0]
    calls["high"] = [101.0, 104.0, 150.0]
    calls["low"] = [99.0, 99.0, 20.0]
    calls["close"] = [100.0, 103.0, 100.0]
    calls["strike"] = [25000.0, 25000.0, 25050.0]
    puts = calls.copy()
    risks = pd.Series([5.0] * 3, index=index)

    trades = simulate_atm_options(
        signals,
        calls,
        puts,
        risks,
        risks,
        reward_risk=2.0,
        slippage_bps=0.0,
        fee_bps=0.0,
    )

    assert len(trades) == 1
    assert trades.iloc[0]["exit_reason"] == "contract boundary"
    assert trades.iloc[0]["exit_time"] == index[1]
    assert trades.iloc[0]["exit_price"] == 103.0
    assert trades.iloc[0]["contract_strike"] == 25000.0


def test_atm_simulator_skips_entry_if_strike_changes_after_signal():
    index = pd.date_range(
        "2026-12-10 09:15", periods=2, freq="3min", tz="Asia/Kolkata"
    )
    signals = pd.DataFrame(
        {
            "spot_close": [25000.0] * 2,
            "spot_atr": [10.0] * 2,
            "nearest_support": [24900.0] * 2,
            "nearest_resistance": [25100.0] * 2,
            "ce_entry_signal": [True, False],
            "pe_entry_signal": [False, False],
        },
        index=index,
    )
    calls = _bars(index)
    calls["strike"] = [25000.0, 25050.0]
    puts = calls.copy()
    risks = pd.Series([5.0, 5.0], index=index)

    trades = simulate_atm_options(
        signals,
        calls,
        puts,
        risks,
        risks,
        reward_risk=2.0,
        slippage_bps=0.0,
        fee_bps=0.0,
    )

    assert trades.empty


def test_long_backtest_enters_next_bar_and_takes_two_r_target():
    index = pd.date_range(
        "2026-12-10 09:15", periods=3, freq="3min", tz="Asia/Kolkata"
    )
    bars = _bars(index)
    bars.loc[index[1], ["high", "low", "close"]] = [103.0, 99.5, 102.0]
    signals = pd.Series([True, False, False], index=index)
    risk = pd.Series([1.0, 1.0, 1.0], index=index)
    trades = simulate_long_only(bars, signals, risk)
    assert len(trades) == 1
    assert trades.iloc[0]["signal_time"] == index[0]
    assert trades.iloc[0]["entry_time"] == index[1]
    assert trades.iloc[0]["exit_reason"] == "target"
    assert trades.iloc[0]["net_points"] == pytest.approx(2.0)
    assert trades.iloc[0]["r_multiple"] == pytest.approx(2.0)


def test_long_backtest_uses_stop_first_if_both_levels_trade_in_one_bar():
    index = pd.date_range(
        "2026-12-10 09:15", periods=2, freq="3min", tz="Asia/Kolkata"
    )
    bars = _bars(index)
    bars.loc[index[1], ["high", "low"]] = [103.0, 98.0]
    signals = pd.Series([True, False], index=index)
    risk = pd.Series([1.0, 1.0], index=index)
    trades = simulate_long_only(bars, signals, risk)
    assert trades.iloc[0]["exit_reason"] == "stop"
    assert trades.iloc[0]["net_points"] == pytest.approx(-1.0)


def test_ema_vwap_backtest_refuses_to_signal_without_traded_volume():
    index = pd.date_range(
        "2026-12-10 09:15", periods=50, freq="3min", tz="Asia/Kolkata"
    )
    bars = _bars(index)
    bars["close"] = pd.Series(range(100, 150), index=index, dtype="float64")
    bars["open"] = bars["close"]
    bars["high"] = bars["close"] + 1
    bars["low"] = bars["close"] - 1
    bars["volume"] = 0
    result = backtest_ema_vwap(bars)
    assert result.bars["vwap"].isna().all()
    assert result.trades.empty
    assert result.metrics["trades"] == 0


def test_ema_vwap_signal_requires_bullish_cross_and_enters_next_bar():
    index = pd.date_range(
        "2026-12-10 09:15", periods=50, freq="3min", tz="Asia/Kolkata"
    )
    close = [110 - i * 0.5 for i in range(20)] + [100 + i * 1.5 for i in range(30)]
    candles = pd.DataFrame({
        "open": close,
        "high": [value + 0.2 for value in close],
        "low": [value - 0.2 for value in close],
        "close": close,
        "volume": [100.0] * len(close),
    }, index=index)
    result = backtest_ema_vwap(candles)
    signals = result.bars[result.bars["entry_signal"]]
    assert len(signals) == 1
    signal_time = signals.index[0]
    assert signals.iloc[0]["close"] > signals.iloc[0]["vwap"]
    assert signals.iloc[0]["ema_fast"] > signals.iloc[0]["ema_slow"]
    assert result.trades.iloc[0]["signal_time"] == signal_time
    assert result.trades.iloc[0]["entry_time"] == index[index.get_loc(signal_time) + 1]


@pytest.mark.parametrize(
    ("day_two_close", "expected_option"),
    [(95.5, "CE"), (99.5, "PE")],
)
def test_atm_weekly_backtest_buys_option_at_prior_session_level(
    day_two_close, expected_option
):
    day_one = pd.date_range(
        "2026-12-09 09:15", periods=30, freq="3min", tz="Asia/Kolkata"
    )
    day_two = pd.date_range(
        "2026-12-10 09:15", periods=50, freq="3min", tz="Asia/Kolkata"
    )
    index = day_one.append(day_two)

    underlying = _bars(index)
    underlying.loc[day_one, ["high", "low", "close"]] = [95.5, 94.5, 95.0]
    underlying.loc[day_one[0], ["high", "low"]] = [100.0, 90.0]
    underlying.loc[day_two, ["high", "low", "close"]] = [
        day_two_close + 0.5,
        day_two_close - 0.5,
        day_two_close,
    ]
    underlying["volume"] = 0.0

    premium = [100.0 - i for i in range(len(day_one))]
    premium += [71.0 + i for i in range(len(day_two))]
    calls = _bars(index)
    puts = _bars(index)
    for candles in (calls, puts):
        candles["close"] = premium
        candles["open"] = candles["close"]
        candles["high"] = candles["close"] + 1
        candles["low"] = candles["close"] - 1
        candles["volume"] = 100.0

    result = backtest_atm_weekly_options(
        underlying,
        calls,
        puts,
        near_atr=0.5,
        far_atr=2.0,
    )

    assert result.bars.loc[day_one, "ce_entry_signal"].sum() == 0
    expected_signal = "ce_entry_signal" if expected_option == "CE" else "pe_entry_signal"
    other_signal = "pe_entry_signal" if expected_option == "CE" else "ce_entry_signal"
    assert result.bars.loc[day_two, expected_signal].sum() >= 1
    assert result.bars.loc[day_two, other_signal].sum() == 0
    assert not result.trades.empty
    assert set(result.trades["option_type"]) == {expected_option}
    assert (result.trades["entry_time"].dt.date == result.trades["exit_time"].dt.date).all()
