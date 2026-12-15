import json
import urllib.request

from core import live_orders, live_server


def test_order_error_is_shown_not_hidden(monkeypatch):
    def broken(body):
        raise KeyError("lot")

    monkeypatch.setattr(live_orders, "place", broken)
    monkeypatch.setattr(live_orders, "log", lambda: [])
    monkeypatch.setattr(live_server, "PORT", 8799)
    url = live_server.start()
    request = urllib.request.Request(
        url + "real", data=b'{"id": 1}',
        headers={"Content-Type": "application/json", "X-Token": live_server.TOKEN})
    assert "KeyError" in json.load(urllib.request.urlopen(request))["blocked"]
