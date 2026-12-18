"""Explicitly fetched, locally cached Dhan instrument-master data."""
from __future__ import annotations

import json
from datetime import date

import pandas as pd
import requests
from dhanhq import dhanhq

from config import settings
from core import instruments
from core.instruments import Instrument

SECURITY_MASTER_PATH = settings.DATA_DIR / "dhan_security_master.csv"
VIX_METADATA_PATH = settings.DATA_DIR / "india_vix_instrument.json"


class InstrumentMasterError(RuntimeError):
    """The Dhan instrument master could not be fetched or parsed."""


def load_security_master() -> pd.DataFrame | None:
    """Read the local instrument-master cache without contacting Dhan."""
    if not SECURITY_MASTER_PATH.exists():
        return None
    try:
        master = pd.read_csv(SECURITY_MASTER_PATH, low_memory=False)
    except (OSError, UnicodeDecodeError, pd.errors.ParserError) as exc:
        raise InstrumentMasterError(
            f"Could not read the cached Dhan instrument master: {exc}"
        ) from exc
    return master


def fetch_security_master() -> pd.DataFrame:
    """Download and cache Dhan's detailed master; callers must gate this on a button click."""
    try:
        master = dhanhq.fetch_security_list(
            mode="detailed",
            filename=str(SECURITY_MASTER_PATH),
        )
    except (OSError, ValueError, requests.RequestException) as exc:
        raise InstrumentMasterError(f"Could not fetch Dhan's instrument master: {exc}") from exc
    if not isinstance(master, pd.DataFrame) or master.empty:
        raise InstrumentMasterError(
            "Dhan did not return an instrument master. Check the connection and try again."
        )
    try:
        master.to_csv(SECURITY_MASTER_PATH, index=False)
    except OSError as exc:
        raise InstrumentMasterError(
            f"Could not save Dhan's instrument master: {exc}"
        ) from exc
    return master


def save_india_vix(instrument: Instrument) -> None:
    """Persist and register India VIX metadata derived from the downloaded master."""
    instruments.register_india_vix(instrument)
    payload = {
        "name": instrument.name,
        "security_id": instrument.security_id,
        "exchange_segment": instrument.exchange_segment,
        "instrument_type": instrument.instrument_type,
    }
    try:
        VIX_METADATA_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        raise InstrumentMasterError(f"Could not save India VIX metadata: {exc}") from exc


def restore_india_vix() -> Instrument | None:
    """Restore VIX metadata from disk, or resolve it from a previously fetched master."""
    if VIX_METADATA_PATH.exists():
        try:
            payload = json.loads(VIX_METADATA_PATH.read_text(encoding="utf-8"))
            instrument = Instrument(**payload)
        except (OSError, ValueError, TypeError) as exc:
            raise InstrumentMasterError(
                f"Could not read cached India VIX metadata: {exc}"
            ) from exc
        instruments.register_india_vix(instrument)
        return instrument

    master = load_security_master()
    if master is None:
        return None
    try:
        instrument = instruments.india_vix_from_master(master)
    except ValueError as exc:
        raise InstrumentMasterError(str(exc)) from exc
    save_india_vix(instrument)
    return instrument


def _column_map(master: pd.DataFrame) -> dict[str, object]:
    return {str(column).strip().lower(): column for column in master.columns}


def _find_column(columns: dict[str, object], *names: str) -> object | None:
    return next((columns[name.lower()] for name in names if name.lower() in columns), None)


def _normalized_text(values: pd.Series) -> pd.Series:
    return values.fillna("").astype(str).str.upper().str.replace(r"[^A-Z0-9]", "", regex=True)


def _parse_expiry(value: object) -> date | None:
    if pd.isna(value):
        return None
    if isinstance(value, (int, float)):
        if value > 1_000_000_000:
            parsed = pd.to_datetime(value, unit="s", errors="coerce")
        else:
            parsed = pd.to_datetime(str(value), errors="coerce")
    else:
        parsed = pd.to_datetime(value, errors="coerce")
    return None if pd.isna(parsed) else parsed.date()


