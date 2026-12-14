"""Record NIFTY, India VIX and nearby weekly options from Dhan's live feed. Places no orders.

Start before 09:15 IST and leave running; it stops at 15:41. If the feed thread
dies it is restarted, and the candles around the gap are marked partial.
"""
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dhanhq import DhanContext, MarketFeed

from config import settings
from core import instruments
from core.instrument_master import (InstrumentMasterError, _option_rows, load_security_master,
                                    option_expiries, resolve_option_contract,
                                    restore_india_vix)
from core.live_recorder import IST, CandleRecorder, in_session

STRIKES_EACH_SIDE = 10
NIFTY_ID = 13
QUIET_SECONDS = 30
STOP_AT = "15:41"


def nifty_options(master):
    """Only NIFTY option rows, so each lookup does not scan the whole master."""
    return master.loc[_option_rows(master, "NIFTY")[0].index]


def add_strikes(recorder, options, expiry, spot: float) -> list:
    """Register strikes around spot not yet recorded; return their subscriptions."""
    atm = round(spot / 50) * 50
    known = {name for name, _, _ in recorder.names.values()}
    extra = []
    for step in range(-STRIKES_EACH_SIDE, STRIKES_EACH_SIDE + 1):
        strike = atm + 50 * step
        for side in ("CE", "PE"):
            name = f"{side}_{strike:g}"
            if name in known:
                continue
            try:
                contract = resolve_option_contract(options, expiry, strike, side)
            except InstrumentMasterError as exc:
                print(f"Skipping {name}: {exc}")
                continue
            sid = int(contract.security_id)
            recorder.names[sid] = (name, strike, expiry.isoformat())
            extra.append((MarketFeed.NSE_FNO, str(sid), MarketFeed.Full))
    return extra


def main() -> None:
    settings.require_credentials()
    master = load_security_master()
    if master is None:
        sys.exit("Fetch the instrument list from the Market Portal first.")
    today = datetime.now(IST).date()
    expiry = min(e for e in option_expiries(master) if e >= today)
    options = nifty_options(master)
    recorder = CandleRecorder({NIFTY_ID: ("NIFTY", "", "")})
    wanted = [(MarketFeed.IDX, str(NIFTY_ID), MarketFeed.Ticker)]
    try:
        vix = restore_india_vix()
    except InstrumentMasterError as exc:
        vix = None
        print(f"India VIX: {exc}")
    if vix is None:
        print("India VIX will NOT be recorded. Fetch the instrument list in the portal.")
    else:
        recorder.names[int(vix.security_id)] = ("INDIA_VIX", "", "")
        wanted.append((MarketFeed.IDX, str(vix.security_id), MarketFeed.Ticker))

    last_data = time.monotonic()

    def on_message(feed, data):
        nonlocal last_data
        if isinstance(data, dict) and "LTP" in data:
            last_data = time.monotonic()
        recorder.on_tick(data)

    def on_error(feed, error):
        recorder.mark_gap()
        print(f"{datetime.now(IST):%H:%M:%S} feed error: {type(error).__name__}")

    def connect():
        client = MarketFeed(
            DhanContext(settings.DHAN_CLIENT_ID, settings.DHAN_ACCESS_TOKEN),
            list(wanted), "v2", on_message=on_message, on_error=on_error)
        return client, client.start()

    feed, thread = connect()
    atm, ticks, quiet, retry = None, 0, False, 5
    try:
        while f"{datetime.now(IST):%H:%M}" < STOP_AT:
            time.sleep(1)
            if not thread.is_alive():
                recorder.mark_gap()
                print(f"Feed stopped; reconnecting in {retry}s. "
                      "If this repeats, check the token in .env.")
                time.sleep(retry)
                retry = min(retry * 2, 60)
                feed, thread = connect()
                continue
            bar = recorder.bars.get(NIFTY_ID)
            if bar and round(bar["close"] / 50) * 50 != atm:
                atm = round(bar["close"] / 50) * 50
                extra = add_strikes(recorder, options, expiry, atm)
                if extra:
                    wanted.extend(extra)
                    feed.subscribe_symbols(extra)
                    print(f"Recording ATM {atm} +/-{STRIKES_EACH_SIDE}, expiry {expiry} "
                          f"({len(extra)} contracts added)")
            silent = in_session(datetime.now(IST)) and time.monotonic() - last_data > QUIET_SECONDS
            if silent and not quiet:
                recorder.mark_gap()
                print(f"{datetime.now(IST):%H:%M:%S} WARNING: no prices for {QUIET_SECONDS}s")
            elif not silent:
                retry = 5
            quiet = silent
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
