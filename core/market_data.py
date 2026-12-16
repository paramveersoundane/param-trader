"""Historical candles from Dhan -> clean pandas DataFrames, with a local CSV cache.

DataFrame shape: index = candle start time (Asia/Kolkata), columns = open, high, low, close, volume.
Index instruments such as Nifty report volume as 0; that is normal.
"""
from __future__ import annotations

import logging
import time
from datetime import date, datetime, time as clock, timedelta

import pandas as pd

from config import settings
from core.client import get_client, is_ok
from core.history_catalog import register_history_cache
from core.instruments import Instrument

log = logging.getLogger(__name__)

IST = "Asia/Kolkata"
COLUMNS = ["open", "high", "low", "close", "volume"]
VALID_INTERVALS = (1, 5, 15, 25, 60)

# Dhan's date format for intraday calls has varied between docs and SDK examples,
# so the first call tries both and remembers whichever the API accepts.
_intraday_fmt: str | None = None


class DataFetchError(RuntimeError):
    """Dhan refused or failed a data request."""


def last_candle_time(interval: int) -> clock:
    """Latest start time a full session's final candle must reach."""
    return (datetime(2000, 1, 1, 15, 30) - timedelta(minutes=interval)).time()


def cache_age_note(last, interval, now=None) -> str | None:
    """Plain-words warning when the newest cached candle looks old, else None.

    The Market Portal only reads local CSV files, so it can silently show old data.
    Holidays are unknown here, hence "may be".
    """
    now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz=IST)
    last = pd.Timestamp(last)
    last = last.tz_localize(IST) if last.tzinfo is None else last.tz_convert(IST)
    expected = now.date()
    if now.weekday() >= 5 or now.time() < clock(9, 20):
        expected -= timedelta(days=1)
    while expected.weekday() >= 5:
        expected -= timedelta(days=1)
    if last.date() < expected:
        return (f"Cached data may be old: the newest candle is from {last:%a %d %b %Y}, "
                f"but {expected:%a %d %b} should be available. Click Fetch / update from Dhan.")
    if (interval != "D" and last.date() == now.date() and clock(9, 20) <= now.time() <= clock(15, 30)
            and now - last > timedelta(minutes=2 * int(interval) + 2)):
        return (f"Market is open and the newest cached candle is from {last:%H:%M}. "
                "The portal does not refresh by itself: click Fetch / update from Dhan.")
    return None


def _empty() -> pd.DataFrame:
    idx = pd.DatetimeIndex([], tz=IST, name="time")
    return pd.DataFrame(columns=COLUMNS, index=idx, dtype="float64")


def _to_frame(data) -> pd.DataFrame:
    """Turn Dhan's {open:[..], high:[..], ..., timestamp:[..]} payload into a DataFrame."""
    if not isinstance(data, dict) or not data.get("timestamp"):
        return _empty()
    index = pd.to_datetime(data["timestamp"], unit="s", utc=True).tz_convert(IST)
    frame = pd.DataFrame({c: data.get(c, 0) for c in COLUMNS}, index=index)
    frame.index.name = "time"
    return frame.astype("float64")


def _range_args(fmt: str, start: date, end: date) -> tuple[str, str]:
    if fmt == "datetime":
        return f"{start:%Y-%m-%d} 00:00:00", f"{end:%Y-%m-%d} 23:59:59"
    # Plain dates: the end date is treated as exclusive, so ask for one day more.
    return f"{start:%Y-%m-%d}", f"{end + timedelta(days=1):%Y-%m-%d}"


def _intraday_chunk(client, inst: Instrument, interval: int, start: date, end: date) -> pd.DataFrame:
    global _intraday_fmt
    formats = [_intraday_fmt] if _intraday_fmt else ["datetime", "date"]
    attempts = 3 if _intraday_fmt else 1  # be patient only once the format is known
    last = None
    for fmt in formats:
        frm, to = _range_args(fmt, start, end)
        for attempt in range(attempts):
            resp = client.intraday_minute_data(
                inst.security_id, inst.exchange_segment, inst.instrument_type, frm, to, interval
            )
            if is_ok(resp):
                _intraday_fmt = fmt
                return _to_frame(resp.get("data"))
            last = resp
            time.sleep(1.5 * (attempt + 1))
    raise DataFetchError(f"Intraday request {start}..{end} failed. Dhan said: {last}")


def fetch_intraday(
    inst: Instrument, interval: int, start: date, end: date, pause: float = 0.6,
    on_chunk=None, newest_first: bool = False,
) -> pd.DataFrame:
    """Fetch intraday candles for [start, end], split into windows to respect API range limits."""
    if interval not in VALID_INTERVALS:
        raise ValueError(f"interval must be one of {VALID_INTERVALS}")
    client = get_client()
    frames = []
    windows = []
    cursor = start
    while cursor <= end:
        chunk_end = min(cursor + timedelta(days=settings.INTRADAY_CHUNK_DAYS - 1), end)
        windows.append((cursor, chunk_end))
        cursor = chunk_end + timedelta(days=1)
    if newest_first:
        windows.reverse()
    for number, (cursor, chunk_end) in enumerate(windows):
        if number:
            time.sleep(pause)
        log.info("intraday %s %sm  %s -> %s", inst.name, interval, cursor, chunk_end)
        frames.append(_intraday_chunk(client, inst, interval, cursor, chunk_end))
        if on_chunk and not frames[-1].empty:
            on_chunk(frames[-1])
    return _tidy(frames, start, end)


