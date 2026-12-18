"""SENSEX copy of the live chart: separate data, BSE contracts, rupee-based default stop."""
import json
import time
from datetime import date, datetime
from types import SimpleNamespace

import pandas as pd
import pytest

from analysis import costs
from config import underlying
from core import live_orders as lo
from core import live_recorder as rec
from core import live_view, paper_trades, recorder_control as rc
from core.instrument_master import option_expiries, resolve_option_contract

SENSEX, NIFTY = underlying.PROFILES["SENSEX"], underlying.PROFILES["NIFTY"]


@pytest.fixture
def sensex(monkeypatch, tmp_path):
    monkeypatch.setattr(underlying, "ACTIVE", SENSEX)
    monkeypatch.setattr(rec, "LIVE_DIR", tmp_path / "sensex" / "live")
    monkeypatch.setattr(rc, "LIVE_DIR", tmp_path / "sensex" / "live")
    return tmp_path


def test_defaults_are_650_rupees_for_one_lot_at_one_to_one_and_a_half():
    now = SENSEX.defaults("2026-12-17")
    assert now == {"sl": 32.5, "tgt": 48.75, "trail": 0}          # lot 20
    assert now["sl"] * 20 == 650 and now["tgt"] * 20 == 975
    later = SENSEX.defaults("2027-01-07")                          # lot 25 from the January 2027 expiry
    assert later == {"sl": 26.0, "tgt": 39.0, "trail": 0} and later["sl"] * 25 == 650
    assert NIFTY.defaults("2026-12-22") == {"sl": 10.0, "tgt": 15.0, "trail": 0}   # NIFTY unchanged


def test_lot_sizes_follow_the_expiry():
    assert [SENSEX.lot_size(d) for d in ("2026-12-31", "2027-01-01", "2027-02-04")] == [20, 25, 25]
    assert NIFTY.lot_size("2026-12-22") == 65


def test_sensex_keeps_its_files_apart_from_nifty():
    assert SENSEX.live_dir != NIFTY.live_dir and SENSEX.port != NIFTY.port
    assert SENSEX.live_dir.parent.name == "sensex"      # paper_trades.csv and live_orders.csv live beside it
    assert NIFTY.live_dir.name == "live" and NIFTY.live_dir.parent.name == "data"
    assert SENSEX.index_id == "51" and SENSEX.option_segment == "BSE_FNO"


def _master():
    def row(exchange, segment, sid, root, expiry, strike, side, lot):
        return dict(EXCH_ID=exchange, SEGMENT=segment, SECURITY_ID=sid, INSTRUMENT="OPTIDX",
                    UNDERLYING_SYMBOL=root, SYMBOL_NAME=root, DISPLAY_NAME=f"{root} {strike} {side}",
                    LOT_SIZE=lot, SM_EXPIRY_DATE=expiry, STRIKE_PRICE=strike, OPTION_TYPE=side)
    rows = [row("BSE", "D", "5000", "SENSEX", "2026-12-17", 82000, "CE", 20),
            row("BSE", "D", "5001", "SENSEX", "2026-12-24", 82000, "CE", 20),
            row("BSE", "D", "5002", "BANKEX", "2026-12-17", 82000, "CE", 30),
            row("NSE", "D", "5000", "NIFTY", "2026-12-22", 82000, "CE", 65)]   # same id, other exchange
    return pd.DataFrame(rows)


def test_sensex_contracts_come_from_bse_and_nifty_from_nse():
    master = _master()
    assert option_expiries(master, "SENSEX") == [date(2026, 12, 17), date(2026, 12, 24)]
    assert option_expiries(master, "NIFTY") == [date(2026, 12, 22)]
    item = resolve_option_contract(master, date(2026, 12, 17), 82000, "CE", "SENSEX")
    assert (item.security_id, item.exchange_segment) == ("5000", "BSE_FNO")
    other = resolve_option_contract(master, date(2026, 12, 22), 82000, "CE", "NIFTY")
    assert (other.security_id, other.exchange_segment) == ("5000", "NSE_FNO")


def _write_day(root, minutes=60):
    day = root / "sensex" / "live" / "2026-12-17"
    day.mkdir(parents=True)
    times = [t.isoformat() for t in pd.date_range("2026-12-17 09:15", periods=minutes, freq="1min", tz=rec.IST)]

    def save(name, base, strike="", expiry=""):
        close = [base + (i % 7) * 0.5 for i in range(minutes)]
        pd.DataFrame({"time": times, "open": close, "high": [c + 1 for c in close],
                      "low": [c - 1 for c in close], "close": close, "volume": 100,
                      "strike": strike, "expiry": expiry, "partial": 0}).to_csv(day / f"{name}.csv", index=False)

    save("SENSEX", 82040)
    save("VIX", 14)
    for strike in (81900, 82000, 82100):
        for side in ("CE", "PE"):
            save(f"{side}_{strike}", 300, strike, "2026-12-17")


def test_chart_data_uses_sensex_steps_lot_and_defaults(sensex):
    _write_day(sensex)
    meta = live_view.contracts()
    assert meta["atm"] == 82000 and meta["expiry"] == "2026-12-17"
    assert meta["strikes"] == [81900, 82000, 82100]
    assert meta["strategies"] == []                                    # bundled strategies are NIFTY-tuned
    assert meta["underlying"]["name"] == "SENSEX" and meta["underlying"]["lot"] == 20
    assert meta["underlying"]["defaults"] == {"sl": 32.5, "tgt": 48.75, "trail": 0}
    data = live_view.payload("CE", 82000, "2026-12-17", 1, "vwap_squeeze",
                             now=datetime(2026, 12, 17, 10, 15, tzinfo=rec.IST))
    assert [c["strike"] for c in data["chain"]] == [81800, 81900, 82000, 82100, 82200]
    assert data["markers"] == [] and data["error"] == "" and data["spot"] > 82000
    assert len(data["option"]["candles"]) == 60


