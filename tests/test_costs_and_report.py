import pandas as pd

from analysis import session_report as report
from analysis.costs import after_charges, round_trip_charges


def candles(start: str, periods: int, price: float = 100.0, **extra) -> pd.DataFrame:
    index = pd.date_range(start, periods=periods, freq="1min", tz="Asia/Kolkata")
    data = {"open": price, "high": price + 1, "low": price - 1, "close": price, "volume": 0}
    return pd.DataFrame({**data, **extra}, index=index)


def test_one_lot_charges():
    # Buy 100, sell 110, 65 units: brokerage 40, exchange 4.85, STT 10.73,
    # stamp 0.20, SEBI 0.01, GST 8.07.
    assert round(round_trip_charges(100, 110, 65), 2) == 63.86


def test_after_charges_handles_empty_and_reduces_net():
    empty = pd.DataFrame(columns=["entry_price", "exit_price", "net_points"])
    assert after_charges(empty).empty
    one = pd.DataFrame([{"entry_price": 100.0, "exit_price": 110.0, "net_points": 10.0}])
    assert 8.9 < after_charges(one)["net_after_charges"].iloc[0] < 9.1


def test_holiday_tuesday_moves_expiry_to_monday():
    days = pd.to_datetime(["2026-03-02", "2026-03-04", "2026-03-09", "2026-03-10"]).date
    assert report.expiry_dates(days) == {days[0], days[3]}
    # The latest week ending on a Monday is not yet known to be an expiry.
    assert report.expiry_dates(pd.to_datetime(["2026-03-09"]).date) == set()


def test_vix_uses_only_closed_candles():
    previous = candles("2026-03-09 15:00", 1, price=10.0)
    today = candles("2026-03-10 09:15", 2, price=20.0)
    today.iloc[1, today.columns.get_loc("close")] = 30.0
    vix = pd.concat([previous, today])
    times = pd.DatetimeIndex(["2026-03-10 09:15:00", "2026-03-10 09:16:00"], tz="Asia/Kolkata")
    out = report.label(times, vix, 1, set())
    assert list(out["vix_level"]) == ["under 12", "20 and over"]  # 09:15 candle not closed yet
    assert list(out["vix_change"]) == ["unknown", "rising (> 2%)"]


def test_samples_summary_and_gaps():
    spot = candles("2026-03-10 09:15", 61, price=25000.0)
    side = candles("2026-03-10 09:15", 61, strike=25000.0)
    samples = report.market_samples(spot, side, side)
    assert len(samples) == 4 and (samples["straddle"] == 200).all()
    labels = report.label(samples.index, None, 0, set())
    out = report.summarise(samples["nifty_move"], labels, "time_of_day")
    assert out.loc["09:15-10:30", "evidence"] == "weak"
    assert report.data_gaps(spot)["missing_minutes"].iloc[0] == 375 - 61
