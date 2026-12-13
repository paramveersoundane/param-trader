"""Read-only live signals: polls Dhan REST for closed candles. Places no orders."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from analysis.backtest import aggregate_intraday
from core import instruments
from core.instrument_master import (
    load_security_master,
    option_expiries,
    option_strikes,
    resolve_option_contract,
)
from core.market_data import fetch_intraday
from strategies.contracts import StrategyContext
from strategies.registry import available_strategies, load_strategy

IST = ZoneInfo("Asia/Kolkata")


def closed_three_minute(candles: pd.DataFrame, now: datetime) -> pd.DataFrame:
    """Drop the still-forming 3-minute candle, then aggregate."""
    cutoff = pd.Timestamp(now).floor("3min")
    return aggregate_intraday(candles[candles.index < cutoff], 3)


st.subheader("Live signals (paper only)")
master = load_security_master()
if master is None:
    st.info("Fetch the Dhan instrument list from the Market Portal first.")
    st.stop()

names = available_strategies()
name = st.selectbox("Strategy", names)
expiry = st.selectbox(
    "Expiry", [e for e in option_expiries(master) if e >= date.today()]
)
if expiry is None:
    st.info("No upcoming expiry in the cached instrument list. Fetch it again.")
    st.stop()
strikes = option_strikes(master, expiry)
strike = st.selectbox("Strike (pick today's ATM)", strikes, index=len(strikes) // 2)
running = st.toggle("Run (polls Dhan every 60 seconds)")


@st.fragment(run_every=60 if running else None)
def monitor() -> None:
    if not running:
        return
    now = datetime.now(IST)
    start = now.date() - timedelta(days=7)
    try:
        contracts = [instruments.NIFTY] + [
            resolve_option_contract(master, expiry, strike, side) for side in ("CE", "PE")
        ]
        spot, calls, puts = [
            closed_three_minute(fetch_intraday(c, 1, start, now.date()), now)
            for c in contracts
        ]
        result = load_strategy(name).run(StrategyContext(spot, calls, puts))
    except Exception as exc:  # noqa: BLE001 - show API and data errors, retry next poll
        st.error(f"Live update failed: {exc}")
        return
    if result.bars.empty or "ce_entry_signal" not in result.bars:
        st.info("Not enough aligned candles yet.")
        return
    last = result.bars.iloc[-1]
    candle = result.bars.index[-1]
    if now - candle > timedelta(minutes=8):
        st.warning(f"Stale data (market closed or feed delayed). Last candle {candle:%d %b %H:%M}.")
    else:
        sides = [s for s in ("CE", "PE") if last[f"{s.lower()}_entry_signal"]]
        if sides:
            st.success(f"BUY signal: {strike:g} {' / '.join(sides)} on the {candle:%H:%M} candle")
        else:
            st.info(f"No signal on the {candle:%H:%M} candle.")
    today = result.bars[result.bars.index.date == now.date()]
    hits = today[today["ce_entry_signal"] | today["pe_entry_signal"]]
    st.dataframe(hits[["spot_close", "ce_close", "pe_close", "ce_entry_signal", "pe_entry_signal"]])


monitor()
