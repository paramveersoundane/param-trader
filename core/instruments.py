"""Instruments we work with. Add more here (IDs come from Dhan's instrument list)."""
from dataclasses import dataclass
import re

import pandas as pd


@dataclass(frozen=True)
class Instrument:
    name: str
    security_id: str
    exchange_segment: str
    instrument_type: str


# Nifty 50 index: security id 13 on the index segment (as in Dhan's own examples).
NIFTY = Instrument("NIFTY", "13", "IDX_I", "INDEX")

# BSE SENSEX index: security id 51 on the index segment (Dhan documentation).
SENSEX = Instrument("SENSEX", "51", "IDX_I", "INDEX")

INSTRUMENTS = {"nifty": NIFTY, "sensex": SENSEX}

# India VIX is resolved from Dhan's fetched instrument master; its security ID is never guessed.
VIX: Instrument | None = None


def exchange_segment_from_master(exchange_id: object, segment: object) -> str:
    exchange = str(exchange_id).strip().upper()
    segment_code = str(segment).strip().upper()
    return {
        ("NSE", "I"): "IDX_I",
        ("NSE", "E"): "NSE_EQ",
        ("NSE", "D"): "NSE_FNO",
        ("NSE", "C"): "NSE_CURRENCY",
        ("BSE", "E"): "BSE_EQ",
        ("BSE", "D"): "BSE_FNO",
        ("BSE", "C"): "BSE_CURRENCY",
        ("MCX", "M"): "MCX_COMM",
    }.get((exchange, segment_code), "")


def india_vix_from_master(master: pd.DataFrame) -> Instrument:
    """Resolve India VIX using the symbol, security ID and API fields in Dhan's master."""
    if master.empty:
        raise ValueError("Dhan's instrument master is empty.")

    column_names = {str(column).strip().lower(): column for column in master.columns}
    symbol_columns = [
        column_names[name]
        for name in (
            "sem_trading_symbol",
            "trading_symbol",
            "symbol",
            "sem_custom_symbol",
            "custom_symbol",
            "symbol_name",
            "display_name",
            "underlying_symbol",
        )
        if name in column_names
    ]

    def normalize_symbol(value: object) -> str:
        if pd.isna(value):
            return ""
        return re.sub(r"[^A-Z0-9]", "", str(value).upper())

    matches = pd.Series(False, index=master.index)
    for column in symbol_columns:
        matches |= master[column].map(normalize_symbol).isin({"INDIAVIX", "INDIAVIXINDEX"})
    if not matches.any():
        raise ValueError("India VIX was not found in Dhan's instrument master.")
    if int(matches.sum()) != 1:
        raise ValueError("Dhan's instrument master contains multiple India VIX rows.")
    row = master.loc[matches].iloc[0]

    def field(*names: str) -> str:
        for name in names:
            column = column_names.get(name.lower())
            if column is not None and pd.notna(row[column]):
                value = str(row[column]).strip()
                if value:
                    return value
        return ""

    security_id = field("SEM_SMST_SECURITY_ID", "security_id", "securityId")
    exchange_segment = field("SEM_EXM_EXCH_ID", "exchange_segment", "exchangeSegment")
    if not exchange_segment:
        exchange_id = field("EXCH_ID", "exchange_id")
        segment = field("SEGMENT", "segment")
        exchange_segment = exchange_segment_from_master(exchange_id, segment)
    instrument_type = field(
        "SEM_INSTRUMENT_NAME", "INSTRUMENT", "instrument_type",
        "SEM_INSTRUMENT_TYPE", "INSTRUMENT_TYPE", "instrument"
    )
    if not security_id or not exchange_segment or not instrument_type:
        raise ValueError(
            "The India VIX row is missing a Dhan security ID, exchange segment or instrument type."
        )
    if security_id.endswith(".0") and security_id[:-2].isdigit():
        security_id = security_id[:-2]
    return Instrument("INDIA_VIX", security_id, exchange_segment, instrument_type)


def register_india_vix(instrument: Instrument) -> None:
    """Register a VIX instrument whose fields were verified from Dhan's master."""
    global VIX
    if instrument.name != "INDIA_VIX":
        raise ValueError("India VIX instrument must use the name INDIA_VIX.")
    VIX = instrument
    INSTRUMENTS["india_vix"] = instrument

def active_index() -> Instrument:
    """The index of the running copy of the app (NIFTY, or SENSEX from run_sensex.bat)."""
    from config import underlying
    return INSTRUMENTS[underlying.ACTIVE.name.lower()]


def get(name: str) -> Instrument:
    try:
        return INSTRUMENTS[name.lower()]
    except KeyError:
        known = ", ".join(sorted(INSTRUMENTS))
        raise KeyError(f"Unknown instrument '{name}'. Known: {known}") from None
