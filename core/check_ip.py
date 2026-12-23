"""Why does Dhan say DH-905 Invalid IP? Shows what Dhan has registered and what it sees.

Run from the project root:  python scripts/check_ip.py
Changes nothing and prints no secrets. If the status says orders are not allowed, the IP
Dhan detects is not one of the registered ones.
"""
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dhanhq import DhanLogin  # noqa: E402

from config import settings  # noqa: E402


def public_ip(url: str) -> str:
    try:
        with urllib.request.urlopen(url, timeout=6) as reply:
            return reply.read().decode().strip()
    except Exception as exc:  # noqa: BLE001 - e.g. no IPv4 route
        return f"unavailable ({type(exc).__name__})"


def main() -> int:
    settings.require_credentials()
    print("Dhan registered IPs and status (the 'detected' / match fields are what matters):")
    reply = DhanLogin(settings.DHAN_CLIENT_ID).get_ip(settings.DHAN_ACCESS_TOKEN)
    print(json.dumps(reply, indent=2))
    print("\nWhat the internet sees from this computer:")
    print("  IPv4 only :", public_ip("https://api.ipify.org"))
    print("  IPv6/any  :", public_ip("https://api64.ipify.org"))
    print("\nCompare with the registered list above. Dhan accepts IPv4 and IPv6, but only the "
          "address its own server detects counts.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
