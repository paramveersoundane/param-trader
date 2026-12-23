"""Get a new Dhan access token. You type the current TOTP code; everything else comes from .env.

Needs DHAN_CLIENT_ID and DHAN_PIN in .env (see .env.example).
Run from the project root:   python scripts/generate_token.py
Asks for a code only when the saved token has ended or ends within 5 minutes.
Options:  --force     ask for a code and replace the token even if the current one is still valid
          --no-check  skip the validity check after saving
After saving, restart the recorder if it is running (it reads the token when it starts). The
Streamlit apps pick the new token up by themselves.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import settings  # noqa: E402
from core import auth  # noqa: E402
from core.client import check_token  # noqa: E402

ATTEMPTS = 3


def main(argv=None, ask=input) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--force", action="store_true", help="replace the token even if it is still valid")
    parser.add_argument("--no-check", action="store_true", help="skip the validity check after saving")
    args = parser.parse_args(argv)

    try:
        settings.require_totp_credentials()
    except RuntimeError as exc:
        print(exc)
        return 1

    if not args.force and not auth.needs_new_token():
        print(f"The saved token is still valid until {auth.token_expiry():%Y-%m-%d %H:%M %Z}. "
              "Use --force to replace it.")
        return 0

    data = None
    for attempt in range(1, ATTEMPTS + 1):
        code = ask("Enter the current 6-digit TOTP code: ")
        try:
            data = auth.renew(code)
            break
        except auth.TokenError as exc:
            print(f"  {exc}")
            if attempt == ATTEMPTS:
                print("Giving up. Run the script again with a fresh code.")
                return 1
    token = data["accessToken"]
    expiry = auth.token_expiry()
    print(f"Token saved to .env: length {len(token)}, ends ...{token[-6:]}")
    print(f"Valid until: {expiry:%Y-%m-%d %H:%M %Z}" if expiry else f"Expires: {data.get('expiryTime', 'not given')}")
    print("Restart the recorder if it is running; Streamlit apps pick the token up on their own.")

    if args.no_check:
        return 0
    print("Checking the token with Dhan ...", end=" ", flush=True)
    try:
        check_token()  # raises on any non-200 reply, so no exception means Dhan accepted it
    except Exception as exc:  # noqa: BLE001
        print(f"FAILED ({type(exc).__name__}). Try scripts/test_connection.py.")
        return 1
    print("VALID")
    return 0


if __name__ == "__main__":
    sys.exit(main())
