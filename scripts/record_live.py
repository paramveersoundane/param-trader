"""Record NIFTY spot and nearby weekly options from Dhan's live feed. Places no orders."""
import os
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
from core.recorder_control import Heartbeat

STRIKES_EACH_SIDE = 10


def main() -> None:
    beat = Heartbeat()  # lets the live chart show status and ask this script to stop
    try:
        settings.require_credentials()
    except RuntimeError as exc:
        beat.finish(str(exc))
        sys.exit(str(exc))
    master = load_security_master()
    if master is None:
        beat.finish("Fetch the instrument list from the Market Portal first.")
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
        beat.ticks += 1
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
            beat.beat(detail=f"Recording ATM {atm} +/-{STRIKES_EACH_SIDE}, expiry {expiry}")
            print(f"Recording ATM {atm} +/-{STRIKES_EACH_SIDE}, expiry {expiry}")

    def on_error(feed, error):
        recorder.mark_gap()
        print(f"{datetime.now(IST):%H:%M:%S} feed error: {type(error).__name__}")

    feed = MarketFeed(
        DhanContext(settings.DHAN_CLIENT_ID, settings.DHAN_ACCESS_TOKEN),
        instruments,
        "v2", on_message=on_message, on_error=on_error)
    thread = feed.start()
    reason = "Stopped."
    beat.beat(detail="Connecting to Dhan, waiting for the first NIFTY tick")
    try:
        ticks = 0
        while thread.is_alive() and f"{datetime.now(IST):%H:%M}" < "15:31":
            if beat.stop_requested():
                reason = "Stopped from the chart. Candles saved."
                break
            time.sleep(1)
            recorder.snapshot()
            recorder.snapshot_depth()
            ticks += 1
            if ticks % 5 == 0:
                recorder.log_depth()
                beat.beat()
        else:
            reason = ("Market closed. Candles saved." if thread.is_alive()
                      else "The Dhan feed stopped. Candles saved.")
    except KeyboardInterrupt:
        reason = "Stopped with Ctrl+C. Candles saved."
    finally:
        recorder.flush()
        beat.finish(reason)
        print("Saved to data/live/")


if __name__ == "__main__":
    main()
    # The Dhan feed thread can keep the process alive after we have saved and said "stopped".
    sys.stdout.flush()
    os._exit(0)
