"""Cached, read-only Dhan history for rolling ATM weekly Nifty options."""
from __future__ import annotations

import logging
import time
from collections.abc import Iterable
from datetime import date, timedelta

import pandas as pd

from core import instruments
from core.client import get_client, is_ok
from core.instruments import Instrument
from core.market_data import (
    COLUMNS,
    DataFetchError,
    IST,
    VALID_INTERVALS,
    cache_path,
    last_candle_time,
    save_cached,
)

_OPTION_TYPES = {"CE": "CALL", "PE": "PUT"}
_OPTION_CACHE_COLUMNS = COLUMNS + ["spot", "strike"]
_REQUIRED_DATA = ["open", "high", "low", "close", "volume", "oi", "spot", "strike"]
_EXPIRY_FLAG = "WEEK"
_EXPIRY_CODE = 1
_ROLLING_OPTION_ENDPOINT = "/charts/rollingoption"
log = logging.getLogger(__name__)


def _response_shape(value: object, depth: int = 0) -> object:
    """Describe response keys and value types without logging candle values."""
    if isinstance(value, dict):
        if depth >= 3:
            return "dict"
        return {
            str(key): _response_shape(item, depth + 1)
            for key, item in list(value.items())[:20]
        }
    if isinstance(value, (list, tuple)):
        return f"{type(value).__name__}[{len(value)}]"
    return type(value).__name__


def _find_error_details(
    value: object, depth: int = 0
) -> tuple[str | None, str | None, str | None]:
    if not isinstance(value, dict) or depth > 3:
        return None, None, None
    code = value.get("error_code") or value.get("errorCode")
    error_type = value.get("error_type") or value.get("errorType")
    message = value.get("error_message") or value.get("message")
    if code or error_type or message:
        return (
            str(code) if code else None,
            str(error_type) if error_type else None,
            str(message) if message else None,
        )
    for key in ("remarks", "error", "data", "details"):
        details = value.get(key)
        if isinstance(details, dict):
            found = _find_error_details(details, depth + 1)
            if any(found):
                return found
    return None, None, None


def _error_text(response: object) -> str:
    code, error_type, message = _find_error_details(response)
    if any((code, error_type, message)):
        prefix = " ".join(value for value in (code, error_type) if value)
        if prefix and message:
            return f"{prefix}: {message}"
        return prefix or message or "request failed"
    if isinstance(response, dict):
        for key in ("remarks", "message", "error_message"):
            detail = response.get(key)
            if isinstance(detail, str) and detail:
                return detail
    return "request failed"


def _request_body(
    instrument: Instrument,
    option_type: str,
    session_date: date,
    interval: int,
) -> dict[str, object]:
    return {
        "securityId": str(instrument.security_id),
        "exchangeSegment": instrument.exchange_segment,
        "instrument": instrument.instrument_type,
        "expiryFlag": _EXPIRY_FLAG,
        "expiryCode": str(_EXPIRY_CODE),
        "strike": "ATM",
        "drvOptionType": _OPTION_TYPES[option_type],
        "requiredData": list(_REQUIRED_DATA),
        "fromDate": session_date.isoformat(),
        "toDate": session_date.isoformat(),
        "interval": str(interval),
    }


def rolling_option_instrument(option_type: str) -> Instrument:
    """Return the cache identity for one side of Dhan's rolling ATM weekly series."""
    try:
        _OPTION_TYPES[option_type]
    except KeyError:
        raise ValueError("option_type must be CE or PE") from None
    return Instrument(
        f"NIFTY_ATM_WEEKLY_{option_type}",
        instruments.NIFTY.security_id,
        "NSE_FNO",
        "OPTIDX",
    )


def _empty() -> pd.DataFrame:
    index = pd.DatetimeIndex([], tz=IST, name="time")
    return pd.DataFrame(columns=_OPTION_CACHE_COLUMNS, index=index, dtype="float64")


def _load_cache(option_type: str, interval: int) -> pd.DataFrame | None:
    path = cache_path(rolling_option_instrument(option_type), interval)
    if not path.exists():
        return None
    frame = pd.read_csv(path, index_col=0)
    frame.index = pd.to_datetime(frame.index, utc=True).tz_convert(IST)
    frame.index.name = "time"
    missing = set(COLUMNS) - set(frame.columns)
    if missing:
        raise DataFetchError(
            "The cached rolling-option file is missing: " + ", ".join(sorted(missing))
        )
    for column in ("spot", "strike"):
        if column not in frame:
            frame[column] = float("nan")
    return frame[_OPTION_CACHE_COLUMNS].astype("float64")


def _frame(payload: object, option_type: str) -> pd.DataFrame:
    side = option_type.lower()
    for _ in range(4):
        if not isinstance(payload, dict):
            raise DataFetchError("Dhan returned an invalid rolling-option data payload.")
        if "ce" in payload or "pe" in payload:
            if side not in payload:
                raise DataFetchError(
                    f"Dhan's rolling-option response did not include {option_type} candles."
                )
            payload = payload[side]
            continue
        if "timestamp" in payload:
            break
        nested = payload.get("data")
        if not isinstance(nested, dict):
            break
        payload = nested
    if not isinstance(payload, dict):
        raise DataFetchError("Dhan returned an invalid rolling-option data payload.")
    timestamps = payload.get("timestamp")
    if timestamps is None:
        return _empty()
    try:
        if len(timestamps) == 0:
            return _empty()
    except TypeError as exc:
        raise DataFetchError("Dhan returned invalid rolling-option timestamps.") from exc

    missing = set(_OPTION_CACHE_COLUMNS) - set(payload)
    if missing:
        raise DataFetchError(
            "Dhan's rolling-option response is missing: " + ", ".join(sorted(missing))
        )
    try:
        # Same unit as a CSV reload, so cached and fresh frames compare equal.
        index = pd.to_datetime(timestamps, unit="s", utc=True).tz_convert(IST).as_unit("us")
        frame = pd.DataFrame(
            {column: payload[column] for column in _OPTION_CACHE_COLUMNS},
            index=index,
        )
        frame.index.name = "time"
        return frame.astype("float64")
    except (TypeError, ValueError, OverflowError) as exc:
        raise DataFetchError("Could not parse Dhan's rolling-option candles.") from exc


