"""Stable inputs shared by discovered strategy scripts."""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True)
class StrategyContext:
    """Cached three-minute NIFTY and ATM option bars plus backtest settings."""

    underlying: pd.DataFrame
    calls: pd.DataFrame
    puts: pd.DataFrame
    start: pd.Timestamp | None = None
    fast: int = 9
    slow: int = 20
    atr_length: int = 14
    near_atr: float = 0.5
    far_atr: float = 2.0
    reward_risk: float = 2.0
    slippage_bps: float = 0.0
    fee_bps: float = 0.0
