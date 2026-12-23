"""Streamlit screen that asks for a TOTP code when the Dhan token is missing or has ended."""
import time

import streamlit as st

from core import auth

RECHECK_SECONDS = 60   # how often a session re-checks the saved expiry (cheap; Dhan is asked only if unknown)


def require_valid_token() -> None:
    """Return when the token is fine (or the user chose to continue without one); else show the form and stop."""
    if st.session_state.get("token_gate_skipped"):
        return
    if st.session_state.get("token_ok_until", 0) > time.time():
        return
    if not auth.needs_new_token():
        st.session_state["token_ok_until"] = time.time() + RECHECK_SECONDS
        return

    st.title("Dhan access token needed")
    expiry = auth.token_expiry()
    st.write(
        f"The saved token ended {expiry:%Y-%m-%d %H:%M %Z}." if expiry
        else "There is no valid token in .env.")
    st.write("Enter the current 6-digit TOTP code from your authenticator app. It is used once and not saved.")
    with st.form("totp_form", clear_on_submit=True):
        code = st.text_input("TOTP code", max_chars=6, placeholder="123456")
        submitted = st.form_submit_button("Get new token", type="primary")
    if submitted:
        try:
            auth.renew(code)
        except auth.TokenError as exc:
            st.error(str(exc))
        else:
            st.session_state["token_ok_until"] = time.time() + RECHECK_SECONDS
            st.rerun()
    if st.button("Continue without a token (saved data only)"):
        st.session_state["token_gate_skipped"] = True
        st.rerun()
    st.caption("If the recorder is running it keeps the old token; stop and start it after renewing.")
    st.stop()
