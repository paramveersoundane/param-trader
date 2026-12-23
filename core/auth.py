"""Create a Dhan access token from the client id and PIN (in .env) plus a TOTP code typed by you.

Same call as:
    curl --request POST \
      --url 'https://auth.dhan.co/app/generateAccessToken?dhanClientId=...&pin=...&totp=...'

The 6-digit TOTP code lives for about 30 seconds, so it is never stored: whoever asks for a
token (scripts/generate_token.py or the Streamlit token screen) asks you for the current code.
The token's expiry is saved in data/token_state.json so the app knows when to ask again.

The PIN and the code travel in the URL, so nothing here prints the URL, and a failed request is
reported by type only (the requests library puts the full URL in its messages).
"""
import base64
import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from dotenv import dotenv_values, set_key

from config import settings

AUTH_URL = "https://auth.dhan.co/app/generateAccessToken"
IST = timezone(timedelta(hours=5, minutes=30))
RENEW_MARGIN = timedelta(minutes=5)   # ask for a new token this long before the old one ends


class TokenError(RuntimeError):
    """Token generation failed. The message never contains the PIN, the code or the token."""


# ---------- asking Dhan ----------
def clean_totp(raw) -> str:
    code = re.sub(r"\s+", "", str(raw or ""))
    if not re.fullmatch(r"\d{6}", code):
        raise TokenError("The TOTP code is 6 digits, from your authenticator app.")
    return code


def _reason(data) -> str:
    """The error text from a Dhan reply (never the token field)."""
    if isinstance(data, dict):
        for key in ("message", "errorMessage", "error", "errorCode", "status"):
            if data.get(key):
                return str(data[key])[:200]
    return "no readable reason in the reply"


def generate_access_token(totp, post=None) -> dict:
    """Ask Dhan for a new access token with this TOTP code. Returns the reply dict."""
    post = post or requests.post
    try:
        settings.require_totp_credentials()
    except RuntimeError as exc:
        raise TokenError(str(exc)) from None
    params = {"dhanClientId": settings.DHAN_CLIENT_ID, "pin": settings.DHAN_PIN, "totp": clean_totp(totp)}
    try:
        response = post(AUTH_URL, params=params, headers={"Accept": "application/json"}, timeout=20)
    except requests.RequestException as exc:
        raise TokenError(f"Could not reach Dhan ({type(exc).__name__}). Check the network.") from None
    try:
        data = response.json()
    except ValueError:
        data = None
    token = data.get("accessToken") if isinstance(data, dict) else None
    if not response.ok or not token:
        raise TokenError(
            f"Dhan refused the request (HTTP {response.status_code}): {_reason(data)}. "
            "A TOTP code lasts about 30 seconds: use the newest one.")
    return data


# ---------- expiry timestamp ----------
def state_path() -> Path:
    return settings.DATA_DIR / "token_state.json"


def _fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()[:16]


def _jwt_expiry(token: str):
    try:
        body = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        return datetime.fromtimestamp(float(claims["exp"]), tz=timezone.utc).astimezone(IST)
    except Exception:  # noqa: BLE001 - not a readable JWT
        return None


def _parse_time(text):
    """An ISO time from Dhan's reply; a time without a zone is taken as IST."""
    try:
        when = datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=IST)


def token_expiry(token: str | None = None):
    """When this token ends (aware datetime) or None if unknown.

    Uses the saved timestamp if it belongs to this very token, else the expiry inside the token.
    """
    token = settings.DHAN_ACCESS_TOKEN if token is None else token
    if not token:
        return None
    try:
        state = json.loads(state_path().read_text())
        if state.get("fingerprint") == _fingerprint(token):
            when = _parse_time(state.get("expiry"))
            if when:
                return when
    except (OSError, ValueError, AttributeError):
        pass
    return _jwt_expiry(token)


# ---------- saving and checking ----------
def save_token(data: dict, env_path: Path | None = None) -> Path:
    """Write the token into .env (other lines kept) and this process; save its expiry timestamp."""
    token = data["accessToken"]
    path = Path(env_path) if env_path else settings.ROOT / ".env"
    if not path.exists():
        path.touch()
    set_key(str(path), "DHAN_ACCESS_TOKEN", token, quote_mode="never")
    os.environ["DHAN_ACCESS_TOKEN"] = token
    settings.DHAN_ACCESS_TOKEN = token
    expiry = _jwt_expiry(token) or _parse_time(data.get("expiryTime"))
    state = {"fingerprint": _fingerprint(token), "expiry": expiry.isoformat() if expiry else None,
             "saved_at": datetime.now(IST).isoformat(timespec="seconds")}
    state_path().parent.mkdir(parents=True, exist_ok=True)
    state_path().write_text(json.dumps(state))
    return path


def renew(totp, post=None, env_path: Path | None = None) -> dict:
    """Get a new token with this code and save it. Returns Dhan's reply dict."""
    data = generate_access_token(totp, post=post)
    save_token(data, env_path=env_path)
    return data


def refresh_from_env(env_path: Path | None = None) -> None:
    """Pick up a token that another process (the other app, a script) saved into .env meanwhile."""
    path = Path(env_path) if env_path else settings.ROOT / ".env"
    try:
        fresh = (dotenv_values(path).get("DHAN_ACCESS_TOKEN") or "").strip().strip("'\"")
    except OSError:
        return
    if fresh.lower().startswith("bearer "):
        fresh = fresh[7:].strip()
    if fresh and fresh != settings.DHAN_ACCESS_TOKEN:
        os.environ["DHAN_ACCESS_TOKEN"] = fresh
        settings.DHAN_ACCESS_TOKEN = fresh


def _accepted_by_dhan() -> bool:
    from core.client import check_token   # imported here: pulls in dhanhq
    try:
        check_token()                     # raises on any non-200 reply
        return True
    except Exception:  # noqa: BLE001
        return False


def needs_new_token(now: datetime | None = None, verify=_accepted_by_dhan) -> bool:
    """True when there is no token, it has ended (or ends within 5 minutes), or Dhan rejects it."""
    refresh_from_env()
    if not settings.DHAN_ACCESS_TOKEN:
        return True
    expiry = token_expiry()
    if expiry is not None:
        return (now or datetime.now(IST)) >= expiry - RENEW_MARGIN
    return not verify()   # expiry unknown (a token pasted by hand): ask Dhan once
