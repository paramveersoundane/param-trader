"""Central configuration. Secrets come from .env, never from code."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
# override=True: the .env file wins over an old DHAN_* value left in the Windows/terminal
# environment, which would otherwise silently keep an expired token alive.
load_dotenv(ROOT / ".env", override=True)

DHAN_CLIENT_ID = os.getenv("DHAN_CLIENT_ID", "").strip().strip("'\"")
DHAN_ACCESS_TOKEN = os.getenv("DHAN_ACCESS_TOKEN", "").strip().strip("'\"")
if DHAN_ACCESS_TOKEN.lower().startswith("bearer "):
    DHAN_ACCESS_TOKEN = DHAN_ACCESS_TOKEN[7:].strip()

# Token generation (core/auth.py). The PIN stays in .env; the 6-digit TOTP code is never stored,
# it is typed when a new token is needed. The rest of the project keeps using DHAN_ACCESS_TOKEN.
DHAN_PIN = os.getenv("DHAN_PIN", "").strip().strip("'\"")

# Live chart: "sync" links the x-axis of the option, RSI and NIFTY panes (zoom and
# scroll together). Anything else, or unset, leaves each pane independent.
LIVECHART_CHARTS = os.getenv("LIVECHART_CHARTS", "").strip().strip("'\"").lower()


# ---------- speed switches (see .env.example for what each one does) ----------
def env_flag(name: str, default: bool) -> bool:
    """1/true/yes/on -> True, 0/false/no/off -> False, unset or anything else -> default."""
    raw = os.getenv(name, "").strip().strip("'\"").lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return default


def env_number(name: str, default: float, low: float, high: float) -> float:
    """A number from .env, clamped to [low, high]; unset or not a number -> default."""
    try:
        value = float(os.getenv(name, "").strip().strip("'\""))
    except ValueError:
        return default
    if value != value:          # "nan" would slip past every limit check
        return default
    return min(max(value, low), high)


# Live chart page and chart server.
LIVECHART_RSI = env_flag("LIVECHART_RSI", True)                  # RSI pane (+ its calculation)
LIVECHART_SPOT_PANE = env_flag("LIVECHART_SPOT_PANE", True)      # NIFTY/SENSEX candle pane
LIVECHART_SPOT_INDICATORS = env_flag("LIVECHART_SPOT_INDICATORS", False)  # EMA/Supertrend/Bollinger on it
LIVECHART_SL_GUIDE = env_flag("LIVECHART_SL_GUIDE", True)        # "Is my SL safe?" box
LIVECHART_LLM_PROMPT = env_flag("LIVECHART_LLM_PROMPT", False)   # "LLM prompt" box
LIVECHART_SIGNALS = env_flag("LIVECHART_SIGNALS", True)          # strategy list and BUY markers
LIVECHART_PAPER = env_flag("LIVECHART_PAPER", True)              # paper order box and paper tables
LIVECHART_RECORDER_BOX = env_flag("LIVECHART_RECORDER_BOX", True)  # Start/Stop recording box
LIVECHART_FILE_CACHE = env_flag("LIVECHART_FILE_CACHE", True)    # reuse unchanged CSV reads
LIVECHART_PAUSE_HIDDEN = env_flag("LIVECHART_PAUSE_HIDDEN", True)  # stop polling in a hidden tab
LIVECHART_HISTORY_DAYS = int(env_number("LIVECHART_HISTORY_DAYS", 7, 2, 7))  # day folders read per refresh
LIVECHART_POLL_SECONDS = env_number("LIVECHART_POLL_SECONDS", 1, 1, 10)      # chart refresh
LIVECHART_REAL_POLL_SECONDS = env_number("LIVECHART_REAL_POLL_SECONDS", 10, 5, 120)  # Dhan orders/positions
LIVECHART_RECORDER_POLL_SECONDS = env_number("LIVECHART_RECORDER_POLL_SECONDS", 5, 2, 60)

# Recorder (scripts/record_live.py).
RECORDER_STRIKES_EACH_SIDE = int(env_number("RECORDER_STRIKES_EACH_SIDE", 10, 2, 10))
RECORDER_DEPTH_STRIKES = int(env_number("RECORDER_DEPTH_STRIKES", 10, 0, 10))  # strikes each side with 5-level depth
RECORDER_SNAPSHOT_SECONDS = int(env_number("RECORDER_SNAPSHOT_SECONDS", 1, 1, 10))  # forming.json and depth.json
RECORDER_DEPTH_LOG = env_flag("RECORDER_DEPTH_LOG", True)        # depth_log.csv for later analysis
RECORDER_DEPTH_LOG_SECONDS = int(env_number("RECORDER_DEPTH_LOG_SECONDS", 5, 1, 60))

# REAL order limits (core/live_orders.py). Read at startup; an unset or unreadable value uses the default.
LIVE_MAX_LOTS = int(env_number("LIVE_MAX_LOTS", 1, 1, 50))                      # lots per REAL order
LIVE_MAX_ORDERS_PER_DAY = int(env_number("LIVE_MAX_ORDERS_PER_DAY", 10, 1, 100))  # REAL orders per day
LIVE_MAX_DAILY_LOSS = env_number("LIVE_MAX_DAILY_LOSS", 1500.0, 0, 1_000_000)   # Rs; 0 blocks every order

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


def require_totp_credentials() -> None:
    """Raise a clear error if what token generation needs is missing from .env."""
    missing = [
        name
        for name, value in (("DHAN_CLIENT_ID", DHAN_CLIENT_ID), ("DHAN_PIN", DHAN_PIN))
        if not value
    ]
    if missing:
        raise RuntimeError(
            f"Missing in .env: {', '.join(missing)}. "
            "Add them (see .env.example) to generate a token with TOTP."
        )
