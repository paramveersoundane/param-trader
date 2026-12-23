"""Streamlit entrypoint for the market portal and historical-data index."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import streamlit as st

from app.token_gate import require_valid_token
from config import underlying

popout = st.query_params.get("popout", "false").lower() in {"1", "true", "yes"}
st.set_page_config(
    page_title=f"param-trader · {underlying.ACTIVE.name}",
    layout="wide",
    initial_sidebar_state="collapsed" if popout else "expanded",
)

require_valid_token()   # asks for a TOTP code when the Dhan token is missing or has ended

page = st.navigation(
    [
        st.Page(
            "main_portal.py",
            title="Market Portal",
            icon=":material/monitoring:",
            default=True,
        ),
        st.Page(
            "history_data.py",
            title="Historical Data",
            url_path="history-data",
            icon=":material/database:",
        ),
        st.Page("live_signals.py", title="Live Signals", url_path="live"),
        st.Page("live_chart.py", title="Live Chart", url_path="live-chart"),
    ],
    position="sidebar",
)
page.run()
