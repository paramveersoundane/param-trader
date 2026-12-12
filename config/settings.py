"""Central configuration. Secrets come from .env, never from code."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DHAN_CLIENT_ID = os.getenv("DHAN_CLIENT_ID", "").strip()
DHAN_ACCESS_TOKEN = os.getenv("DHAN_ACCESS_TOKEN", "").strip()

DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)

# Intraday history is requested in windows of this many calendar days.
# Kept conservative; raise it later if Dhan accepts longer ranges for your account.
INTRADAY_CHUNK_DAYS = 30


def require_credentials() -> None:
    """Raise a clear error if .env is missing or incomplete."""
    missing = [
        name
        for name, value in (
            ("DHAN_CLIENT_ID", DHAN_CLIENT_ID),
            ("DHAN_ACCESS_TOKEN", DHAN_ACCESS_TOKEN),
        )
        if not value
    ]
    if missing:
        raise RuntimeError(
            f"Missing in .env: {', '.join(missing)}. "
            "Copy .env.example to .env and fill it in."
        )
