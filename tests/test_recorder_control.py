import json
import time

import pytest

from core import live_server, recorder_control as rc


def test_status_when_nothing_recorded(tmp_path):
    assert rc.status(tmp_path)["running"] is False


def test_fresh_heartbeat_means_running_and_old_one_does_not(tmp_path):
    beat = rc.Heartbeat(tmp_path)
    beat.ticks = 7
    beat.beat(detail="Recording ATM 26000")
    now = rc.status(tmp_path)
    assert now["running"] and now["ticks"] == 7 and now["detail"] == "Recording ATM 26000"
    data = json.loads((tmp_path / "recorder_status.json").read_text())
    data["beat"] -= rc.FRESH_SECONDS + 5
    (tmp_path / "recorder_status.json").write_text(json.dumps(data))
    old = rc.status(tmp_path)
    assert not old["running"] and "recorder.log" in old["detail"]


def test_finish_reports_the_reason(tmp_path):
    beat = rc.Heartbeat(tmp_path)
    beat.beat()
    beat.finish("Market closed. Candles saved.")
    out = rc.status(tmp_path)
    assert not out["running"] and out["detail"] == "Market closed. Candles saved."


def test_stop_writes_request_that_the_recorder_sees(tmp_path):
    beat = rc.Heartbeat(tmp_path)
    beat.beat()
    assert not beat.stop_requested()
    assert rc.stop(tmp_path)["stopping"] is True
    assert beat.stop_requested()
    beat.finish("Stopped")
    assert not beat.stop_requested()           # request cleared once handled


def test_stale_stop_request_is_ignored_by_a_new_run(tmp_path):
    (tmp_path / "recorder.stop").write_text("old")
    assert not rc.Heartbeat(tmp_path).stop_requested()


def test_stop_refused_when_not_running(tmp_path):
    with pytest.raises(rc.Blocked):
        rc.stop(tmp_path)


def test_start_refused_when_already_running(tmp_path):
    rc.Heartbeat(tmp_path).beat()
    with pytest.raises(rc.Blocked, match="already running"):
        rc.start(tmp_path)


@pytest.mark.parametrize("client,token,master,clock,text", [
    ("", "x", object(), "10:00", "DHAN_CLIENT_ID"),
    ("1", "x", None, "10:00", "instrument list"),
    ("1", "x", object(), "15:45", "market is closed"),
])
def test_start_refusals(tmp_path, monkeypatch, client, token, master, clock, text):
    from datetime import datetime
    from core import instrument_master
    monkeypatch.setattr(rc.settings, "DHAN_CLIENT_ID", client)
    monkeypatch.setattr(rc.settings, "DHAN_ACCESS_TOKEN", token)
    monkeypatch.setattr(instrument_master, "load_security_master", lambda: master)
    from core.live_recorder import IST
    h, m = map(int, clock.split(":"))
    monkeypatch.setattr(rc, "_now", lambda: datetime(2026, 12, 16, h, m, tzinfo=IST))
    monkeypatch.setattr(rc, "_child", None)
    with pytest.raises(rc.Blocked, match=text):
        rc.start(tmp_path)


def test_start_launches_the_script_once(tmp_path, monkeypatch):
    from datetime import datetime
    from core import instrument_master
    from core.live_recorder import IST
    launched = []

    class Fake:
        returncode = None
        def poll(self): return None

    monkeypatch.setattr(rc.settings, "DHAN_CLIENT_ID", "1")
    monkeypatch.setattr(rc.settings, "DHAN_ACCESS_TOKEN", "x")
    monkeypatch.setattr(instrument_master, "load_security_master", lambda: object())
    monkeypatch.setattr(rc, "_now", lambda: datetime(2026, 12, 16, 10, 0, tzinfo=IST))
    monkeypatch.setattr(rc, "_child", None)
    monkeypatch.setattr(rc.subprocess, "Popen", lambda cmd, **kw: launched.append((cmd, kw)) or Fake())
    rc.start(tmp_path)
    assert len(launched) == 1 and launched[0][0][-1].endswith("record_live.py")
    assert (tmp_path / "recorder.log").exists()
    with pytest.raises(rc.Blocked, match="already running"):   # second click while it boots
        rc.start(tmp_path)
    monkeypatch.setattr(rc, "_child", None)


def _post(url, body, token=True):
    import urllib.request, urllib.error
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Token"] = live_server.TOKEN
    request = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers)
    try:
        return json.load(urllib.request.urlopen(request))
    except urllib.error.HTTPError as exc:
        return exc.code


