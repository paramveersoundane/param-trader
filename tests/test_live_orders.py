from datetime import datetime
from types import SimpleNamespace

import pytest

from core import live_orders as lo
from core import live_recorder as rec

NOW = datetime(2026, 12, 14, 10, 0, tzinfo=rec.IST)
BODY = dict(id=1, name="CE_25900", expiry="2026-12-15", limit=100, sl=10, target=15, trail=0)


class Fake:
    def __init__(self):
        self.sent, self.positions, self.orders, self.fail = [], [], [], False
        self.fills = []

    def get_trade_book(self):
        return {"status": "success", "data": self.fills}

    def get_super_order_list(self):
        return {"status": "success", "data": self.orders}

    def get_positions(self):
        return {"status": "success", "data": self.positions}

    def place_super_order(self, **kwargs):
        self.sent.append(kwargs)
        if self.fail:
            raise TimeoutError
        return {"status": "success", "data": {"orderId": "9", "orderStatus": "PENDING"}}


@pytest.fixture
def fake(tmp_path, monkeypatch):
    monkeypatch.setattr(rec, "LIVE_DIR", tmp_path / "live")
    monkeypatch.setenv("LIVE_ORDERS", "1")
    monkeypatch.setattr(lo, "contract", lambda n, e: (SimpleNamespace(security_id="7"), 65))
    monkeypatch.setattr(lo.live_view, "quote",
                        lambda *a: {"live": True, "levels": [{"ask_price": "100"}]})
    return Fake()


def test_sends_one_lot_super_order(fake):
    row = lo.place(BODY, fake, NOW)
    sent = fake.sent[0]
    assert row["status"] == "PENDING" and sent["quantity"] == 65
    assert (sent["price"], sent["stopLossPrice"], sent["targetPrice"]) == (100, 90, 115)
    with pytest.raises(lo.Blocked):
        lo.place(BODY, fake, NOW)  # same click twice


@pytest.mark.parametrize("change", ["off", "late", "price", "open", "loss", "wide"])
def test_blocks(fake, monkeypatch, change):
    body, now = dict(BODY), NOW
    if change == "off":
        monkeypatch.delenv("LIVE_ORDERS")
    if change == "late":
        now = NOW.replace(hour=15, minute=5)
    if change == "price":
        body["limit"] = 120
    if change == "open":
        fake.positions = [{"netQty": 65, "exchangeSegment": "NSE_FNO"}]
    if change == "loss":
        fake.positions = [{"netQty": 0, "realizedProfit": -900}]
    if change == "wide":
        body["sl"] = 25
    with pytest.raises(lo.Blocked):
        lo.place(body, fake, now)
    assert not fake.sent


def test_lost_reply_counts_and_is_not_retried(fake, monkeypatch):
    monkeypatch.setattr(lo, "MAX_ORDERS_PER_DAY", 2)
    fake.fail = True
    assert lo.place(BODY, fake, NOW)["status"] == "UNKNOWN"
    lo.place({**BODY, "id": 2}, fake, NOW)
    with pytest.raises(lo.Blocked):
        lo.place({**BODY, "id": 3}, fake, NOW)
    assert len(fake.sent) == 2


@pytest.mark.parametrize("ids,lots,extra", [
    ("SECURITY_ID", "LOT_SIZE", {"EXCH_ID": "NSE", "SEGMENT": "D"}),
    ("SEM_SMST_SECURITY_ID", "SEM_LOT_UNITS", {"SEM_EXM_EXCH_ID": "NSE", "SEGMENT": "D"}),
])
def test_lot_size_from_either_list_format(monkeypatch, ids, lots, extra):
    import pandas as pd

    from core import instrument_master as im

    row = {ids: 7, lots: 65.0, "INSTRUMENT": "OPTIDX", "UNDERLYING_SYMBOL": "NIFTY",
           "SM_EXPIRY_DATE": "2026-12-15", "STRIKE_PRICE": 25850.0, "OPTION_TYPE": "CE", **extra}
    if "SEM_EXM_EXCH_ID" in extra:
        row["SEM_EXM_EXCH_ID"] = "NSE_FNO"
    monkeypatch.setattr(im, "load_security_master", lambda: pd.DataFrame([row]))
    item, lot = lo.contract("CE_25850", "2026-12-15")
    assert (str(item.security_id), lot) == ("7", 65)


def test_failed_order_does_not_use_up_the_day(fake, monkeypatch):
    monkeypatch.setattr(fake, "place_super_order", lambda **k: {"status": "failure", "remarks": "x"})
    for n in (1, 2, 3):
        assert lo.place({**BODY, "id": n}, fake, NOW)["status"] == "FAILED"


def test_register_ip_only_when_blocked(monkeypatch):
    calls = []

    class Login:
        allowed = False

        def get_ip(self, token):
            return {"detectedIP": "1.2.3.4", "primaryIP": None, "ordersAllowed": self.allowed}

        def set_ip(self, *args):
            calls.append(args)
            return {"status": "SUCCESS", "message": "saved"}

    assert lo.register_ip("1.2.3.4", Login(), "t") == "saved" and calls == [("t", "1.2.3.4", "PRIMARY")]
    Login.allowed = True
    with pytest.raises(lo.Blocked):
        lo.register_ip("1.2.3.4", Login(), "t")


