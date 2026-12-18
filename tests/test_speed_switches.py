"""The .env speed switches: what each one turns off, and that the defaults still work."""
import json
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from analysis.indicators import rsi
from config import settings
from core import live_recorder as rec
from core import live_server, live_view


def _record(tmp_path, monkeypatch, minutes=40):
    monkeypatch.setattr(rec, "LIVE_DIR", tmp_path)
    rec._day_cache.clear()
    recorder = rec.CandleRecorder(
        {13: ("NIFTY", "", ""), 7: ("CE_25000", 25000, "2026-12-22"), 8: ("PE_25000", 25000, "2026-12-22")}, tmp_path)
    start = datetime(2026, 12, 14, 9, 15, tzinfo=rec.IST)
    level = dict(bid_price="99.95", ask_price="100.05", bid_quantity=75, ask_quantity=150, bid_orders=1, ask_orders=2)
    now = start
    for minute in range(minutes):
        now = start + timedelta(minutes=minute, seconds=1)
        for sid, price in ((13, 25000 + minute % 7), (7, 100 + minute % 5), (8, 90 + minute % 3)):
            data = {"security_id": sid, "LTP": str(price), "LTT": f"{now:%H:%M:%S}", "volume": 100 * minute}
            if sid != 13:
                data["depth"] = [level] * 5
            recorder.on_tick(data, now)
        recorder.snapshot()
    recorder.snapshot_depth()
    return now


def _payload(now, **kw):
    return live_view.payload("CE", 25000, "2026-12-22", 1, "", now=now, **kw)


def test_defaults():
    # these are the shipped defaults; .env.example repeats them
    assert settings.LIVECHART_RSI and settings.LIVECHART_SPOT_PANE and settings.LIVECHART_SL_GUIDE
    assert not settings.LIVECHART_SPOT_INDICATORS and not settings.LIVECHART_LLM_PROMPT
    assert settings.LIVECHART_REAL_POLL_SECONDS == 10 and settings.LIVECHART_POLL_SECONDS == 1
    assert settings.RECORDER_DEPTH_LOG and settings.RECORDER_STRIKES_EACH_SIDE == 10 and settings.RECORDER_DEPTH_STRIKES == 10


@pytest.mark.parametrize("raw,default,expected", [
    ("1", False, True), ("true", False, True), (" ON ", False, True), ("'yes'", False, True),
    ("0", True, False), ("off", True, False), ("False", True, False),
    ("", True, True), ("", False, False), ("maybe", True, True)])
def test_env_flag(monkeypatch, raw, default, expected):
    monkeypatch.setenv("X_FLAG", raw)
    assert settings.env_flag("X_FLAG", default) is expected


def test_env_number_is_clamped(monkeypatch):
    monkeypatch.setenv("X_NUM", "0.01")
    assert settings.env_number("X_NUM", 5, 1, 10) == 1
    monkeypatch.setenv("X_NUM", "99")
    assert settings.env_number("X_NUM", 5, 1, 10) == 10
    monkeypatch.setenv("X_NUM", "abc")
    assert settings.env_number("X_NUM", 5, 1, 10) == 5


def test_rsi_off_and_spot_indicators_off(tmp_path, monkeypatch):
    now = _record(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "LIVECHART_RSI", True)
    monkeypatch.setattr(settings, "LIVECHART_SPOT_INDICATORS", True)
    full = _payload(now)
    assert full["option"]["rsi"] and full["nifty"]["ema9"] and full["nifty"]["st"]
    monkeypatch.setattr(settings, "LIVECHART_RSI", False)
    monkeypatch.setattr(settings, "LIVECHART_SPOT_INDICATORS", False)
    lean = _payload(now)
    assert lean["option"]["rsi"] == [] and lean["option"]["ema9"]          # option lines stay
    assert lean["nifty"]["candles"] and lean["nifty"]["ema9"] == [] and lean["nifty"]["st"] == []
    assert lean["option"]["candles"] == full["option"]["candles"]           # candles are untouched
    assert lean["option"]["ema9"] == full["option"]["ema9"]
    assert lean["quote"] == full["quote"] and lean["chain"] == full["chain"]


def test_spot_pane_off_keeps_spot_price(tmp_path, monkeypatch):
    now = _record(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "LIVECHART_SPOT_PANE", False)
    out = _payload(now)
    assert out["nifty"]["candles"] == [] and out["spot"] is not None and out["option"]["candles"]