def test_server_recorder_endpoints(monkeypatch):
    import urllib.request
    calls = []
    monkeypatch.setattr(live_server.recorder_control, "status", lambda *a: {"running": False, "detail": "idle"})
    monkeypatch.setattr(live_server.recorder_control, "start", lambda *a: calls.append("start") or {"running": True})
    def refuse(*a):
        raise rc.Blocked("The recorder is not running.")
    monkeypatch.setattr(live_server.recorder_control, "stop", refuse)
    monkeypatch.setattr(live_server, "PORT", 8798)
    url = live_server.start()
    assert json.load(urllib.request.urlopen(url + "recorder"))["detail"] == "idle"
    assert _post(url + "recorder", {"action": "start"}) == {"running": True} and calls == ["start"]
    assert _post(url + "recorder", {"action": "stop"}) == {"blocked": "The recorder is not running."}
    assert _post(url + "recorder", {"action": "start"}, token=False) == 403     # no token, nothing starts
    assert _post(url + "recorder", {"action": "nope"}) == 400
    assert calls == ["start"]


def test_second_recorder_is_refused_while_one_is_alive(tmp_path, monkeypatch):
    first = rc.Heartbeat(tmp_path)
    first.beat()
    monkeypatch.setattr(rc.os, "getpid", lambda: first_pid + 1)   # pretend to be another process
    first_pid = json.loads((tmp_path / "recorder_status.json").read_text())["pid"]
    with pytest.raises(rc.AlreadyRunning, match="Stop recording"):
        rc.Heartbeat(tmp_path)


def _load_script():
    import importlib.util
    spec = importlib.util.spec_from_file_location("record_live_script", rc.SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_recorder_retries_after_http_429_and_then_reconnects(tmp_path, monkeypatch, capsys):
    from datetime import datetime
    from core import live_recorder
    script = _load_script()
    opened, errors = [], []

    class FakeThread:
        def __init__(self, alive): self.alive = alive
        def is_alive(self): return self.alive

    class FakeFeed:
        IDX, NSE_FNO, Ticker, Full = 0, 2, 15, 21

        def __init__(self, ctx, instruments, version, on_message=None, on_error=None):
            opened.append(instruments)
            self.fail = len(opened) <= 2
            self.on_error = on_error
        def start(self):
            if self.fail:
                self.on_error(self, RuntimeError("server rejected WebSocket connection: HTTP 429"))
            return FakeThread(alive=not self.fail)
        def close_connection(self): opened.append("closed")

    class Fixed(datetime):
        @classmethod
        def now(cls, tz=None): return datetime(2026, 12, 16, 10, 0, tzinfo=tz)

    monkeypatch.setattr(rc, "LIVE_DIR", tmp_path)
    monkeypatch.setattr(live_recorder, "LIVE_DIR", tmp_path)
    monkeypatch.setattr(script, "MarketFeed", FakeFeed)
    monkeypatch.setattr(script, "DhanContext", lambda *a: None)
    monkeypatch.setattr(script, "datetime", Fixed)
    monkeypatch.setattr(script.settings, "require_credentials", lambda: None)
    monkeypatch.setattr(script, "load_security_master", lambda: object())
    monkeypatch.setattr(script, "option_expiries", lambda master, name=None: [Fixed.now(live_recorder.IST).date()])
    monkeypatch.setattr(script, "restore_india_vix", lambda: None)
    monkeypatch.setattr(script, "RETRY_STEP", 0)
    monkeypatch.setattr(script, "RETRY_MAX", 0)
    seen = []
    real_sleep = time.sleep

    def fake_sleep(seconds):
        real_sleep(0.01)
        details = rc.status(tmp_path)
        seen.append(details["detail"])
        if len(opened) >= 3 and "Retrying" not in details["detail"] and (tmp_path / "recorder.stop").exists() is False:
            (tmp_path / "recorder.stop").write_text("x")      # stop once the third feed is up

    monkeypatch.setattr(script.time, "sleep", fake_sleep)
    script.main()
    feeds = [o for o in opened if o != "closed"]
    assert len(feeds) == 3 and opened[-1] == "closed"           # two refusals, then a working feed, closed on exit
    printed = capsys.readouterr().out
    assert "HTTP 429, Dhan says too many connections" in printed and "attempt 2" in printed
    assert rc.status(tmp_path)["detail"] == "Stopped from the chart. Candles saved."
