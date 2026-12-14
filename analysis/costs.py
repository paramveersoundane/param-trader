"""Charges for one bought-then-sold NSE index option on Dhan, in rupees.

Rates checked December 2026. Brokers, the exchange and the Budget change them, so
compare with a real contract note before relying on the numbers.
Slippage is not included here: the backtests already apply it to prices.
"""
from __future__ import annotations

import pandas as pd

LOT_SIZE = 65             # NIFTY from January 2026; confirm in the instrument master
BROKERAGE_PER_ORDER = 20.0
STT_SELL = 0.0015         # from 1 April 2026
EXCHANGE = 0.0003553      # NSE options premium, each side, from 1 March 2026
SEBI = 0.000001           # Rs 10 per crore
STAMP_BUY = 0.00003
GST = 0.18


def round_trip_charges(entry_price: float, exit_price: float, quantity: int) -> float:
    buy, sell = entry_price * quantity, exit_price * quantity
    brokerage = 2 * BROKERAGE_PER_ORDER
    exchange = (buy + sell) * EXCHANGE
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