def _fno_segment(underlying: str) -> str:
    """NSEFNO for NIFTY, BSEFNO for SENSEX (normalised the way the master is compared)."""
    from config.underlying import PROFILES

    profile = PROFILES.get(str(underlying).strip().upper())
    return (profile.option_segment if profile else "NSE_FNO").replace("_", "")


def _option_rows(
    master: pd.DataFrame, underlying: str
) -> tuple[pd.DataFrame, dict[str, object]]:
    if master.empty:
        raise InstrumentMasterError("The cached Dhan instrument master is empty.")
    columns = _column_map(master)
    instrument_col = _find_column(
        columns,
        "SEM_INSTRUMENT_NAME",
        "INSTRUMENT",
        "instrument_type",
        "SEM_INSTRUMENT_TYPE",
        "INSTRUMENT_TYPE",
        "instrument",
    )
    api_segment_col = _find_column(
        columns, "SEM_EXM_EXCH_ID", "exchange_segment", "exchangeSegment"
    )
    exchange_id_col = _find_column(columns, "EXCH_ID", "exchange_id")
    segment_code_col = _find_column(columns, "SEGMENT", "segment")
    expiry_col = _find_column(
        columns, "SEM_EXPIRY_DATE", "SM_EXPIRY_DATE", "expiry_date", "expiry"
    )
    strike_col = _find_column(
        columns, "SEM_STRIKE_PRICE", "STRIKE_PRICE", "strike_price", "strike"
    )
    if any(column is None for column in (instrument_col, expiry_col, strike_col)):
        raise InstrumentMasterError(
            "The cached instrument master is missing option type, segment, expiry or strike fields."
        )
    if api_segment_col is None and (exchange_id_col is None or segment_code_col is None):
        raise InstrumentMasterError(
            "The cached instrument master is missing option type, segment, expiry or strike fields."
        )

    instrument_names = _normalized_text(master[instrument_col])
    if api_segment_col is not None:
        api_segments = master[api_segment_col].fillna("").astype(str).str.strip()
    else:
        exchanges = _normalized_text(master[exchange_id_col])
        segment_codes = _normalized_text(master[segment_code_col])
        api_segments = pd.Series("", index=master.index, dtype="object")
        for exchange, code, api_name in (
            ("NSE", "D", "NSE_FNO"),
            ("BSE", "D", "BSE_FNO"),
            ("NSE", "E", "NSE_EQ"),
            ("BSE", "E", "BSE_EQ"),
            ("NSE", "I", "IDX_I"),
            ("NSE", "C", "NSE_CURRENCY"),
            ("BSE", "C", "BSE_CURRENCY"),
            ("MCX", "M", "MCX_COMM"),
        ):
            api_segments.loc[exchanges.eq(exchange) & segment_codes.eq(code)] = api_name
    matches = (
        instrument_names.str.contains("OPT", regex=False)
        & _normalized_text(api_segments).eq(_fno_segment(underlying))
    )
    underlying_col = _find_column(
        columns,
        "SEM_UNDERLYING_SYMBOL",
        "underlying_symbol",
        "SEM_ROOT_SYMBOL",
        "root_symbol",
        "underlying",
    )
    symbol_cols = [
        columns[name]
        for name in (
            "sem_trading_symbol",
            "trading_symbol",
            "symbol",
            "sem_custom_symbol",
            "custom_symbol",
            "symbol_name",
            "display_name",
        )
        if name in columns
    ]
    target = _normalized_text(pd.Series([underlying])).iloc[0]
    symbols_match = pd.Series(False, index=master.index)
    for column in symbol_cols:
        symbols_match |= _normalized_text(master[column]).str.startswith(target)
    if underlying_col is not None:
        roots = _normalized_text(master[underlying_col])
        matches &= roots.eq(target) | (roots.eq("") & symbols_match)
    elif symbol_cols:
        matches &= symbols_match
    else:
        raise InstrumentMasterError(
            "The cached instrument master has no underlying or trading-symbol field."
        )
    rows = master.loc[matches].copy()
    rows["_parsed_expiry"] = rows[expiry_col].map(_parse_expiry)
    rows["_parsed_strike"] = pd.to_numeric(rows[strike_col], errors="coerce")
    return rows, {
        "columns": columns,
        "expiry": expiry_col,
        "strike": strike_col,
        "instrument": instrument_col,
        "api_segments": api_segments.loc[rows.index],
        "underlying": underlying_col,
        "symbols": symbol_cols,
    }


