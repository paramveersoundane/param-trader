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


def test_page_gets_chart_mode_from_env(monkeypatch):
    monkeypatch.setattr(live_server.settings, "LIVECHART_CHARTS", "sync")
    page = live_server.page_bytes()
    assert b"'sync' === 'sync'" in page and b"__CHARTS__" not in page and b"__TOKEN__" not in page
    for value in ("", "independent", "other"):
        monkeypatch.setattr(live_server.settings, "LIVECHART_CHARTS", value)
        assert b"'independent' === 'sync'" in live_server.page_bytes()


def test_chart_mode_setting_is_normalised(monkeypatch):
    import importlib
    from config import settings
    monkeypatch.setenv("LIVECHART_CHARTS", " 'Sync' ")
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: None)
    try:
        assert importlib.reload(settings).LIVECHART_CHARTS == "sync"
    finally:
        monkeypatch.delenv("LIVECHART_CHARTS")
        importlib.reload(settings)


def test_dotenv_token_beats_stale_environment_variable(tmp_path, monkeypatch):
    import importlib
    from config import settings
    (tmp_path / ".env").write_text('DHAN_ACCESS_TOKEN="Bearer NEWTOKEN"\nDHAN_CLIENT_ID=111\n')
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "STALE")
    monkeypatch.setattr(settings, "ROOT", tmp_path)
    import dotenv
    real = dotenv.load_dotenv
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: real(tmp_path / ".env", override=k.get("override", False)))
    monkeypatch.setattr(settings.Path, "resolve", lambda self: tmp_path / "config" / "settings.py")
    try:
        mod = importlib.reload(settings)
        assert mod.DHAN_ACCESS_TOKEN == "NEWTOKEN" and mod.DHAN_CLIENT_ID == "111"
    finally:
        monkeypatch.undo()
        importlib.reload(settings)
