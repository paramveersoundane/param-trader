"""Check whether the configured Dhan access token is valid.

Run from the project root with: python tests/test_token.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.client import check_token, is_ok  # noqa: E402


def main() -> int:
    print("Checking Dhan access token...", end=" ", flush=True)
    try:
        response = check_token()
    except Exception as exc:  # noqa: BLE001
        print("ERROR")
        print(f"Token check failed ({type(exc).__name__}). Check .env and network access.")
        return 1

    if is_ok(response):
        print("VALID")
        return 0

    print("INVALID or expired.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
