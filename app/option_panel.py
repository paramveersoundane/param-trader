"""Five-strike option chain shown beside the Nifty chart."""
from datetime import datetime
from urllib.parse import urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import streamlit as st

from core.instruments import Instrument
from core.option_chain import analyze_chain, atm_window, fetch_chain, fetch_expiries


def _chart_url(expiry: str, strike: float, side: str, interval: str, lookback: int) -> str:
    url = st.context.url or ""
    current = urlsplit(url.decode("utf-8") if isinstance(url, bytes) else str(url))
    params = {
        "option_chart": "1", "popout": "1", "option_expiry": expiry,
        "option_strike": f"{strike:g}", "option_type": side,
        "interval": interval, "lookback": str(lookback),
    }
    return urlunsplit((current.scheme, current.netloc, current.path, urlencode(params), ""))


def _table(rows: list[dict], expiry: str, interval: str, lookback: int) -> str:
    def icon(row, side):
        link = _chart_url(expiry, row["strike"], side, interval, lookback).replace("&", "&amp;")
        return (f" <a href='{link}' target='_blank' title='Open {row['strike']:,.0f} {side} chart' "
                "style='text-decoration:none'>\U0001F4C8</a>")

    def price(row, side):
        ltp, change = row[f"{side}_ltp"], row[f"{side}_change"]
        if ltp is None:
            return "-"
        if change is None:
            return f"{ltp:,.2f}"
        color = "#26a69a" if change >= 0 else "#ef5350"
        return f"{ltp:,.2f}<br><small style='color:{color}'>{change:+,.2f}</small>"

    def oi(value):
        return "-" if value is None else f"{value / 1e5:,.1f}L"

    body = "".join(
        f"<tr class='{'atm' if r['atm'] else ''}'><td>{oi(r['ce_oi'])}</td><td>{price(r, 'ce')}{icon(r, 'CE')}</td>"
        f"<th>{r['strike']:,.0f}{'<br><small>ATM</small>' if r['atm'] else ''}</th>"
        f"<td>{price(r, 'pe')}{icon(r, 'PE')}</td><td>{oi(r['pe_oi'])}</td></tr>"
        for r in rows
    )
    return (
        "<style>.oc{width:100%;border-collapse:collapse;font-size:13px;font-variant-numeric:tabular-nums}"
        ".oc td,.oc th{padding:7px 4px;text-align:center;border-bottom:1px solid rgba(128,128,128,.3)}"
        ".oc .atm{background:rgba(255,193,7,.18)}</style>"
        "<table class='oc'><tr><th>Call OI</th><th>Call LTP</th><th>Strike</th>"
        f"<th>Put LTP</th><th>Put OI</th></tr>{body}</table>"
    )


@st.fragment  # refreshing the chain must not redraw the chart
def option_chain_panel(
    inst: Instrument,
    daily_pivots: dict[str, float] | None = None,
    interval: str = "5",
    lookback: int = 30,
) -> None:
    expiry_key = f"oc_expiries_{inst.name}"
    data_key = f"oc_data_{inst.name}"
    data_cache_key = f"oc_data_by_expiry_{inst.name}"
    error_key = f"oc_error_{inst.name}"
    st.markdown(f"**{inst.name} option chain**")

    refresh = st.button("Refresh chain", key=f"oc_refresh_{inst.name}", width="stretch")
    expiries = st.session_state.get(expiry_key)
    if not expiries and refresh:
        try:
            with st.spinner("Loading option expiries from Dhan..."):
                expiries = fetch_expiries(inst)
            st.session_state[expiry_key] = expiries
        except Exception as exc:  # noqa: BLE001 - network, credentials and API errors
            st.session_state[error_key] = f"Could not load option expiries: {exc}"
            expiries = []

    expiries = expiries or []
    if not expiries:
        if st.session_state.get(error_key):
            st.error(st.session_state[error_key])
        else:
            st.info("Click Refresh chain to fetch upcoming option expiries from Dhan.")
        return

    expiry_widget_key = f"oc_expiry_{inst.name}"
    if st.session_state.get(expiry_widget_key) not in expiries:
        st.session_state[expiry_widget_key] = expiries[0]
    expiry = st.selectbox("Expiry", expiries, key=expiry_widget_key)

    data_by_expiry = st.session_state.get(data_cache_key, {})
    data = data_by_expiry.get(expiry)
    if data is not None and "strikes" not in data:
        data = None
    if refresh:
        try:
            with st.spinner("Loading option chain from Dhan..."):
                spot, oc = fetch_chain(inst, expiry)
            data = {
                "expiry": expiry,
                "spot": spot,
                "rows": atm_window(spot, oc),
                "strikes": [float(strike) for strike in sorted(oc, key=float)],
                "analysis": analyze_chain(spot, oc),
                "at": datetime.now(ZoneInfo("Asia/Kolkata")),
            }
            data_by_expiry[expiry] = data
            st.session_state[data_cache_key] = data_by_expiry
            st.session_state[data_key] = data
            st.session_state.pop(error_key, None)
        except Exception as exc:  # noqa: BLE001 - surface Dhan/network failures in the UI
            st.session_state[error_key] = f"Option chain unavailable: {exc}"
    elif data is None:
        st.info("Click Refresh chain to fetch the selected expiry from Dhan.")

    if data is not None:
        st.session_state[data_key] = data
    if st.session_state.get(error_key):
        st.error(st.session_state[error_key])
    if data and data["expiry"] == expiry:
        st.markdown(
            _table(data["rows"], expiry, interval, lookback), unsafe_allow_html=True
        )
        st.caption(f"Spot {data['spot']:,.2f}. Updated {data['at']:%H:%M:%S} IST.")
        strikes = data["strikes"]
        strike_key = f"oc_chart_strike_{inst.name}"
        if strikes:
            if st.session_state.get(strike_key) not in strikes:
                st.session_state[strike_key] = min(
                    strikes, key=lambda value: abs(value - data["spot"])
                )
            strike = st.selectbox(
                "Option strike to chart",
                strikes,
                key=strike_key,
                format_func=lambda value: f"{value:,.0f}",
            )
            side = st.selectbox(
                "Option type to chart",
                ["CE", "PE"],
                key=f"oc_chart_type_{inst.name}",
            )
            chart_url = _chart_url(data["expiry"], strike, side, interval, lookback)
            st.link_button("Open option chart in new tab", chart_url, width="stretch")
        if st.checkbox(
            "Show daily support/resistance and max pain",
            value=False,
            key=f"oc_analysis_enabled_{inst.name}",
        ):
            analysis = data["analysis"]
            max_pain = analysis["max_pain"]
            st.metric("Max pain", f"{max_pain:,.0f}" if max_pain is not None else "Unavailable")

            support = analysis["support"]
            resistance = analysis["resistance"]
            support_text = ", ".join(
                f"{level['strike']:,.0f} ({level['oi'] / 1e5:,.1f}L OI)"
                for level in support
            ) or "Unavailable"
            resistance_text = ", ".join(
                f"{level['strike']:,.0f} ({level['oi'] / 1e5:,.1f}L OI)"
                for level in resistance
            ) or "Unavailable"
            st.markdown(f"**Put OI support (at/below spot):** {support_text}")
            st.markdown(f"**Call OI resistance (at/above spot):** {resistance_text}")

            if daily_pivots:
                pivot_text = " · ".join(
                    f"{name} {value:,.2f}" for name, value in daily_pivots.items()
                )
                st.markdown(f"**Prior-session classic pivots:** {pivot_text}")
            else:
                st.caption("Prior-session pivots are unavailable; at least two sessions are needed.")
