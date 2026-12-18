"""Record spot and nearby weekly options (NIFTY, or SENSEX when LIVE_UNDERLYING=SENSEX) from
Dhan's live feed. Places no orders."""
import os
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dhanhq import DhanContext, MarketFeed

from config import settings, underlying
from core.instrument_master import (InstrumentMasterError, load_security_master, option_expiries,
                                    resolve_option_contract, restore_india_vix)
from core.live_recorder import IST, CandleRecorder
from core.recorder_control import AlreadyRunning, Heartbeat

STRIKES_EACH_SIDE = settings.RECORDER_STRIKES_EACH_SIDE   # .env RECORDER_STRIKES_EACH_SIDE
DEPTH_STRIKES = settings.RECORDER_DEPTH_STRIKES            # .env RECORDER_DEPTH_STRIKES
RETRY_STEP = 20     # seconds added per failed reconnect
RETRY_MAX = 120     # longest wait between reconnect attempts


def main() -> None:
    try:
        beat = Heartbeat()  # lets the live chart show status and ask this script to stop
    except AlreadyRunning as exc:
        sys.exit(str(exc))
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
    chosen_index = underlying.ACTIVE
    index_id = int(chosen_index.index_id)
    step = chosen_index.strike_step
    option_segment = getattr(MarketFeed, chosen_index.option_segment)
    upcoming = [e for e in option_expiries(master, chosen_index.name) if e >= today]
    if not upcoming:
        message = (f"No {chosen_index.name} expiry on or after {today} in the saved instrument list. "
                   "Fetch the instrument list in the Market Portal.")
        beat.finish(message)
        sys.exit(message)
    expiry = min(upcoming)
    recorder = CandleRecorder({index_id: (chosen_index.name, "", "")})
    subscribed = False
    chosen: list = []   # option strikes picked from the first spot tick; re-sent after a reconnect
    healthy = [f"Connected, waiting for the first {chosen_index.name} tick"]
    last_error = ""
    instruments = [(MarketFeed.IDX, str(index_id), MarketFeed.Ticker)]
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
        if not subscribed and index_id in recorder.bars:
            atm = round(recorder.bars[index_id]["close"] / step) * step
            extra = []
            for offset in range(-STRIKES_EACH_SIDE, STRIKES_EACH_SIDE + 1):
                strike = atm + step * offset
                for side in ("CE", "PE"):
                    try:
                        contract = resolve_option_contract(master, expiry, strike, side, chosen_index.name)
                    except InstrumentMasterError:
                        print(f"{side} {strike:g} is not listed for {expiry}; skipped.")
                        continue
                    sid = int(contract.security_id)
                    recorder.names[sid] = (f"{side}_{strike:g}", strike, expiry.isoformat())
                    # Full = prices + 5-level book + OI; Quote = prices and volume only (lighter).
                    packet = MarketFeed.Full if abs(offset) <= DEPTH_STRIKES else MarketFeed.Quote
                    extra.append((option_segment, str(sid), packet))
            feed.subscribe_symbols(extra)
            chosen.extend(extra)
            subscribed = True
            healthy[0] = f"Recording ATM {atm} +/-{STRIKES_EACH_SIDE}, expiry {expiry}"
            if DEPTH_STRIKES < STRIKES_EACH_SIDE:
                healthy[0] += f" (depth for +/-{DEPTH_STRIKES})"
            beat.beat(detail=healthy[0])
            print(f"Recording ATM {atm} +/-{STRIKES_EACH_SIDE}, expiry {expiry}")

    def on_error(feed, error):
        nonlocal last_error
        last_error = f"{type(error).__name__}: {error}"
        recorder.mark_gap()
        print(f"{datetime.now(IST):%H:%M:%S} feed error: {last_error}")

    context = DhanContext(settings.DHAN_CLIENT_ID, settings.DHAN_ACCESS_TOKEN)

    def open_feed():
        feed = MarketFeed(context, instruments + chosen, "v2",
                          on_message=on_message, on_error=on_error)
        return feed, feed.start()

    feed, thread = open_feed()
    reason = "Stopped."
    attempts, retry_at, ticks_at_connect = 0, 0.0, 0
    beat.beat(detail=f"Connecting to Dhan, waiting for the first {chosen_index.name} tick")
    try:
        loops = 0
        while f"{datetime.now(IST):%H:%M}" < "15:31":
            if beat.stop_requested():
                reason = "Stopped from the chart. Candles saved."
                break
            time.sleep(1)
            loops += 1
            if loops % settings.RECORDER_SNAPSHOT_SECONDS == 0:     # what the live chart reads
                recorder.snapshot()
                recorder.snapshot_depth()
            if thread is not None and not thread.is_alive():          # the feed thread died
                thread = None
                attempts += 1
                wait = min(RETRY_STEP * attempts, RETRY_MAX)
                retry_at = time.time() + wait
                why = ("HTTP 429, Dhan says too many connections or requests"
                       if "429" in last_error else last_error or "unknown error")
                beat.detail = f"Dhan feed lost ({why}). Retrying in {wait} s, attempt {attempts}."
                print(f"{datetime.now(IST):%H:%M:%S} {beat.detail}")
                beat.beat()
            if thread is None and time.time() >= retry_at:
                feed, thread = open_feed()
                ticks_at_connect = beat.ticks
                beat.beat(detail="Reconnecting to Dhan")
            elif thread is not None and attempts and beat.ticks > ticks_at_connect:
                attempts = 0                                           # ticks are flowing again
                beat.beat(detail=healthy[0])
            if settings.RECORDER_DEPTH_LOG and loops % settings.RECORDER_DEPTH_LOG_SECONDS == 0:
                recorder.log_depth()
            if loops % 5 == 0:
                beat.beat()
        else:
            reason = "Market closed. Candles saved."
    except KeyboardInterrupt:
        reason = "Stopped with Ctrl+C. Candles saved."
    finally:
        recorder.flush()
        try:
            feed.close_connection()   # tells Dhan we are gone, so the connection slot is freed at once
            time.sleep(0.5)
        except Exception:
            pass
        beat.finish(reason)
        print("Saved to data/live/")


if __name__ == "__main__":
    main()
    # The Dhan feed thread can keep the process alive after we have saved and said "stopped".
    sys.stdout.flush()
    os._exit(0)
