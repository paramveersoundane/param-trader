"""Dhan API connection. Everything else in the project gets its client from here."""
from dhanhq import DhanContext, DhanLogin, dhanhq

from config import settings


def get_client() -> dhanhq:
    """Return an authenticated Dhan REST client."""
    settings.require_credentials()
    context = DhanContext(settings.DHAN_CLIENT_ID, settings.DHAN_ACCESS_TOKEN)
    return dhanhq(context)


def check_token():
    """Ask Dhan whether the access token is valid and the account is set up."""
    settings.require_credentials()
    login = DhanLogin(settings.DHAN_CLIENT_ID)
    return login.user_profile(settings.DHAN_ACCESS_TOKEN)


def is_ok(response) -> bool:
    """True if a Dhan response dict reports success."""
    return isinstance(response, dict) and response.get("status") == "success"