def fetch_rolling_option_history(
    option_type: str,
    start: date,
    end: date,
    interval: int = 1,
    pause: float = 0.6,
    trading_days: Iterable[date] | None = None,
) -> pd.DataFrame:
    """Fetch/cache rolling ATM weekly options one trading day at a time."""
    if option_type not in _OPTION_TYPES:
        raise ValueError("option_type must be CE or PE")
    if interval not in VALID_INTERVALS:
        raise ValueError(f"interval must be one of {VALID_INTERVALS}")
    if start > end:
        raise ValueError("start must be on or before end")
    if pause < 0:
        raise ValueError("pause cannot be negative")
    instrument = rolling_option_instrument(option_type)
    cached = _load_cache(option_type, interval)
    if cached is None:
        cached = _empty()
    cached_days = {
        session_date
        for session_date, session in cached.groupby(cached.index.date)
        if session["strike"].notna().all()
        # A session fetched during market hours ends early, so fetch it again.
        and session.index[-1].time() >= last_candle_time(interval)
    }

    if trading_days is None:
        requested_days = []
        cursor = start
        while cursor <= end:
            if cursor.weekday() < 5:
                requested_days.append(cursor)
            cursor += timedelta(days=1)
    else:
        requested_days = sorted({
            session
            for session in trading_days
            if start <= session <= end and session.weekday() < 5
        })

    client = get_client()
    request_count = 0
    for session_date in requested_days:
        if session_date in cached_days:
            log.info(
                "Dhan rolling-option cache hit: side=%s date=%s; skipping request",
                option_type,
                session_date,
            )
            continue
        if request_count and pause:
            time.sleep(pause)

        payload = _request_body(instrument, option_type, session_date, interval)
        log.info(
            "Dhan rolling-option request: side=%s security_id=%s (%s) "
            "segment=%s instrument=%s expiry_flag=%s expiry_code=%s strike=ATM "
            "option_type=%s interval=%s date=%s required_data=%s",
            option_type,
            payload["securityId"],
            type(payload["securityId"]).__name__,
            instrument.exchange_segment,
            instrument.instrument_type,
            payload["expiryFlag"],
            payload["expiryCode"],
            payload["drvOptionType"],
            payload["interval"],
            session_date,
            payload["requiredData"],
        )
        # dhanhq 2.3.0 validates interval as int and serializes it unchanged,
        # while the rolling-options v2 schema defines these request values as strings.
        response = client.dhan_http.post(_ROLLING_OPTION_ENDPOINT, payload)
        request_count += 1
        if not is_ok(response):
            detail = _error_text(response)
            code, error_type, message = _find_error_details(response)
            log.error(
                "Dhan rolling-option request rejected: side=%s security_id=%s (%s) "
                "segment=%s instrument=%s expiry_flag=%s expiry_code=%s "
                "strike=ATM option_type=%s interval=%s date=%s "
                "required_data=%s error_code=%s error_type=%s error_message=%s "
                "response_shape=%s",
                option_type,
                payload["securityId"],
                type(payload["securityId"]).__name__,
                instrument.exchange_segment,
                instrument.instrument_type,
                payload["expiryFlag"],
                payload["expiryCode"],
                payload["drvOptionType"],
                payload["interval"],
                session_date,
                payload["requiredData"],
                code or "unavailable",
                error_type or "unavailable",
                message or detail,
                _response_shape(response),
            )
            raise DataFetchError(
                f"Dhan rolling {option_type} request for {session_date} failed "
                f"(instrument={instrument.instrument_type}, "
                f"segment={instrument.exchange_segment}, expiry_flag={_EXPIRY_FLAG}, "
                f"expiry_code={payload['expiryCode']}, strike=ATM, "
                f"option_type={payload['drvOptionType']}, "
                f"interval={payload['interval']}): {detail}"
            )
        log.info(
            "Dhan rolling-option response accepted: side=%s date=%s "
            "status=%s response_shape=%s",
            option_type,
            session_date,
            response.get("status") if isinstance(response, dict) else "unavailable",
            _response_shape(response),
        )
        frame = _frame(response.get("data"), option_type)
        log.info(
            "Dhan rolling-option candles parsed: side=%s date=%s rows=%d",
            option_type,
            session_date,
            len(frame),
        )
        if frame.empty:
            continue
        unexpected_dates = set(frame.index.date) - {session_date}
        if unexpected_dates:
            raise DataFetchError(
                f"Dhan returned candles outside requested session {session_date}."
            )
        cached = pd.concat([cached, frame])
        cached = cached[~cached.index.duplicated(keep="last")].sort_index()
        save_cached(instrument, interval, cached)
        cached_days.add(session_date)

    return cached[
        (cached.index >= pd.Timestamp(start, tz=IST))
        & (cached.index < pd.Timestamp(end + timedelta(days=1), tz=IST))
    ]


def load_rolling_option_history(
    option_type: str, interval: int = 1
) -> pd.DataFrame | None:
    """Load rolling ATM options and returned per-candle contract metadata locally."""
    if option_type not in _OPTION_TYPES:
        raise ValueError("option_type must be CE or PE")
    if interval not in VALID_INTERVALS:
        raise ValueError(f"interval must be one of {VALID_INTERVALS}")
    return _load_cache(option_type, interval)
