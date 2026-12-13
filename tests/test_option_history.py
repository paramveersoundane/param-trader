import json
import logging
from datetime import date
from types import SimpleNamespace

import pandas as pd
import pytest

from config import settings
from core import market_data, option_history
from core.market_data import DataFetchError, load_cached


def _payload(timestamp):
    return {
        "timestamp": [timestamp],
        "open": [100.0],
        "high": [102.0],
        "low": [99.0],
        "close": [101.0],
        "volume": [20.0],
        "spot": [25000.0],
        "strike": [25000.0],
    }


def test_rolling_option_history_uses_sdk_contract_and_persists_cache(
    tmp_path, monkeypatch, caplog
):
    caplog.set_level(logging.INFO, logger="core.option_history")
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    timestamp = int(pd.Timestamp("2026-12-10 03:45:00Z").timestamp())
    calls = []

    def post(endpoint, payload):
        calls.append((endpoint, payload.copy()))
        return {
            "status": "success",
            "data": {"data": {"ce": _payload(timestamp)}},
        }

    monkeypatch.setattr(
        option_history,
        "get_client",
        lambda: SimpleNamespace(dhan_http=SimpleNamespace(post=post)),
    )

    result = option_history.fetch_rolling_option_history(
        "CE",
        date(2026, 12, 10),
        date(2026, 12, 10),
        pause=0,
        trading_days=[date(2026, 12, 10)],
    )

    assert len(calls) == 1
    assert calls[0][0] == "/charts/rollingoption"
    request = calls[0][1]
    assert request == {
        "securityId": "13",
        "exchangeSegment": "NSE_FNO",
        "instrument": "OPTIDX",
        "expiryFlag": "WEEK",
        "expiryCode": "1",
        "strike": "ATM",
        "drvOptionType": "CALL",
        "requiredData": [
            "open", "high", "low", "close", "volume", "oi", "spot", "strike"
        ],
        "fromDate": "2026-12-10",
        "toDate": "2026-12-10",
        "interval": "1",
    }
    assert result.iloc[0]["close"] == 101.0
    assert result.iloc[0]["spot"] == 25000.0
    assert result.iloc[0]["strike"] == 25000.0
    assert "Dhan rolling-option request" in caplog.text
    assert "security_id=13 (str)" in caplog.text
    assert "instrument=OPTIDX" in caplog.text
    assert "expiry_code=1" in caplog.text
    cached = option_history.load_rolling_option_history("CE", 1)
    assert cached is not None
    pd.testing.assert_frame_equal(cached, result)


