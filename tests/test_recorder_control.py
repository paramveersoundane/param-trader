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