def test_ip_check_uses_real_settings_and_sdk(monkeypatch):
    import requests

    reply = requests.Response()
    reply.status_code = 200
    reply._content = (b'{"primaryIP":"::1","secondaryIP":"NA","detectedIP":"::1",'
                      b'"ordersAllowed":true,"modifyDatePrimary":"2026-12-20"}')
    seen = {}

    def fake_get(self, url, **kwargs):
        seen.update(url=url, **kwargs["headers"])
        return reply

    monkeypatch.setattr(requests.Session, "get", fake_get)
    monkeypatch.setattr(lo.settings, "DHAN_CLIENT_ID", "1")
    monkeypatch.setattr(lo.settings, "DHAN_ACCESS_TOKEN", "t")
    assert lo.ip_status()["ordersAllowed"] is True
    assert seen["url"].endswith("/ip/getIP") and seen["access-token"] == "t"


def test_waiting_limit_may_be_far_below_but_not_above(fake):
    for bad in (101, 40):
        with pytest.raises(lo.Blocked):
            lo.place({**BODY, "limit": bad, "waiting": True}, fake, NOW)
    lo.place({**BODY, "limit": 80, "waiting": True}, fake, NOW)
    assert (fake.sent[0]["price"], fake.sent[0]["stopLossPrice"]) == (80, 70)


def _fill(order, side, price, qty=65):
    return dict(orderId=order, securityId="7", exchangeSegment="NSE_FNO", transactionType=side,
                tradedQuantity=qty, tradedPrice=price, exchangeTime=f"2026-12-14 10:0{order}:00")


def test_net_pnl_is_after_charges(fake):
    closed, charges = lo.day_pnl([_fill("1", "BUY", 100), _fill("2", "SELL", 115, 30),
                                  _fill("2", "SELL", 115, 35)])
    assert sum(r["qty"] for r in closed) == 65
    assert sum(r["gross"] for r in closed) == 975
    assert charges == pytest.approx(lo.round_trip_charges(100, 115, 65), abs=0.02)
    assert sum(r["net"] for r in closed) == pytest.approx(975 - charges, abs=0.02)


def test_charges_count_towards_daily_loss(fake):
    fake.positions = [{"netQty": 0, "realizedProfit": -740}]
    lo.place({**BODY, "id": 5}, fake, NOW)  # 740 + about 700 fits under 1500
    fake.sent.clear()
    fake.fills = [_fill(str(n), "BUY" if n % 2 else "SELL", 100) for n in range(1, 5)]
    with pytest.raises(lo.Blocked):
        lo.place({**BODY, "id": 6}, fake, NOW)
    assert not fake.sent


# ---------- limits come from .env (config/settings.py) ----------
def test_limits_default_to_the_old_fixed_values():
    from config import settings
    assert (lo.MAX_LOTS, lo.MAX_ORDERS_PER_DAY, lo.MAX_DAILY_LOSS) == (1, 10, 1500.0)
    assert (settings.LIVE_MAX_LOTS, settings.LIVE_MAX_ORDERS_PER_DAY, settings.LIVE_MAX_DAILY_LOSS) == (1, 10, 1500.0)


def test_env_example_shows_the_defaults():
    from dotenv import dotenv_values

    from config import settings
    shown = dotenv_values(settings.ROOT / ".env.example")
    assert (shown["LIVE_MAX_LOTS"], shown["LIVE_MAX_ORDERS_PER_DAY"], shown["LIVE_MAX_DAILY_LOSS"]) == ("1", "10", "1500")


@pytest.mark.parametrize("raw,expected", [("3", 3), ("999", 50), ("0", 1), ("abc", 1), ("", 1), ("nan", 1), ("2.9", 2)])
def test_lots_value_is_read_safely(monkeypatch, raw, expected):
    from config import settings
    monkeypatch.setenv("LIVE_MAX_LOTS", raw)
    assert int(settings.env_number("LIVE_MAX_LOTS", 1, 1, 50)) == expected


@pytest.mark.parametrize("raw,expected", [("2500", 2500.0), ("nan", 1500.0), ("-5", 0.0), ("junk", 1500.0)])
def test_loss_value_is_read_safely(monkeypatch, raw, expected):
    from config import settings
    monkeypatch.setenv("LIVE_MAX_DAILY_LOSS", raw)
    assert settings.env_number("LIVE_MAX_DAILY_LOSS", 1500.0, 0, 1_000_000) == expected


def test_more_lots_means_more_quantity(fake, monkeypatch):
    monkeypatch.setattr(lo, "MAX_LOTS", 3)
    monkeypatch.setattr(lo, "MAX_DAILY_LOSS", 5000.0)
    lo.place(BODY, fake, NOW)
    assert fake.sent[0]["quantity"] == 195


def test_three_lots_hit_the_default_loss_limit(fake, monkeypatch):
    monkeypatch.setattr(lo, "MAX_LOTS", 3)          # planned loss 10 x 195 + charges is over Rs 1500
    with pytest.raises(lo.Blocked, match="daily loss limit"):
        lo.place(BODY, fake, NOW)
    assert not fake.sent


def test_a_lower_loss_limit_blocks(fake, monkeypatch):
    monkeypatch.setattr(lo, "MAX_DAILY_LOSS", 500.0)
    with pytest.raises(lo.Blocked, match="Rs 500"):
        lo.place(BODY, fake, NOW)
    assert not fake.sent


def test_page_shows_the_lot_limit(monkeypatch):
    import json

    from config import settings
    from core import live_server
    monkeypatch.setattr(settings, "LIVE_MAX_LOTS", 4)
    html = live_server.page_bytes().decode()
    assert json.loads(html.split("JSON.parse('")[1].split("')")[0])["maxLots"] == 4
    assert 'id="realLots"' in html and "FLAGS.maxLots" in html
