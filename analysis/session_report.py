"""Describe results by India VIX level, VIX change, time of day and expiry day.

Pure functions on DataFrames; no network and no orders. VIX values are only those
already known at the time being described (closed candles).
"""
from __future__ import annotations

from datetime import time

import pandas as pd

WEAK_SAMPLES = 30
WEAK_DAYS = 10
EXPECTED_MINUTES = 375  # NIFTY index, 09:15-15:29
GROUPS = ("vix_level", "vix_change", "time_of_day", "expiry_day")


def data_gaps(spot: pd.DataFrame) -> pd.DataFrame:
    """Sessions with fewer than the expected 1-minute index candles."""
    regular = spot[(spot.index.time >= time(9, 15)) & (spot.index.time < time(15, 30))]
    count = regular.groupby(regular.index.date).size()
    short = count[count < EXPECTED_MINUTES]
    return pd.DataFrame({"date": short.index, "missing_minutes": EXPECTED_MINUTES - short.values})


def expiry_dates(session_dates) -> set:
    """Weekly NIFTY expiry: Tuesday, or the last session before it on a holiday.

    Inferred from the sessions present, so a gap in the data can mislabel a day.
    """
    days = sorted(set(session_dates))
    found = set()
    weeks = {d.isocalendar()[:2] for d in days}
    last = days[-1] if days else None
    for week in weeks:
        in_week = [d for d in days if d.isocalendar()[:2] == week]
        early = [d for d in in_week if d.weekday() <= 1]
        if not early:
            continue
        # A Monday counts only when later sessions show Tuesday was really skipped.
        if early[-1].weekday() == 1 or early[-1] < last:
            found.add(early[-1])
    return found


def _vix_known(vix: pd.DataFrame | None, times: pd.DatetimeIndex, minutes: int) -> pd.DataFrame:
    """For each time: last closed VIX value and its % change from the prior session."""
    empty = pd.DataFrame({"vix": float("nan"), "vix_change_pct": float("nan")}, index=times)
    if vix is None or vix.empty or not len(times):
        return empty
    vix = vix.sort_index()
    daily_close = vix.groupby(vix.index.date)["close"].last()
    days = list(daily_close.index)
    values, changes = [], []
    closed_at = vix.index + pd.Timedelta(minutes=minutes) if minutes else None
    for t in times:
        before = [d for d in days if d < t.date()]
        previous = float(daily_close[before[-1]]) if before else float("nan")
        value = float("nan")
        if closed_at is not None:
            i = closed_at.searchsorted(t, side="right") - 1
            if i >= 0 and vix.index[i].date() == t.date():
                value = float(vix["close"].iloc[i])
        if pd.isna(value):
            # No intraday value yet: only the previous close is known.
            values.append(previous)
            changes.append(float("nan"))
        else:
            values.append(value)
            changes.append((value / previous - 1) * 100 if previous > 0 else float("nan"))
    return pd.DataFrame({"vix": values, "vix_change_pct": changes}, index=times)


def label(times: pd.DatetimeIndex, vix: pd.DataFrame | None, vix_minutes: int,
          expiries: set) -> pd.DataFrame:
    """Bucket labels for each time. vix_minutes=0 means daily VIX candles."""
    known = _vix_known(vix, times, vix_minutes)
    level = pd.cut(known["vix"], [0, 12, 15, 20, float("inf")], right=False,
                   labels=["under 12", "12-15", "15-20", "20 and over"])
    change = pd.cut(known["vix_change_pct"], [-float("inf"), -2, 2, float("inf")],
                    labels=["falling (< -2%)", "flat", "rising (> 2%)"])
    clock = pd.Series(times.time, index=times)
    part = pd.Series("09:15-10:30", index=times)
    part[clock >= time(10, 30)] = "10:30-13:00"
    part[clock >= time(13, 0)] = "13:00-15:40"
    return pd.DataFrame({
        "vix_level": level.astype(object).fillna("unknown"),
        "vix_change": change.astype(object).fillna("unknown"),
        "time_of_day": part,
        "expiry_day": ["expiry" if t.date() in expiries else "other" for t in times],
    }, index=times)


def market_samples(spot: pd.DataFrame, calls: pd.DataFrame, puts: pd.DataFrame,
                   horizon: int = 15) -> pd.DataFrame:
    """Every `horizon` minutes: size of the next NIFTY move against the ATM straddle price.

    Only NIFTY is measured forward. Rolling ATM option prices change contract when
    the market moves, so their forward change would be biased.
    """
    rows = []
    step = pd.Timedelta(minutes=horizon)
    for t in spot.index:
        if (t.hour * 60 + t.minute - 9 * 60 - 15) % horizon:
            continue
        # The candle at t closes at t+1; measure from that close.
        end = t + step
        if end not in spot.index or t not in calls.index or t not in puts.index:
            continue
        if "strike" in calls and calls.at[t, "strike"] != puts.at[t, "strike"]:
            continue
        straddle = float(calls.at[t, "close"]) + float(puts.at[t, "close"])
        if straddle <= 0:
            continue
        move = abs(float(spot.at[end, "close"]) - float(spot.at[t, "close"]))
        rows.append((t + pd.Timedelta(minutes=1), move, straddle, move / straddle * 100))
    frame = pd.DataFrame(rows, columns=["time", "nifty_move", "straddle", "move_pct_of_straddle"])
    return frame.set_index("time")


def summarise(values: pd.Series, labels: pd.DataFrame, group: str) -> pd.DataFrame:
    """Count, distinct days, mean and share above zero per bucket, with a weak flag."""
    frame = pd.DataFrame({"value": values.to_numpy(), "bucket": labels[group].to_numpy(),
                          "day": labels.index.date})
    out = frame.groupby("bucket").agg(
        samples=("value", "size"), days=("day", "nunique"), mean=("value", "mean"),
        positive_pct=("value", lambda v: (v > 0).mean() * 100))
    weak = (out["samples"] < WEAK_SAMPLES) | (out["days"] < WEAK_DAYS)
    out["evidence"] = weak.map({True: "weak", False: "ok"})
    return out.round(2)
