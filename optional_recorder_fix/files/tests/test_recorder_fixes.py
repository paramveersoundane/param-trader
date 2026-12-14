from datetime import date, datetime, timedelta

import pandas as pd

from core.live_recorder import IST, CandleRecorder, load_day
from scripts import record_live


def at(text):
    return datetime.fromisoformat(f"2026-12-14 {text}").replace(tzinfo=IST)


def tick(recorder, clock, price=100, **extra):
    recorder.on_tick({"security_id": 7, "LTP": str(price), "LTT": clock, **extra}, at(clock))


def make(tmp_path):
    return CandleRecorder({7: ("CE_25000", 25000, "2026-12-15")}, tmp_path)


def test_records_until_1540(tmp_path):
    recorder = make(tmp_path)
    for clock in ("15:35:00", "15:39:30", "15:40:00"):
        tick(recorder, clock)
    recorder.flush()
    bars = load_day(tmp_path / "2026-12-14", "CE_25000")
    assert list(bars.index.strftime("%H:%M")) == ["15:35", "15:39"]


def test_first_candle_after_a_gap_is_partial(tmp_path):
    recorder = make(tmp_path)
    tick(recorder, "10:00:01")
    tick(recorder, "10:01:01")
    recorder.mark_gap()
    tick(recorder, "10:05:40")
    tick(recorder, "10:06:01")
    tick(recorder, "10:07:01")
    bars = load_day(tmp_path / "2026-12-14", "CE_25000")
    assert list(bars.partial) == [1, 1, 1, 0]


def test_stale_book_is_not_logged(tmp_path):
    recorder = make(tmp_path)
    level = dict(bid_price="99", ask_price="101", bid_quantity=1, ask_quantity=1)
    tick(recorder, "10:00:00", depth=[level] * 5)
    path = tmp_path / "2026-12-14" / "depth_log.csv"
    recorder.log_depth(at("10:05:00"))
    assert not path.exists()
    recorder.log_depth(at("10:00:05"))
    assert len(pd.read_csv(path)) == 1


def test_new_strikes_are_added_once(tmp_path):
    rows = [{"EXCH_ID": "NSE", "SEGMENT": "D", "SECURITY_ID": 1000 + i, "INSTRUMENT": "OPTIDX",
             "UNDERLYING_SYMBOL": "NIFTY", "SYMBOL_NAME": f"NIFTY-{strike}-{side}",
             "SM_EXPIRY_DATE": "2026-12-15", "STRIKE_PRICE": strike, "OPTION_TYPE": side}
            for i, (strike, side) in enumerate(
                (s, o) for s in range(24000, 26050, 50) for o in ("CE", "PE"))]
    options = record_live.nifty_options(pd.DataFrame(rows))
    recorder = CandleRecorder({13: ("NIFTY", "", "")}, tmp_path)
    expiry = date(2026, 12, 15)
    assert len(record_live.add_strikes(recorder, options, expiry, 25010)) == 42
    assert len(record_live.add_strikes(recorder, options, expiry, 25060)) == 2
    assert record_live.add_strikes(recorder, options, expiry, 25060) == []
