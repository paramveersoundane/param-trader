"""Record NIFTY spot and nearby weekly options from Dhan's live feed. Places no orders."""
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dhanhq import DhanContext, MarketFeed

from config import settings
from core.instrument_master import (load_security_master, option_expiries,
                                    resolve_option_contract, restore_india_vix)
from core.live_recorder import IST, CandleRecorder

STRIKES_EACH_SIDE = 10


def main() -> None:
    settings.require_credentials()
    master = load_security_master()
    if master is None:
        sys.exit("Fetch the instrument list from the Market Portal first.")
    today = datetime.now(IST).date()
    expiry = min(e for e in option_expiries(master) if e >= today)
    recorder = CandleRecorder({13: ("NIFTY", "", "")})
    subscribed = False
    instruments = [(MarketFeed.IDX, "13", MarketFeed.Ticker)]
    vix = restore_india_vix()
    if vix:
        recorder.names[int(vix.security_id)] = ("VIX", "", "")
        instruments.append((MarketFeed.IDX, str(vix.security_id), MarketFeed.Ticker))
    else:
        print("India VIX not found; fetch it from the Market Portal.")

    def on_message(feed, data):
        nonlocal subscribed
        recorder.on_tick(data)
        # Pick strikes from the first fresh spot tick.
        if not subscribed and 13 in recorder.bars:
            atm = round(recorder.bars[13]["close"] / 50) * 50
            extra = []
            for step in range(-STRIKES_EACH_SIDE, STRIKES_EACH_SIDE + 1):
                strike = atm + 50 * step
                for side in ("CE", "PE"):
                    contract = resolve_option_contract(master, expiry, strike, side)
                    sid = int(contract.security_id)
                    recorder.names[sid] = (f"{side}_{strike:g}", strike, expiry.isoformat())
                    extra.append((MarketFeed.NSE_FNO, str(sid), MarketFeed.Full))
            feed.subscribe_symbols(extra)
            subscribed = True
            print(f"Recording ATM {atm} +/-{STRIKES_EACH_SIDE}, expiry {expiry}")

    def on_error(feed, error):
        recorder.mark_gap()
        print(f"{datetime.now(IST):%H:%M:%S} feed error: {type(error).__name__}")

    feed = MarketFeed(
        DhanContext(settings.DHAN_CLIENT_ID, settings.DHAN_ACCESS_TOKEN),
        instruments,
        "v2", on_message=on_message, on_error=on_error)
    thread = feed.start()
    try:
        ticks = 0
        while thread.is_alive() and f"{datetime.now(IST):%H:%M}" < "15:31":
            time.sleep(1)
            recorder.snapshot()
            recorder.snapshot_depth()
            ticks += 1
            if ticks % 5 == 0:
                recorder.log_depth()
    except KeyboardInterrupt:
        pass
    finally:
        recorder.flush()
        print("Saved to data/live/")


if __name__ == "__main__":
    main()