def fetch_daily(inst: Instrument, start: date, end: date) -> pd.DataFrame:
    """Fetch daily candles for [start, end]."""
    client = get_client()
    resp = client.historical_daily_data(
        inst.security_id,
        inst.exchange_segment,
        inst.instrument_type,
        f"{start:%Y-%m-%d}",
        f"{end + timedelta(days=1):%Y-%m-%d}",  # end date is exclusive
    )
    if not is_ok(resp):
        raise DataFetchError(f"Daily request failed. Dhan said: {resp}")
    return _tidy([_to_frame(resp.get("data"))], start, end)


def _tidy(frames: list[pd.DataFrame], start: date, end: date) -> pd.DataFrame:
    frames = [f for f in frames if not f.empty]
    if not frames:
        return _empty()
    df = pd.concat(frames)
    df = df[~df.index.duplicated(keep="last")].sort_index()
    lo = pd.Timestamp(start, tz=IST)
    hi = pd.Timestamp(end, tz=IST) + pd.Timedelta(days=1)
    return df[(df.index >= lo) & (df.index < hi)]


# ---------------------------------------------------------------- cache

def cache_path(inst: Instrument, interval: int | str):
    tag = "D" if interval == "D" else f"{interval}m"
    return settings.DATA_DIR / f"{inst.name.lower()}_{tag}.csv"


def load_cached(inst: Instrument, interval: int | str) -> pd.DataFrame | None:
    path = cache_path(inst, interval)
    if not path.exists():
        return None
    df = pd.read_csv(path, index_col=0)
    df.index = pd.to_datetime(df.index, utc=True).tz_convert(IST)
    df.index.name = "time"
    return df[COLUMNS].astype("float64")


def save_cached(
    inst: Instrument,
    interval: int | str,
    frame: pd.DataFrame,
) -> Path:
    """Atomically save a candle cache and update its local inventory entry."""
    path = cache_path(inst, interval)
    if frame.empty:
        return path
    temporary_path = path.with_name(path.name + ".tmp")
    try:
        frame.to_csv(temporary_path)
        temporary_path.replace(path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()
    register_history_cache(path, inst.name, interval, frame)
    return path


def align_close(
    source: pd.DataFrame, target_index: pd.DatetimeIndex, *, daily: bool = False
) -> pd.Series:
    """Align another instrument's closes without filling missing intraday observations."""
    if daily:
        daily_close = source.groupby(source.index.date)["close"].last()
        values = [daily_close.get(timestamp.date(), float("nan")) for timestamp in target_index]
        return pd.Series(values, index=target_index, dtype="float64", name="close")
    return source["close"].reindex(target_index).rename("close")


def _fetch(
    inst: Instrument, interval: int | str, start: date, end: date, **options
) -> pd.DataFrame:
    if interval == "D":
        return fetch_daily(inst, start, end)
    return fetch_intraday(inst, int(interval), start, end, **options)


def get_history(inst: Instrument, interval: int | str, start: date, end: date) -> pd.DataFrame:
    """Return candles for [start, end], fetching only what the local cache is missing."""
    cached = load_cached(inst, interval)
    parts = [cached] if cached is not None and not cached.empty else []

    saved = cached

    def keep(chunk: pd.DataFrame) -> None:
        """Save each downloaded window so a later failure does not lose it."""
        nonlocal saved
        saved = chunk if saved is None else pd.concat([saved, chunk])
        saved = saved[~saved.index.duplicated(keep="last")].sort_index()
        save_cached(inst, interval, saved)

    if not parts:
        parts.append(_fetch(inst, interval, start, end, on_chunk=keep))
    else:
        first, last = cached.index[0].date(), cached.index[-1].date()
        # Disjoint ranges are stretched to the cache, so no hidden gap is left.
        if end < first:
            parts.append(_fetch(inst, interval, start, first - timedelta(days=1),
                                on_chunk=keep, newest_first=True))
        elif start > last:
            parts.append(_fetch(inst, interval, last + timedelta(days=1), end, on_chunk=keep))
        else:
            if start < first:
                parts.append(_fetch(inst, interval, start, first - timedelta(days=1),
                                    on_chunk=keep, newest_first=True))
            partial = interval != "D" and cached.index[-1].time() < last_candle_time(int(interval))
            if end > last:
                resume = last if partial else last + timedelta(days=1)
                parts.append(_fetch(inst, interval, resume, end, on_chunk=keep))
            elif end == last and end == date.today() and interval != "D":
                parts.append(_fetch(inst, interval, last, end))

    df = pd.concat([p for p in parts if not p.empty]) if any(not p.empty for p in parts) else _empty()
    df = df[~df.index.duplicated(keep="last")].sort_index()
    if not df.empty:
        save_cached(inst, interval, df)
    return _tidy([df], start, end)
