"""Step 3: chart page.  Run from the project root:  streamlit run app/streamlit_app.py"""
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from analysis.indicators import atr, ema, vwap  # noqa: E402
from app.chart import build_figure  # noqa: E402
from core import instruments  # noqa: E402
from core.market_data import DataFetchError, cache_path, get_history, load_cached  # noqa: E402

st.set_page_config(page_title="param-trader", layout="wide")
st.title("param-trader")


@st.cache_data(show_spinner=False)
def read_cache(symbol: str, interval: str, file_mtime: float):
    """Read the CSV cache; file_mtime in the key refreshes it when new data is saved."""
    inst = instruments.get(symbol)
    return load_cached(inst, "D" if interval == "D" else int(interval))


with st.sidebar:
    symbol = st.selectbox("Instrument", sorted(instruments.INSTRUMENTS))
    interval = st.selectbox("Interval", ["1", "5", "15", "25", "60", "D"], index=1,
                            format_func=lambda v: "Daily" if v == "D" else f"{v} min")
    lookback = st.slider("Lookback (calendar days)", 3, 365, 30)
    st.divider()
    ema_fast = st.number_input("EMA fast", 2, 200, 9)
    ema_slow = st.number_input("EMA slow", 2, 400, 21)
    atr_len = st.number_input("ATR length", 2, 100, 14)
    show_vwap = st.checkbox("VWAP (intraday)", value=False)
    show_prev = st.checkbox("Previous day high / low (intraday)", value=True)
    st.divider()
    fetch_clicked = st.button("Fetch / update from Dhan", width="stretch")

inst = instruments.get(symbol)
iv = "D" if interval == "D" else int(interval)
intraday = interval != "D"
interval_text = "daily" if interval == "D" else f"{interval}-minute"

if fetch_clicked:
    with st.spinner("Fetching from Dhan..."):
        try:
            today = date.today()
            get_history(inst, iv, today - timedelta(days=lookback), today)
            st.cache_data.clear()
            st.sidebar.success("Cache updated.")
        except DataFetchError as exc:
            st.sidebar.error(f"Fetch failed: {exc}")
        except Exception as exc:  # noqa: BLE001
            st.sidebar.error(f"Error: {exc}")

path = cache_path(inst, iv)
mtime = path.stat().st_mtime if path.exists() else 0.0
full = read_cache(symbol, interval, mtime)

if full is None or full.empty:
    st.info(f"No cached {interval_text} data for {inst.name} yet. Click **Fetch / update from Dhan** "
            f"in the sidebar, or run: python scripts/fetch_history.py --interval {interval} --days {lookback}")
    st.stop()

# Indicators use the whole cache so EMAs/ATR are warmed up, then we trim to the lookback.
ema_cols_full = {f"EMA {ema_fast}": ema(full["close"], int(ema_fast)),
                 f"EMA {ema_slow}": ema(full["close"], int(ema_slow))}
atr_full = atr(full, int(atr_len))
vwap_full = vwap(full) if (show_vwap and intraday) else None

cutoff = full.index[-1] - pd.Timedelta(days=lookback)
mask = full.index >= cutoff
view = full[mask]
ema_cols = {k: v[mask] for k, v in ema_cols_full.items()}
atr_view = atr_full[mask]
vwap_view = vwap_full[mask] if vwap_full is not None else None

# Header numbers
last = float(view["close"].iloc[-1])
if intraday:
    day_close = view.groupby(view.index.date)["close"].last()
    prev_close = float(day_close.iloc[-2]) if len(day_close) > 1 else float(view["open"].iloc[0])
else:
    prev_close = float(view["close"].iloc[-2]) if len(view) > 1 else last
change = last - prev_close
atr_now = float(atr_view.iloc[-1])

c1, c2, c3, c4 = st.columns(4)
c1.metric("Last close", f"{last:,.2f}", f"{change:+,.2f} ({change / prev_close * 100:+.2f}%)")
c2.metric(f"ATR({int(atr_len)}) points", f"{atr_now:,.2f}")
c3.metric("ATR % of price", f"{atr_now / last * 100:.3f}%")
c4.metric("Candles shown", f"{len(view):,}")

fig = build_figure(
    view,
    intraday=intraday,
    ema_cols=ema_cols,
    atr_series=atr_view,
    atr_len=int(atr_len),
    vwap_series=vwap_view,
    prev_day_levels=show_prev,
)
st.plotly_chart(fig, width="stretch")
st.caption(f"Source: local cache ({path.name}). Last candle: {view.index[-1]:%Y-%m-%d %H:%M} IST.")

with st.expander("Data"):
    st.dataframe(view.tail(300), width="stretch")
