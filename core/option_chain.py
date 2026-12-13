"""Live option chain from Dhan, trimmed to the strikes around the money."""
from __future__ import annotations

import time
from datetime import date
from math import isfinite

from core.client import get_client, is_ok
from core.instruments import Instrument
from core.market_data import DataFetchError


def _payload(response, what: str):
    """The SDK wraps the API body, so the useful part sits at response['data']['data']."""
    body = response.get("data") if is_ok(response) else None
    if not isinstance(body, dict) or not body.get("data"):
        raise DataFetchError(f"{what} failed. Dhan said: {response}")
    return body["data"]


def fetch_expiries(inst: Instrument) -> list[str]:
    response = get_client().expiry_list(int(inst.security_id), inst.exchange_segment)
    today = date.today().isoformat()
    return sorted(e for e in _payload(response, "Expiry list request") if e >= today)


def fetch_chain(inst: Instrument, expiry: str, retry_after: float = 3.1) -> tuple[float, dict]:
    """Return (spot, strikes). Dhan rate-limits this call, so one retry waits it out."""
    client = get_client()
    args = (int(inst.security_id), inst.exchange_segment, expiry)
    response = client.option_chain(*args)
    if not is_ok(response):
        time.sleep(retry_after)
        response = client.option_chain(*args)
    data = _payload(response, "Option chain request")
    if not data.get("oc"):
        raise DataFetchError("Dhan returned an empty option chain.")
    return float(data["last_price"]), data["oc"]


def atm_window(spot: float, oc: dict, count: int = 5) -> list[dict]:
    """``count`` consecutive strikes with the at-the-money strike in the middle."""
    strikes = sorted(oc, key=float)
    if not strikes:
        return []
    atm = min(range(len(strikes)), key=lambda i: abs(float(strikes[i]) - spot))
    start = max(0, min(atm - count // 2, len(strikes) - count))
    rows = []
    for i in range(start, min(start + count, len(strikes))):
        row = {"strike": float(strikes[i]), "atm": i == atm}
        for side in ("ce", "pe"):
            leg = oc[strikes[i]].get(side) or {}
            ltp, previous = leg.get("last_price"), leg.get("previous_close_price")
            row[f"{side}_ltp"] = ltp
            row[f"{side}_change"] = ltp - previous if ltp and previous else None
            row[f"{side}_oi"] = leg.get("oi")
        rows.append(row)
    return rows


def analyze_chain(spot: float, oc: dict, levels_count: int = 3) -> dict:
    """Calculate max pain and the strongest put/call OI levels around spot."""
    if levels_count < 1:
        raise ValueError("levels_count must be at least 1")

    strikes = []
    for raw_strike, legs in oc.items():
        try:
            strike = float(raw_strike)
        except (TypeError, ValueError):
            continue
        if not isfinite(strike) or not isinstance(legs, dict):
            continue

        def oi(side: str) -> float:
            leg = legs.get(side)
            if not isinstance(leg, dict):
                return 0.0
            value = leg.get("oi")
            try:
                parsed = float(value)
            except (TypeError, ValueError):
                return 0.0
            return parsed if isfinite(parsed) and parsed > 0 else 0.0

        ce_oi, pe_oi = oi("ce"), oi("pe")
        strikes.append({"strike": strike, "ce_oi": ce_oi, "pe_oi": pe_oi})

    active_strikes = [
        row for row in strikes if row["ce_oi"] > 0 or row["pe_oi"] > 0
    ]
    max_pain = None
    if active_strikes:
        def payout(settlement: float) -> float:
            return sum(
                row["ce_oi"] * max(settlement - row["strike"], 0)
                + row["pe_oi"] * max(row["strike"] - settlement, 0)
                for row in active_strikes
            )

        max_pain = min(
            (row["strike"] for row in active_strikes),
            key=lambda strike: (payout(strike), abs(spot - strike), strike),
        )

    def levels(*, is_support: bool) -> list[dict[str, float]]:
        oi_key = "pe_oi" if is_support else "ce_oi"
        candidates = [
            {"strike": row["strike"], "oi": row[oi_key]}
            for row in active_strikes
            if row[oi_key] > 0
            and (row["strike"] <= spot if is_support else row["strike"] >= spot)
        ]
        return sorted(
            candidates,
            key=lambda row: (-row["oi"], abs(spot - row["strike"]), row["strike"]),
        )[:levels_count]

    return {
        "max_pain": max_pain,
        "support": levels(is_support=True),
        "resistance": levels(is_support=False),
    }
