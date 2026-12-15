import json
from datetime import datetime, timedelta

from core import live_recorder as rec
from core import live_view


def test_depth_and_payload(tmp_path, monkeypatch):
    monkeypatch.setattr(rec, "LIVE_DIR", tmp_path)
    recorder = rec.CandleRecorder(
        {13: ("NIFTY", "", ""), 7: ("CE_25000", 25000, "2026-12-15"),
         8: ("PE_25000", 25000, "2026-12-15")}, tmp_path)
    start = datetime(2026, 12, 14, 9, 15, tzinfo=rec.IST)
    level = dict(bid_price="99.95", ask_price="100.05", bid_quantity=75, ask_quantity=150,
                 bid_orders=1, ask_orders=2)
    for minute in range(10):
        now = start + timedelta(minutes=minute, seconds=1)
        for sid, price in ((13, 25000), (7, 100 + minute), (8, 90)):
            data = {"security_id": sid, "LTP": str(price), "LTT": f"{now:%H:%M:%S}",
                    "volume": 100 * minute}
            if sid != 13:
                data["depth"] = [level] * 5
            recorder.on_tick(data, now)
        recorder.snapshot()
    recorder.snapshot_depth()
    out = live_view.payload("CE", 25000, "2026-12-15", 3, "", now=now)
    assert len(out["option"]["candles"]) == 4
    assert out["option"]["vwap"] and len(out["chain"]) == 5
    assert out["quote"]["levels"][0]["bid_price"] == "99.95"
    assert live_view.payload("CE", 25000, "2026-12-22", 3, "", now=now)["option"]["candles"] == []
    json.dumps(out, default=float)


def test_unrecorded_strike_has_no_signal_error(tmp_path, monkeypatch):
    monkeypatch.setattr(rec, "LIVE_DIR", tmp_path)
    for name in live_view.available_strategies():
        out = live_view.payload("CE", 24850, "2026-12-15", 1, name)
        assert out["error"] == "" and out["option"]["candles"] == []


def test_read_is_retried_while_file_is_locked():
    tries = []

    def locked_twice():
        tries.append(1)
        if len(tries) < 3:
            raise PermissionError
        return "ok"

    assert rec.read_shared(locked_twice) == "ok"


def test_payload_has_atr(tmp_path, monkeypatch):
    test_depth_and_payload(tmp_path, monkeypatch)
    out = live_view.payload("CE", 25000, "2026-12-15", 1, "", now=datetime(2026, 12, 14, 9, 25, tzinfo=rec.IST))
    assert "atr" in out["option"]  # None until 14 candles exist
