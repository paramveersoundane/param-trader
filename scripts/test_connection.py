"""Step 1 check: can we reach Dhan with our credentials? Read-only, places no orders.

Run from the project root:  python scripts/test_connection.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import settings  # noqa: E402
from core.client import check_token, get_client, is_ok  # noqa: E402

SECRET_KEYS = {"accesstoken", "access_token", "token", "secret", "app_secret"}


def redact(obj):
    """Hide secret-looking fields before printing anything."""
    if isinstance(obj, dict):
        return {
            k: ("***" if str(k).lower() in SECRET_KEYS else redact(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    return obj


def main() -> int:
    print("1) Credentials in .env ...", end=" ")
    try:
        settings.require_credentials()
    except RuntimeError as exc:
        print("FAIL\n  ", exc)
        return 1
    print("OK")

    print("2) Token / account profile ...", end=" ")
    try:
        profile = check_token()
        print("done")
        print("  ", redact(profile))
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL\n   {exc}")
        return 1

    print("3) Fund limits (read-only call) ...", end=" ")
    try:
        funds = get_client().get_fund_limits()
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL\n   {exc}")
        return 1
    if is_ok(funds):
        print("OK")
        print("  ", redact(funds.get("data")))
        print("\nConnected. Ready for step 2 (historical data).")
        return 0
    print("FAIL")
    print("  ", redact(funds))
    print("   Common causes: expired token, wrong client id, or API access not enabled.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
