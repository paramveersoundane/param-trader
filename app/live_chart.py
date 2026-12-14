"""Live NIFTY and option chart. Data comes from scripts/record_live.py. No orders."""
import streamlit as st

from core import live_server, live_view


@st.cache_resource
def server_url() -> str:
    return live_server.start()


st.subheader("Live chart")
try:
    url = server_url()
except OSError as exc:
    st.error(f"Could not start the chart server on port {live_server.PORT}: {exc}")
    st.stop()

if st.button("Load / repair from Dhan (7 days, five strikes around ATM)"):
    try:
        with st.spinner("Fetching candles"):
            st.success(f"Candles saved: {live_view.backfill()}")
    except Exception as exc:  # noqa: BLE001 - show API errors
        st.error(f"Load failed: {exc}")

st.iframe(url, height=1150)
st.caption(f"Open full screen: {url}")