def option_expiries(master: pd.DataFrame, underlying: str = "NIFTY") -> list[date]:
    rows, _ = _option_rows(master, underlying)
    return sorted(set(rows["_parsed_expiry"].dropna()))


def option_strikes(
    master: pd.DataFrame, expiry: date, underlying: str = "NIFTY"
) -> list[float]:
    rows, _ = _option_rows(master, underlying)
    return sorted(set(rows.loc[rows["_parsed_expiry"].eq(expiry), "_parsed_strike"].dropna()))


def resolve_option_contract(
    master: pd.DataFrame,
    expiry: date,
    strike: float,
    option_type: str,
    underlying: str = "NIFTY",
) -> Instrument:
    """Resolve an option's Dhan API fields from a previously fetched security master."""
    side = option_type.upper()
    if side not in {"CE", "PE"}:
        raise ValueError("option_type must be CE or PE.")
    rows, metadata = _option_rows(master, underlying)
    if rows.empty:
        raise InstrumentMasterError(f"No {underlying} option contracts were found in the master.")

    columns = metadata["columns"]
    option_type_col = _find_column(
        columns, "SEM_OPTION_TYPE", "OPTION_TYPE", "option_type", "SEM_OPTION_TYPE_NAME"
    )
    if option_type_col is not None:
        option_sides = _normalized_text(rows[option_type_col]).replace(
            {"CALL": "CE", "PUT": "PE"}
        )
    else:
        option_sides = pd.Series("", index=rows.index)
    for column in metadata["symbols"]:
        suffix = _normalized_text(rows[column]).str.extract(r"(CE|PE)$", expand=False)
        option_sides = option_sides.where(option_sides.ne(""), suffix)

    matches = (
        rows["_parsed_expiry"].eq(expiry)
        & rows["_parsed_strike"].sub(float(strike)).abs().lt(0.005)
        & option_sides.eq(side)
    )
    selected = rows.loc[matches]
    if selected.empty:
        raise InstrumentMasterError(
            f"{underlying} {expiry:%Y-%m-%d} {strike:g} {side} was not found in the cached master."
        )
    if len(selected) != 1:
        raise InstrumentMasterError(
            f"The cached master contains multiple rows for {underlying} "
            f"{expiry:%Y-%m-%d} {strike:g} {side}."
        )

    row = selected.iloc[0]
    security_col = _find_column(
        columns, "SEM_SMST_SECURITY_ID", "security_id", "securityId"
    )
    if security_col is None:
        raise InstrumentMasterError("The cached instrument master has no security ID field.")
    security_id = str(row[security_col]).strip()
    if security_id.endswith(".0") and security_id[:-2].isdigit():
        security_id = security_id[:-2]
    segment = str(metadata["api_segments"].loc[row.name]).strip()
    instrument_type = str(row[metadata["instrument"]]).strip()
    if not security_id or not segment or not instrument_type:
        raise InstrumentMasterError("The selected option is missing Dhan API fields.")
    strike_name = f"{float(strike):g}".replace(".", "p")
    name = f"{underlying.upper()}_OPT_{expiry:%Y%m%d}_{strike_name}_{side}"
    return Instrument(name, security_id, segment, instrument_type)
