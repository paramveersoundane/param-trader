"""Pop-out chart for a selected NIFTY option contract."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import plotly.graph_objects as go
import pandas as pd
import streamlit as st

from analysis.indicators import (
    atr,
    bollinger_bands,
    classic_pivots,
    ema,
    macd,
    rsi,
    supertrend,
    volume_profile,
    vwap,
)
from app.chart import build_figure
from app.interactive_chart import chart_html
from core.instrument_master import (
    InstrumentMasterError,
    load_security_master,
    resolve_option_contract,
)
from core.market_data import DataFetchError, cache_path, get_history, load_cached

IST = ZoneInfo("Asia/Kolkata")
INTERVALS = ["1", "5", "15", "25", "60", "D"]


def _query_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        return max(minimum, min(maximum, int(st.query_params.get(name, default))))
    except (TypeError, ValueError):
        return default


def _profile_figure(profile, low: float, high: float, height: int) -> go.Figure:
    bins = profile.bins
    colors = [
        "#fbc02d" if price == profile.point_of_control else "#78909c"
        for price in bins["price"]
    ]
    figure = go.Figure(
        go.Bar(
            x=bins["volume"],
            y=bins["price"],
            orientation="h",
            marker_color=colors,
            hovertemplate="Price: %{y:,.2f}<br>Volume: %{x:,.0f}<extra></extra>",
            name="Volume",
        )
    )
    for level, color, label in (
        (profile.point_of_control, "#fbc02d", "POC"),
        (profile.value_area_high, "#80cbc4", "VAH"),
        (profile.value_area_low, "#80cbc4", "VAL"),
    ):
        if level is not None:
            figure.add_hline(
                y=level,
                line_color=color,
                line_dash="dash",
                annotation_text=label,
                annotation_position="top left",
            )
    figure.update_layout(
        height=height,
        margin=dict(l=8, r=8, t=30, b=35),
        showlegend=False,
        xaxis_title="Volume",
        yaxis_title="Option premium",
    )
    figure.update_xaxes(tickformat=",.0f", showgrid=True)
    if high <= low:
        low -= 0.01
        high += 0.01
    figure.update_yaxes(tickformat=",.2f", range=[low, high])
    return figure


def render_option_chart_popout() -> None:
    """Render a cached option chart; fetching candles remains a deliberate action."""
    expiry_text = st.query_params.get("option_expiry", "")
    strike_text = st.query_params.get("option_strike", "")
    option_type = st.query_params.get("option_type", "").upper()
    try:
        expiry = date.fromisoformat(expiry_text)
        strike = float(strike_text)
        if strike <= 0 or option_type not in {"CE", "PE"}:
            raise ValueError
    except ValueError:
        st.error("The option chart link has an invalid expiry, strike, or CE/PE type.")
        return

    interval = st.query_params.get("interval", "5")
    if interval not in INTERVALS:
        interval = "5"
    lookback = _query_int("lookback", 30, 3, 365)

    try:
        master = load_security_master()
        if master is None:
            st.error("The cached Dhan instrument list is unavailable. Fetch it from the main portal first.")
            return
        contract = resolve_option_contract(master, expiry, strike, option_type)
    except (InstrumentMasterError, ValueError) as exc:
        st.error(f"Could not resolve this option contract: {exc}")
        return

    st.title(f"{contract.name} option chart")
    st.caption(
        f"Expiry {expiry:%d %b %Y} · {interval} "
        f"{'daily' if interval == 'D' else 'minute'} bars · {lookback}-day lookback"
    )

    path = cache_path(contract, interval)
    try:
        candles = load_cached(contract, interval)
    except (OSError, ValueError, pd.errors.ParserError) as exc:
        st.error(f"Could not read the option candle cache: {exc}")
        return
    if candles is None or candles.empty:
        st.info(f"No local candle cache exists for {contract.name} ({path.name}).")
        if expiry < date.today():
            st.warning("This contract has expired; expired-option candle fetching is not supported here.")
        elif st.button("Fetch option candles from Dhan"):
            try:
                with st.spinner("Fetching option candles..."):
                    fetched = get_history(
                        contract,
                        "D" if interval == "D" else int(interval),
                        date.today() - timedelta(days=lookback),
                        date.today(),
                    )
                if fetched.empty:
                    st.warning("Dhan returned no candles for this contract and interval.")
                else:
                    st.rerun()
            except (DataFetchError, OSError, ValueError) as exc:
                st.error(f"Could not fetch option candles: {exc}")
        return

    cutoff = datetime.now(IST) - timedelta(days=lookback)
    view = candles.loc[candles.index >= cutoff]
    if view.empty:
        st.info("The option cache has no candles in this lookback.")
        return

    ema9 = ema(candles["close"], 9)
    ema21 = ema(candles["close"], 21)
    _, upper, lower = bollinger_bands(candles["close"], 20, 2)
    trend = supertrend(candles, 10, 3)["supertrend"]
    atr_values = atr(candles, 14)
    rsi_values = rsi(candles["close"], 14)
    macd_line, signal_line, histogram = macd(candles["close"])
    vwap_values = vwap(candles)
    profile = volume_profile(view)

    ema_series = {
        "EMA 9": ema9.loc[view.index],
        "EMA 21": ema21.loc[view.index],
    }
    overlay_series = {
        "Bollinger upper": upper.loc[view.index],
        "Bollinger lower": lower.loc[view.index],
        "Supertrend(10, 3)": trend.loc[view.index],
    }
    panels = [
        {"title": "ATR (premium pts)", "name": "ATR(14)", "series": atr_values.loc[view.index]},
        {"title": "RSI(14)", "name": "RSI(14)", "series": rsi_values.loc[view.index], "decimals": 1},
        {"title": "Volume", "name": "Volume", "series": view["volume"], "kind": "bar", "decimals": 0},
        {
            "title": "MACD",
            "series": pd.DataFrame({
                "MACD": macd_line.loc[view.index],
                "Signal": signal_line.loc[view.index],
                "Histogram": histogram.loc[view.index],
            }),
        },
    ]
    price_levels = [
        {"label": f"Pivot {name}", "price": value, "color": "#78909c"}
        for name, value in classic_pivots(candles).items()
    ]
    for label, value, color in (
        ("Volume POC", profile.point_of_control, "#fbc02d"),
        ("Value area high", profile.value_area_high, "#80cbc4"),
        ("Value area low", profile.value_area_low, "#80cbc4"),
    ):
        if value is not None:
            price_levels.append({"label": label, "price": value, "color": color})

    shown = st.multiselect(
        "Indicators",
        ["EMA 9/21", "VWAP", "Volume", "Bollinger", "Supertrend", "ATR", "RSI", "MACD",
         "Pivots", "Previous day high/low", "Volume profile"],
        default=["EMA 9/21", "VWAP", "Volume"],
    )
    if "EMA 9/21" not in shown:
        ema_series = {}
    if "Bollinger" not in shown:
        overlay_series.pop("Bollinger upper")
        overlay_series.pop("Bollinger lower")
    if "Supertrend" not in shown:
        overlay_series.pop("Supertrend(10, 3)")
    panels = [p for p in panels if p["title"].split(" ")[0].split("(")[0] in shown]
    if "Pivots" not in shown:
        price_levels = [x for x in price_levels if not x["label"].startswith("Pivot")]
    if "Volume profile" not in shown:
        price_levels = [x for x in price_levels if x["label"].startswith("Pivot")]

    height = 760
    figure = build_figure(
        view,
        intraday=interval != "D",
        ema_cols=ema_series,
        vwap_series=vwap_values.loc[view.index] if "VWAP" in shown else None,
        vwap_name="VWAP (option volume)",
        overlay_series=overlay_series,
        panels=panels,
        price_levels=price_levels,
        prev_day_levels=interval != "D" and "Previous day high/low" in shown,
        height=height,
        price_decimals=2,
    )
    if "Volume profile" in shown:
        chart_col, profile_col = st.columns([4, 1], gap="small")
    else:
        chart_col, profile_col = st.container(), None
    with chart_col:
        st.iframe(
            chart_html(
                figure,
                key=f"option_{contract.name}_{interval}_{lookback}",
                dark=st.context.theme.type != "light",
            ),
            height=height + 35,
        )
        updated = datetime.fromtimestamp(path.stat().st_mtime, tz=IST)
        st.caption(
            f"Source: local cache ({path.name}). Last candle "
            f"{view.index[-1]:%Y-%m-%d %H:%M} IST; cache updated {updated:%Y-%m-%d %H:%M} IST."
        )
    if profile_col is not None:
      with profile_col:
        st.markdown("**Approx. volume profile**")
        st.caption("Bar volume is assigned to each candle's typical price.")
        if profile.bins.empty:
            st.info("Volume profile unavailable because these candles have no traded volume.")
        else:
            st.plotly_chart(
                _profile_figure(
                    profile,
                    float(view["low"].min()),
                    float(view["high"].max()),
                    height,
                ),
                width="stretch",
                config={"displayModeBar": False},
            )
            st.metric("POC", f"{profile.point_of_control:,.2f}")
            st.metric("Value area high", f"{profile.value_area_high:,.2f}")
            st.metric("Value area low", f"{profile.value_area_low:,.2f}")
    if not view["volume"].gt(0).any():
        st.warning("Option candles have no traded volume; VWAP and volume profile are unavailable.")