def test_paper_trade_uses_the_sensex_lot_and_bse_charges(sensex):
    paper_trades.save(dict(id=1, name="CE_82000", expiry="2026-12-17", entry=100, sl=67.5, target=148.75))
    row = paper_trades.save(dict(id=1, closed="target", out=148.75))[0]
    charges = costs.round_trip_charges(100, 148.75, 20)
    assert float(row["net_rs"]) == round(48.75 * 20 - charges, 2)
    assert paper_trades._path() == sensex / "sensex" / "paper_trades.csv"


def test_bse_exchange_charge_is_used_for_sensex(sensex, monkeypatch):
    sensex_charges = costs.round_trip_charges(100, 150, 20)
    monkeypatch.setattr(underlying, "ACTIVE", NIFTY)
    assert costs.round_trip_charges(100, 150, 20) > sensex_charges      # NSE 0.03553% vs BSE 0.0325%


def test_real_orders_for_sensex_need_their_own_switch(monkeypatch):
    monkeypatch.setattr(underlying, "ACTIVE", SENSEX)
    monkeypatch.setenv("LIVE_ORDERS", "1")
    monkeypatch.delenv("LIVE_ORDERS_SENSEX", raising=False)
    assert lo.enabled() is False                                        # the NIFTY switch does not enable SENSEX
    monkeypatch.setenv("LIVE_ORDERS_SENSEX", "1")
    assert lo.enabled() is True


def test_sensex_order_goes_to_bse_fno_with_the_650_rupee_stop(sensex, monkeypatch):
    from tests.test_live_orders import Fake
    monkeypatch.setenv("LIVE_ORDERS_SENSEX", "1")
    monkeypatch.setattr(lo, "contract", lambda n, e: (SimpleNamespace(security_id="5000"), 20))
    monkeypatch.setattr(lo.live_view, "quote", lambda *a: {"live": True, "levels": [{"ask_price": "100"}]})
    fake = Fake()
    row = lo.place(dict(id=1, name="CE_82000", expiry="2026-12-17", limit=100, sl=32.5, target=48.75, trail=0),
                   fake, datetime(2026, 12, 17, 10, 0, tzinfo=rec.IST))
    sent = fake.sent[0]
    assert sent["exchange_segment"] == "BSE_FNO" and sent["quantity"] == 20
    assert (sent["price"], sent["stopLossPrice"], sent["targetPrice"]) == (100, 67.5, 148.75)
    assert row["status"] == "PENDING"


def test_recorder_subscribes_sensex_index_and_bse_strikes(sensex, monkeypatch):
    from core import live_recorder
    from core.instruments import Instrument
    script = __import__("importlib.util").util.spec_from_file_location("rl", rc.SCRIPT)
    import importlib.util
    module = importlib.util.module_from_spec(script)
    script.loader.exec_module(module)
    seen = {"instruments": None, "subscribed": None, "expiry_for": None}

    class Fixed(datetime):
        @classmethod
        def now(cls, tz=None): return datetime(2026, 12, 17, 10, 0, 5, tzinfo=tz)

    class FakeFeed:
        IDX, NSE_FNO, BSE_FNO, Ticker, Full = 0, 2, 8, 15, 21
        def __init__(self, ctx, instruments, version, on_message=None, on_error=None):
            seen["instruments"], self.on_message = instruments, on_message
        def start(self):
            self.on_message(self, {"security_id": 51, "LTP": 82040.0, "LTT": "10:00:05"})
            return SimpleNamespace(is_alive=lambda: True)
        def subscribe_symbols(self, extra): seen["subscribed"] = extra
        def close_connection(self): pass

    def fake_expiries(master, name=None):
        seen["expiry_for"] = name
        return [date(2026, 12, 17)]

    ids = iter(range(900000, 900100))
    monkeypatch.setattr(live_recorder, "datetime", Fixed)
    monkeypatch.setattr(module, "datetime", Fixed)
    monkeypatch.setattr(module, "MarketFeed", FakeFeed)
    monkeypatch.setattr(module, "DhanContext", lambda *a: None)
    monkeypatch.setattr(module.settings, "require_credentials", lambda: None)
    monkeypatch.setattr(module, "load_security_master", lambda: object())
    monkeypatch.setattr(module, "option_expiries", fake_expiries)
    monkeypatch.setattr(module, "restore_india_vix", lambda: Instrument("INDIA_VIX", "21", "IDX_I", "INDEX"))
    monkeypatch.setattr(module, "resolve_option_contract",
                        lambda master, expiry, strike, side, name: SimpleNamespace(security_id=str(next(ids))))
    real_sleep = time.sleep
    monkeypatch.setattr(module.time, "sleep",
                        lambda s: (real_sleep(0.01), (sensex / "sensex" / "live" / "recorder.stop").write_text("x")))
    module.main()
    assert seen["expiry_for"] == "SENSEX"
    assert seen["instruments"][0] == (0, "51", 15) and seen["instruments"][1] == (0, "21", 15)
    assert len(seen["subscribed"]) == 42 and {item[0] for item in seen["subscribed"]} == {8}
    assert json.loads((sensex / "sensex" / "live" / "recorder_status.json").read_text())["running"] is False