def test_llm_table_only_when_asked_and_enabled(tmp_path, monkeypatch):
    now = _record(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "LIVECHART_LLM_PROMPT", True)
    assert _payload(now)["recent"] == ""                    # box closed: nothing built
    assert "ema9" in _payload(now, prompt=True)["recent"]   # box open
    monkeypatch.setattr(settings, "LIVECHART_LLM_PROMPT", False)
    assert _payload(now, prompt=True)["recent"] == ""       # feature off wins


def test_signals_off_hides_strategies(monkeypatch):
    monkeypatch.setattr(settings, "LIVECHART_SIGNALS", True)
    assert live_view._strategies()
    monkeypatch.setattr(settings, "LIVECHART_SIGNALS", False)
    assert live_view._strategies() == []


def test_history_days_limits_folders(tmp_path, monkeypatch):
    monkeypatch.setattr(rec, "LIVE_DIR", tmp_path)
    for day in range(1, 8):
        (tmp_path / f"2026-12-{day:02d}").mkdir()
    monkeypatch.setattr(settings, "LIVECHART_HISTORY_DAYS", 3)
    assert [p.name for p in live_view.day_folders()] == ["2026-12-05", "2026-12-06", "2026-12-07"]


def test_cached_read_matches_uncached_and_notices_changes(tmp_path, monkeypatch):
    now = _record(tmp_path, monkeypatch)
    folder = sorted(tmp_path.glob("????-??-??"))[-1]
    monkeypatch.setattr(settings, "LIVECHART_FILE_CACHE", False)
    plain = rec.load_day(folder, "CE_25000", forming=True)
    monkeypatch.setattr(settings, "LIVECHART_FILE_CACHE", True)
    rec._day_cache.clear()
    first, second = rec.load_day(folder, "CE_25000", forming=True), rec.load_day(folder, "CE_25000", forming=True)
    pd.testing.assert_frame_equal(plain, first)
    pd.testing.assert_frame_equal(plain, second)
    second.loc[second.index[0], "close"] = -1          # changing a returned frame must not poison the cache
    assert rec.load_day(folder, "CE_25000").close.iloc[0] != -1
    with (folder / "CE_25000.csv").open("a") as handle:  # file grows: the cache must notice
        handle.write("2026-12-14T23:00:00+05:30,1,2,0.5,1.5,10,25000,2026-12-22,0\n")
    grown = rec.load_day(folder, "CE_25000")
    assert grown.index[-1].hour == 23 and len(grown) == len(rec.load_day(folder, "CE_25000", forming=False))
    assert len(grown) > len(rec.load_day(folder, "NIFTY")) - 100   # sanity: it really read the new row


def _slow_rsi(series, length=14):                       # the original element-by-element version
    result = pd.Series(float("nan"), index=series.index, dtype="float64")
    if len(series) <= length:
        return result
    changes = series.diff()
    gains, losses = changes.clip(lower=0), -changes.clip(upper=0)
    ag, al = gains.iloc[1:length + 1].mean(), losses.iloc[1:length + 1].mean()
    value = lambda g, l: (50.0 if g == 0 else 100.0) if l == 0 else 100 - 100 / (1 + g / l)
    result.iloc[length] = value(ag, al)
    for i in range(length + 1, len(series)):
        ag = ((length - 1) * ag + gains.iloc[i]) / length
        al = ((length - 1) * al + losses.iloc[i]) / length
        result.iloc[i] = value(ag, al)
    return result


@pytest.mark.parametrize("n,length", [(3, 14), (15, 14), (16, 14), (400, 14), (60, 3)])
def test_fast_rsi_equals_original(n, length):
    rng = np.random.default_rng(n)
    prices = pd.Series(100 + np.cumsum(rng.normal(0, 1, n)))
    if n > 40:
        prices.iloc[10:25] = 100.0                      # flat stretch: zero-loss branch
    pd.testing.assert_series_equal(rsi(prices, length), _slow_rsi(prices, length), check_exact=True)


def test_page_receives_flags(monkeypatch):
    monkeypatch.setattr(settings, "LIVECHART_RSI", False)
    monkeypatch.setattr(settings, "LIVECHART_REAL_POLL_SECONDS", 20)
    html = live_server.page_bytes().decode()
    assert "__FLAGS__" not in html and "__TOKEN__" not in html
    flags = json.loads(html.split("JSON.parse('")[1].split("')")[0])
    assert flags["rsi"] is False and flags["realPollMs"] == 20000 and flags["pollMs"] == 1000