def test_rolling_option_history_requests_one_day_per_nifty_trading_session(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    calls = []

    def post(endpoint, payload):
        calls.append(payload.copy())
        return {
            "status": "success",
            "data": {"data": {"ce": {"timestamp": []}}},
        }

    monkeypatch.setattr(
        option_history,
        "get_client",
        lambda: SimpleNamespace(dhan_http=SimpleNamespace(post=post)),
    )

    result = option_history.fetch_rolling_option_history(
        "CE",
        date(2026, 12, 1),
        date(2026, 12, 12),
        pause=0,
        trading_days=[
            date(2026, 12, 1),
            date(2026, 12, 2),
            date(2026, 12, 5),
            date(2026, 12, 7),
            date(2026, 12, 12),
        ],
    )

    assert result.empty
    assert [(call["fromDate"], call["toDate"]) for call in calls] == [
        ("2026-12-01", "2026-12-01"),
        ("2026-12-02", "2026-12-02"),
        ("2026-12-07", "2026-12-07"),
    ]


def test_rolling_option_history_skips_cached_dates_and_persists_each_day(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    instrument = option_history.rolling_option_instrument("CE")
    cached_timestamp = pd.Timestamp("2026-12-09 15:29:00", tz=option_history.IST)
    pd.DataFrame(
        {
            "open": [100.0],
            "high": [102.0],
            "low": [99.0],
            "close": [101.0],
            "volume": [20.0],
            "spot": [25000.0],
            "strike": [25000.0],
        },
        index=pd.DatetimeIndex([cached_timestamp], name="time"),
    ).to_csv(market_data.cache_path(instrument, 1))

    calls = []
    timestamp = int(pd.Timestamp("2026-12-10 03:45:00Z").timestamp())

    def post(endpoint, payload):
        calls.append(payload.copy())
        return {
            "status": "success",
            "data": {"data": {"ce": _payload(timestamp)}},
        }

    monkeypatch.setattr(
        option_history,
        "get_client",
        lambda: SimpleNamespace(dhan_http=SimpleNamespace(post=post)),
    )

    result = option_history.fetch_rolling_option_history(
        "CE",
        date(2026, 12, 9),
        date(2026, 12, 10),
        pause=0,
        trading_days=[date(2026, 12, 9), date(2026, 12, 10)],
    )

    assert [call["fromDate"] for call in calls] == ["2026-12-10"]
    assert len(result) == 2
    cached = load_cached(instrument, 1)
    assert cached is not None
    assert len(cached) == 2


def test_rolling_option_history_refetches_partial_day(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    instrument = option_history.rolling_option_instrument("CE")
    cached_timestamp = pd.Timestamp("2026-12-09 09:15:00", tz=option_history.IST)
    pd.DataFrame(
        {
            "open": [100.0],
            "high": [102.0],
            "low": [99.0],
            "close": [101.0],
            "volume": [20.0],
            "spot": [25000.0],
            "strike": [25000.0],
        },
        index=pd.DatetimeIndex([cached_timestamp], name="time"),
    ).to_csv(market_data.cache_path(instrument, 1))

    calls = []
    timestamp = int(pd.Timestamp("2026-12-10 03:45:00Z").timestamp())

    def post(endpoint, payload):
        calls.append(payload.copy())
        return {
            "status": "success",
            "data": {"data": {"ce": _payload(int(pd.Timestamp(payload["fromDate"] + " 09:59Z").timestamp()))}},
        }

    monkeypatch.setattr(
        option_history,
        "get_client",
        lambda: SimpleNamespace(dhan_http=SimpleNamespace(post=post)),
    )

    result = option_history.fetch_rolling_option_history(
        "CE",
        date(2026, 12, 9),
        date(2026, 12, 10),
        pause=0,
        trading_days=[date(2026, 12, 9), date(2026, 12, 10)],
    )

    assert [call["fromDate"] for call in calls] == ["2026-12-09", "2026-12-10"]
    assert len(result) == 3
    cached = load_cached(instrument, 1)
    assert cached is not None
    assert len(cached) == 3


def test_legacy_ohlcv_cache_is_refetched_to_add_strike_metadata(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    instrument = option_history.rolling_option_instrument("CE")
    cached_timestamp = pd.Timestamp("2026-12-09 09:15:00", tz=option_history.IST)
    pd.DataFrame(
        {
            "open": [100.0],
            "high": [102.0],
            "low": [99.0],
            "close": [101.0],
            "volume": [20.0],
        },
        index=pd.DatetimeIndex([cached_timestamp], name="time"),
    ).to_csv(market_data.cache_path(instrument, 1))

    calls = []
    timestamp = int(pd.Timestamp("2026-12-09 03:45:00Z").timestamp())

    def post(endpoint, payload):
        calls.append(payload.copy())
        return {
            "status": "success",
            "data": {"data": {"ce": _payload(timestamp)}},
        }

    monkeypatch.setattr(
        option_history,
        "get_client",
        lambda: SimpleNamespace(dhan_http=SimpleNamespace(post=post)),
    )

    result = option_history.fetch_rolling_option_history(
        "CE",
        date(2026, 12, 9),
        date(2026, 12, 9),
        pause=0,
        trading_days=[date(2026, 12, 9)],
    )

    assert len(calls) == 1
    assert result["strike"].notna().all()
    assert result.iloc[0]["strike"] == 25000.0


def test_rolling_option_history_keeps_successful_days_when_later_day_fails(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    calls = []

    def post(endpoint, payload):
        session = payload["fromDate"]
        calls.append(session)
        if session == "2026-12-10":
            return {
                "status": "failure",
                "remarks": {"error_code": "DH-905", "error_message": "bad request"},
            }
        timestamp = int(pd.Timestamp("2026-12-09 09:59:00Z").timestamp())
        return {
            "status": "success",
            "data": {"data": {"ce": _payload(timestamp)}},
        }

    monkeypatch.setattr(
        option_history,
        "get_client",
        lambda: SimpleNamespace(dhan_http=SimpleNamespace(post=post)),
    )

    with pytest.raises(DataFetchError, match="2026-12-10"):
        option_history.fetch_rolling_option_history(
            "CE",
            date(2026, 12, 9),
            date(2026, 12, 10),
            pause=0,
            trading_days=[date(2026, 12, 9), date(2026, 12, 10)],
        )

    instrument = option_history.rolling_option_instrument("CE")
    cached = load_cached(instrument, 1)
    assert cached is not None
    assert list(cached.index.date) == [date(2026, 12, 9)]

    calls.clear()
    retry_timestamp = int(pd.Timestamp("2026-12-10 03:45:00Z").timestamp())
    original_post = post

    def succeed_on_retry(endpoint, payload):
        if payload["fromDate"] == "2026-12-10":
            calls.append(payload["fromDate"])
            return {
                "status": "success",
                "data": {"data": {"ce": _payload(retry_timestamp)}},
            }
        return original_post(endpoint, payload)

    monkeypatch.setattr(
        option_history,
        "get_client",
        lambda: SimpleNamespace(dhan_http=SimpleNamespace(post=succeed_on_retry)),
    )
    result = option_history.fetch_rolling_option_history(
        "CE",
        date(2026, 12, 9),
        date(2026, 12, 10),
        pause=0,
        trading_days=[date(2026, 12, 9), date(2026, 12, 10)],
    )

    assert calls == ["2026-12-10"]
    assert len(result) == 2


@pytest.mark.parametrize(
    ("side", "expected_close"),
    [("CE", 101.0), ("PE", 99.0)],
)
def test_rolling_option_parser_reads_sdk_side_nested_payload(side, expected_close):
    payload = _payload(int(pd.Timestamp("2026-12-10 03:45:00Z").timestamp()))
    payload["close"] = [expected_close]

    frame = option_history._frame({"data": {side.lower(): payload}}, side)

    assert frame.iloc[0]["close"] == expected_close


def test_rolling_option_parser_rejects_missing_requested_side():
    with pytest.raises(DataFetchError, match="did not include CE"):
        option_history._frame({"pe": _payload(0)}, "CE")


def test_rolling_option_parser_requires_returned_strike_metadata():
    payload = _payload(int(pd.Timestamp("2026-12-10 03:45:00Z").timestamp()))
    del payload["strike"]

    with pytest.raises(DataFetchError, match="strike"):
        option_history._frame({"ce": payload}, "CE")


def test_rolling_option_history_surfaces_dhan_failures_without_raw_payload(
    tmp_path, monkeypatch, caplog,
):
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)

    def fail_post(endpoint, payload):
        assert endpoint == "/charts/rollingoption"
        assert payload["expiryCode"] == "1"
        assert payload["interval"] == "1"
        assert payload["drvOptionType"] == "PUT"
        return {
            "status": "failure",
            "remarks": {
                "error_code": "DH-905",
                "error_type": "Input_Exception",
                "error_message": "Missing required fields",
                "secret": "must not be shown",
            },
        }

    monkeypatch.setattr(
        option_history,
        "get_client",
        lambda: SimpleNamespace(dhan_http=SimpleNamespace(post=fail_post)),
    )

    with pytest.raises(DataFetchError, match="DH-905.*Missing required fields") as error:
        option_history.fetch_rolling_option_history(
            "PE",
            date(2026, 12, 10),
            date(2026, 12, 10),
            pause=0,
            trading_days=[date(2026, 12, 10)],
        )
    assert "must not be shown" not in str(error.value)
    assert "DH-905" in caplog.text
    assert "Input_Exception" in caplog.text
    assert "must not be shown" not in caplog.text
    assert "NSE_FNO" in caplog.text


def test_installed_sdk_serializes_rolling_option_string_fields_offline(monkeypatch):
    from dhanhq import DhanContext, dhanhq

    client = dhanhq(DhanContext("test-client-id", "test-token"))
    instrument = option_history.rolling_option_instrument("CE")
    body = option_history._request_body(
        instrument,
        "CE",
        date(2026, 12, 10),
        1,
    )
    captured = {}

    class Response:
        status_code = 200
        content = b'{"ok": true}'

    def fake_post(url, data, headers, timeout):
        captured["url"] = url
        captured["body"] = json.loads(data)
        return Response()

    monkeypatch.setattr(client.dhan_http.session, "post", fake_post)
    result = client.dhan_http.post(
        option_history._ROLLING_OPTION_ENDPOINT,
        body,
    )

    assert result["status"] == "success"
    assert captured["url"].endswith("/v2/charts/rollingoption")
    assert captured["body"]["securityId"] == "13"
    assert isinstance(captured["body"]["securityId"], str)
    assert captured["body"]["expiryCode"] == "1"
    assert isinstance(captured["body"]["expiryCode"], str)
    assert captured["body"]["interval"] == "1"
    assert isinstance(captured["body"]["interval"], str)


def test_rolling_option_instrument_rejects_unknown_side():
    with pytest.raises(ValueError, match="CE or PE"):
        option_history.rolling_option_instrument("CEPE")
