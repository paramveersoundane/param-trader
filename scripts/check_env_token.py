"""Show which Dhan token this project really uses, without printing the secret.

Run from the project root:  python scripts/check_env_token.py
"""
import base64
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import dotenv_values  # noqa: E402

from config import settings  # noqa: E402


def fingerprint(token: str) -> str:
    return f"length {len(token)}, ends ...{token[-6:]}" if token else "EMPTY"


def expiry(token: str) -> str:
    try:
        body = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        end = datetime.fromtimestamp(claims["exp"], tz=timezone.utc).astimezone()
        state = "EXPIRED" if end < datetime.now().astimezone() else "still valid"
        return f"{end:%Y-%m-%d %H:%M %Z} ({state}); token's client id: {claims.get('dhanClientId', '?')}"
    except Exception:  # noqa: BLE001 - not a readable JWT
        return "cannot read expiry (not a standard token)"


def main() -> int:
    env_file = dotenv_values(settings.ROOT / ".env")
    print(f".env file : {settings.ROOT / '.env'} (exists: {(settings.ROOT / '.env').exists()})")
    file_token = (env_file.get("DHAN_ACCESS_TOKEN") or "").strip()
    print(f"In .env   : {fingerprint(file_token)}")
    print(f"Used now  : {fingerprint(settings.DHAN_ACCESS_TOKEN)}")
    print(f"Expiry    : {expiry(settings.DHAN_ACCESS_TOKEN)}")
    print(f"Client id : in .env {env_file.get('DHAN_CLIENT_ID')!r}, used {settings.DHAN_CLIENT_ID!r}")
    if file_token and file_token != settings.DHAN_ACCESS_TOKEN:
        print("WARNING: the token in use differs from .env (quotes, 'Bearer ' or spaces were stripped).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
