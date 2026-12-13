import pandas as pd
import pytest

from core import instruments
from core.instrument_master import (
    InstrumentMasterError,
    option_expiries,
    option_strikes,
    resolve_option_contract,
    restore_india_vix,
)
from core.market_data import align_close


def _master():
    return pd.DataFrame({
        "SEM_TRADING_SYMBOL": ["NIFTY", "INDIA VIX"],
        "SEM_SMST_SECURITY_ID": [13, 987654],
        "SEM_EXM_EXCH_ID": ["IDX_I", "IDX_I"],
        "SEM_INSTRUMENT_NAME": ["INDEX", "INDEX"],
    })


def _option_master():
    return pd.DataFrame({
        "SEM_TRADING_SYMBOL": [
            "NIFTY 28 JAN 25000 CE",
            "NIFTY 28 JAN 25000 PE",
            "BANKNIFTY 28 JAN 25000 CE",
        ],
        "SEM_SMST_SECURITY_ID": [700001, 700002, 800001],
        "SEM_EXM_EXCH_ID": ["NSE_FNO", "NSE_FNO", "NSE_FNO"],
        "SEM_INSTRUMENT_NAME": ["OPTIDX", "OPTIDX", "OPTIDX"],
        "SEM_EXPIRY_DATE": ["2027-01-28", "2027-01-28", "2027-01-28"],
        "SEM_STRIKE_PRICE": [25000, 25000, 25000],
        "SEM_OPTION_TYPE": ["CE", "PE", "CE"],
    })


def _current_dhan_schema_master():
    return pd.DataFrame({
        "EXCH_ID": ["NSE", "NSE", "NSE"],
        "SEGMENT": ["D", "D", "I"],
        "SECURITY_ID": [700001, 700002, 987654],
        "INSTRUMENT": ["OPTIDX", "OPTIDX", "INDEX"],
        "INSTRUMENT_TYPE": ["OPTIDX", "OPTIDX", "INDEX"],
        "UNDERLYING_SYMBOL": ["NIFTY", "NIFTY", "INDIA VIX"],
        "SYMBOL_NAME": [
            "NIFTY-Dec2026-25600-CE",
            "NIFTY-Dec2026-25600-PE",
            "INDIA VIX",
        ],
        "DISPLAY_NAME": [
            "NIFTY 15 DEC 25600 CALL",
            "NIFTY 15 DEC 25600 PUT",
            "India VIX",
        ],
        "SM_EXPIRY_DATE": ["2026-12-15", "2026-12-15", None],
        "STRIKE_PRICE": [25600, 25600, None],
        "OPTION_TYPE": ["CE", "PE", None],
    })


def test_vix_security_fields_are_taken_from_dhan_master():
    vix = instruments.india_vix_from_master(_master())
    assert vix == instruments.Instrument("INDIA_VIX", "987654", "IDX_I", "INDEX")


def test_vix_resolution_fails_when_master_has_no_unambiguous_match():
    with pytest.raises(ValueError, match="not found"):
        instruments.india_vix_from_master(_master().iloc[:1])
    ambiguous = pd.concat([_master(), _master().iloc[[1]]], ignore_index=True)
    with pytest.raises(ValueError, match="multiple"):
        instruments.india_vix_from_master(ambiguous)


def test_restore_vix_uses_saved_local_master_without_a_network_call(tmp_path, monkeypatch):
    from core import instrument_master

    master_path = tmp_path / "security_master.csv"
    vix_path = tmp_path / "vix.json"
    _master().to_csv(master_path, index=False)
    monkeypatch.setattr(instrument_master, "SECURITY_MASTER_PATH", master_path)
    monkeypatch.setattr(instrument_master, "VIX_METADATA_PATH", vix_path)
    monkeypatch.setattr(instruments, "VIX", None)
    monkeypatch.delitem(instruments.INSTRUMENTS, "india_vix", raising=False)

    restored = restore_india_vix()
    assert restored is not None
    assert restored.security_id == "987654"
    assert instruments.get("india_vix") == restored
    assert vix_path.exists()


def test_align_close_keeps_missing_intraday_values_nan_and_maps_daily_by_day():
    intraday_source_index = pd.DatetimeIndex([
        "2026-12-10 09:15", "2026-12-10 09:25"
    ], tz="Asia/Kolkata")
    target_index = pd.DatetimeIndex([
        "2026-12-10 09:15", "2026-12-10 09:20", "2026-12-10 09:25"
    ], tz="Asia/Kolkata")
    intraday = pd.DataFrame({"close": [15.0, 16.0]}, index=intraday_source_index)
    aligned_intraday = align_close(intraday, target_index)
    assert aligned_intraday.iloc[0] == 15
    assert pd.isna(aligned_intraday.iloc[1])
    assert aligned_intraday.iloc[2] == 16

    daily_index = pd.DatetimeIndex(["2026-12-10 00:00"], tz="Asia/Kolkata")
    daily = pd.DataFrame({"close": [17.0]}, index=daily_index)
    aligned_daily = align_close(daily, target_index, daily=True)
    assert aligned_daily.tolist() == [17.0, 17.0, 17.0]


def test_option_expiry_strike_and_security_id_are_resolved_from_local_master():
    master = _option_master()
    expiry = pd.Timestamp("2027-01-28").date()
    assert option_expiries(master) == [expiry]
    assert option_strikes(master, expiry) == [25000.0]
    contract = resolve_option_contract(master, expiry, 25000, "PE")
    assert contract == instruments.Instrument(
        "NIFTY_OPT_20270128_25000_PE", "700002", "NSE_FNO", "OPTIDX"
    )
    with pytest.raises(InstrumentMasterError, match="not found"):
        resolve_option_contract(master, expiry, 25100, "CE")


def test_option_resolver_uses_underlying_column_when_available():
    master = _option_master()
    master["SEM_UNDERLYING_SYMBOL"] = ["NIFTY", "NIFTY", "BANKNIFTY"]
    master.loc[0, "SEM_TRADING_SYMBOL"] = "NIFTYFUTURELIKE 25000 CE"
    expiry = pd.Timestamp("2027-01-28").date()
    contract = resolve_option_contract(master, expiry, 25000, "CE")
    assert contract.security_id == "700001"


def test_current_dhan_master_schema_resolves_options_and_vix_segments():
    master = _current_dhan_schema_master()
    expiry = pd.Timestamp("2026-12-15").date()
    assert option_expiries(master) == [expiry]
    contract = resolve_option_contract(master, expiry, 25600, "PE")
    assert contract.security_id == "700002"
    assert contract.exchange_segment == "NSE_FNO"
    assert contract.instrument_type == "OPTIDX"
    assert instruments.india_vix_from_master(master) == instruments.Instrument(
        "INDIA_VIX", "987654", "IDX_I", "INDEX"
    )
