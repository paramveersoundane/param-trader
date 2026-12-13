"""Local index of historical market-data caches."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from config import settings
from core.history_catalog import HistoryCatalogError, load_history_index


st.title("Historical Data")
st.caption(
    "A local-only inventory of cached candle history. This page never contacts Dhan."
)
st.code(str(settings.DATA_DIR / "history_index.json"), language=None)

refresh_col, _ = st.columns([1, 5])
with refresh_col:
    refresh_index = st.button("Rebuild index", type="secondary")

try:
    history_index = load_history_index(force_refresh=refresh_index)
except (HistoryCatalogError, OSError, ValueError, pd.errors.ParserError) as exc:
    st.error(f"Could not load the historical-data index: {exc}")
    st.stop()

if history_index.empty:
    st.info("No cached candle datasets are present yet.")
    st.stop()

total_rows = int(history_index["rows"].sum())
first_date = history_index["start_date"].min()
last_date = history_index["end_date"].max()
metric_cols = st.columns(3)
metric_cols[0].metric("Datasets", len(history_index))
metric_cols[1].metric("Cached candles", f"{total_rows:,}")
metric_cols[2].metric("Overall date span", f"{first_date} to {last_date}")

search = st.text_input("Filter datasets", placeholder="For example: NIFTY or CE")
intervals = ["All"] + sorted(history_index["interval"].unique().tolist())
selected_interval = st.selectbox("Interval", intervals)
visible = history_index.copy()
if search:
    visible = visible[
        visible["dataset"].str.contains(search, case=False, regex=False)
        | visible["filename"].str.contains(search, case=False, regex=False)
    ]
if selected_interval != "All":
    visible = visible[visible["interval"] == selected_interval]

table = visible.assign(
    sessions=visible["sessions"].map(len),
    size_mb=visible["size_bytes"].div(1024 * 1024).round(2),
)[
    [
        "dataset",
        "interval",
        "start_date",
        "end_date",
        "rows",
        "sessions",
        "size_mb",
        "modified_at",
        "filename",
    ]
].rename(
    columns={
        "dataset": "Dataset",
        "interval": "Interval",
        "start_date": "From",
        "end_date": "To",
        "rows": "Candles",
        "sessions": "Sessions",
        "size_mb": "Size (MB)",
        "modified_at": "Cache updated (UTC)",
        "filename": "Cache file",
    }
)
st.dataframe(table, hide_index=True, width="stretch")

with st.expander("Available trading dates"):
    for row in visible.itertuples(index=False):
        sessions = ", ".join(row.sessions)
        st.markdown(f"**{row.dataset} · {row.interval}:** {sessions}")

st.caption(
    "The index is rebuilt automatically when cache files change. Rebuilding only scans "
    "local CSV files; it does not fetch or update market data."
)
