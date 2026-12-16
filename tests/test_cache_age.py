import pandas as pd

from core.market_data import cache_age_note


def ts(text):
    return pd.Timestamp(text, tz="Asia/Kolkata")


def test_fresh_after_close_has_no_note():
    assert cache_age_note(ts("2026-12-16 15:25"), 5, now=ts("2026-12-16 18:00")) is None


def test_yesterdays_data_on_a_weekday_afternoon_is_flagged():
    note = cache_age_note(ts("2026-12-15 15:25"), 5, now=ts("2026-12-16 11:00"))
    assert "may be old" in note and "15 Dec" in note


def test_before_market_open_yesterday_is_fine():
    assert cache_age_note(ts("2026-12-15 15:25"), 5, now=ts("2026-12-16 08:00")) is None


def test_weekend_expects_friday():
    assert cache_age_note(ts("2026-12-18 15:25"), 5, now=ts("2026-12-20 12:00")) is None
    assert cache_age_note(ts("2026-12-17 15:25"), 5, now=ts("2026-12-20 12:00")) is not None


def test_lagging_during_session_is_flagged_and_naive_times_work():
    assert "Market is open" in cache_age_note(ts("2026-12-16 10:00"), 5, now=ts("2026-12-16 11:00"))
    assert cache_age_note(pd.Timestamp("2026-12-16 10:55"), 5, now=ts("2026-12-16 11:00")) is None


def test_daily_candles_use_the_same_rule():
    assert cache_age_note(ts("2026-12-11"), "D", now=ts("2026-12-16 11:00")) is not None
    assert cache_age_note(ts("2026-12-15"), "D", now=ts("2026-12-16 08:00")) is None
