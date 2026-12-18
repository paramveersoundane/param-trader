"""Charges for one bought-then-sold index option on Dhan, in rupees (NSE, or BSE for SENSEX).

Rates checked December 2026. Brokers, the exchange and the Budget change them, so
compare with a real contract note before relying on the numbers.
Slippage is not included here: the backtests already apply it to prices.
"""
from __future__ import annotations

import pandas as pd

from config import underlying

LOT_SIZE = 65             # NIFTY from January 2026; confirm in the instrument master
BROKERAGE_PER_ORDER = 20.0
STT_SELL = 0.0015         # from 1 April 2026
EXCHANGE = 0.0003553      # NSE options premium, each side, from 1 March 2026
# SENSEX options on BSE: Rs 3,250 per crore of premium (0.0325%), see underlying.PROFILES
SEBI = 0.000001           # Rs 10 per crore
STAMP_BUY = 0.00003
GST = 0.18


def exchange_rate() -> float:
    active = underlying.ACTIVE
    return EXCHANGE if active.name == "NIFTY" else active.exchange_rate


def round_trip_charges(entry_price: float, exit_price: float, quantity: int) -> float:
    buy, sell = entry_price * quantity, exit_price * quantity
    brokerage = 2 * BROKERAGE_PER_ORDER
    exchange = (buy + sell) * exchange_rate()
    sebi = (buy + sell) * SEBI
    gst = (brokerage + exchange + sebi) * GST
    return brokerage + exchange + sebi + gst + sell * STT_SELL + buy * STAMP_BUY


def after_charges(trades: pd.DataFrame, lots: int = 1, lot_size: int = LOT_SIZE) -> pd.DataFrame:
    """Copy of trades with charges_points and net_after_charges (premium points)."""
    if lots < 1 or lot_size < 1:
        raise ValueError("lots and lot_size must be positive")
    out = trades.copy()
    quantity = lots * lot_size
    out["charges_points"] = [
        round_trip_charges(float(a), float(b), quantity) / quantity
        for a, b in zip(out["entry_price"], out["exit_price"])
    ] if len(out) else pd.Series(dtype="float64")
    out["net_after_charges"] = out["net_points"] - out["charges_points"]
    return out


def day_pnl(fills: list, names=lambda security_id: security_id) -> tuple[list, float]:
    """(closed round trips, estimated charges) from Dhan's trade book for NSE options.

    Buys and sells of a contract are paired first-in, first-out. Brokerage is charged
    once per order id, even when it filled in several parts.
    """
    billed, open_buys, closed, total = set(), {}, [], 0.0
    for f in sorted(fills, key=lambda x: str(x.get("exchangeTime") or x.get("createTime"))):
        if "FNO" not in str(f.get("exchangeSegment")):
            continue
        qty, price = int(f.get("tradedQuantity") or 0), float(f.get("tradedPrice") or 0)
        if qty <= 0:
            continue
        buy = f.get("transactionType") == "BUY"
        brokerage = 0.0 if f.get("orderId") in billed else BROKERAGE_PER_ORDER
        billed.add(f.get("orderId"))
        levy = price * qty * (exchange_rate() + SEBI)
        cost = ((brokerage + levy) * (1 + GST) + price * qty * (STAMP_BUY if buy else STT_SELL))
        total += cost
        sid = str(f.get("securityId"))
        if buy:
            open_buys.setdefault(sid, []).append([qty, price, cost / qty])
            continue
        left, queue = qty, open_buys.get(sid, [])
        while left and queue:
            lot = queue[0]
            used = min(left, lot[0])
            gross = (price - lot[1]) * used
            charges = (lot[2] + cost / qty) * used
            closed.append({"time": str(f.get("exchangeTime") or f.get("createTime")),
                           "name": names(sid), "qty": used, "buy": lot[1], "sell": price,
                           "gross": round(gross, 2), "charges": round(charges, 2),
                           "net": round(gross - charges, 2)})
            left, lot[0] = left - used, lot[0] - used
            if not lot[0]:
                queue.pop(0)
    return closed, round(total, 2)
