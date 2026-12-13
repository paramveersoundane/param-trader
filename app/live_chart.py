"""Candles from the running recorder (scripts/record_live.py)."""
import plotly.graph_objects as go
import streamlit as st

from core.live_recorder import LIVE_DIR, load_day

st.subheader("Live chart")
days = sorted((p for p in LIVE_DIR.glob("*") if p.is_dir()), reverse=True)
if not days:
    st.info("Nothing recorded yet. Run: python scripts/record_live.py")
    st.stop()
folder = st.selectbox("Session", days, format_func=lambda p: p.name)
names = sorted({p.stem for p in folder.glob("*.csv")} | {"NIFTY"})
name = st.selectbox("Instrument", names, index=names.index("NIFTY"))
minutes = st.radio("Minutes", [1, 3, 5], horizontal=True)


@st.fragment(run_every=2)
def draw() -> None:
    bars = load_day(folder, name, forming=True)
    if bars.empty:
        st.info("Waiting for the first candle.")
        return
    shown = bars.resample(f"{minutes}min").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    figure = go.Figure(go.Candlestick(
        x=shown.index, open=shown.open, high=shown.high, low=shown.low, close=shown.close))
    figure.update_layout(height=550, xaxis_rangeslider_visible=False,
                         uirevision=f"{folder.name}-{name}-{minutes}")
    st.plotly_chart(figure, key="live")
    st.caption(f"Last candle {shown.index[-1]:%H:%M}; "
               f"{int(bars.partial.sum())} partial minute(s).")


draw()
