"""Live index and option chart (NIFTY, or SENSEX in the SENSEX copy). Data comes from the recorder."""
import streamlit as st

from config import underlying
from core import live_server, live_view


@st.cache_resource
def server_url() -> str:
    return live_server.start()


st.subheader(f"Live chart · {underlying.ACTIVE.name}")
try:
    url = server_url()
except OSError as exc:
    st.error(f"Could not start the chart server on port {live_server.PORT}: {exc}")
    st.stop()

ss = st.session_state
ss.setdefault("repair_busy", False)
ss.setdefault("repair_msg", None)


def _begin_repair() -> None:
    ss.repair_busy = True
    ss.repair_msg = None


# Disabled while the load runs, so a second click cannot restart (interrupt) it.
st.button("Load / repair from Dhan (7 days, five strikes around ATM)",
          disabled=ss.repair_busy, on_click=_begin_repair)
notice = st.container()
if ss.repair_msg:
    with notice:
        getattr(st, ss.repair_msg[0])(ss.repair_msg[1])

# The chart is drawn before the slow work so it stays visible and live while candles load.
st.iframe(url, height=1150)
st.caption(f"Open full screen: {url}")

if ss.repair_busy:
    try:
        with notice, st.spinner("Fetching candles from Dhan. Please wait, controls are locked."):
            ss.repair_msg = ("success", f"Candles saved: {live_view.backfill()}")
    except Exception as exc:  # noqa: BLE001 - show API errors
        ss.repair_msg = ("error", f"Load failed: {exc}")
    ss.repair_busy = False
    st.rerun()
