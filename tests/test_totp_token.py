"""Token generation with a TOTP code typed at runtime: no network, no real credentials."""
import json
from datetime import datetime, timedelta

import pytest
import requests

from config import settings
from core import auth

IST = auth.IST


class FakeResponse:
    def __init__(self, status=200, body=None, bad_json=False):
        self.status_code, self._body, self._bad = status, body, bad_json
        self.ok = status < 400

    def json(self):
        if self._bad:
            raise ValueError("no json")
        return self._body


def make_jwt(exp: datetime) -> str:
    import base64

    def b64(obj):
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")

    return f"{b64({'alg': 'HS256'})}.{b64({'exp': int(exp.timestamp()), 'dhanClientId': '1'})}.sig"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DHAN_CLIENT_ID", "1111111111")
    monkeypatch.setattr(settings, "DHAN_PIN", "123456")
    monkeypatch.setattr(settings, "DHAN_ACCESS_TOKEN", "")
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(settings, "ROOT", tmp_path)
    monkeypatch.delenv("DHAN_ACCESS_TOKEN", raising=False)
    (tmp_path / ".env").write_text("# my notes\nDHAN_CLIENT_ID=1111111111\nDHAN_PIN=123456\nLIVE_ORDERS=1\n")


# ---------- the request ----------
@pytest.mark.parametrize("raw,ok", [("190544", True), (" 190 544 ", True), (190544, True),
                                     ("19054", False), ("1905444", False), ("abcdef", False), ("", False), (None, False)])
def test_code_must_be_six_digits(raw, ok):
    if ok:
        assert auth.clean_totp(raw) == "190544"
    else:
        with pytest.raises(auth.TokenError, match="6 digits"):
            auth.clean_totp(raw)


def test_request_matches_the_curl_and_returns_token():
    seen = {}

    def post(url, params, headers, timeout):
        seen.update(url=url, params=params, headers=headers)
        return FakeResponse(200, {"accessToken": "tok.en.value", "expiryTime": "2026-12-20T10:00:00"})

    data = auth.generate_access_token("190544", post=post)
    assert data["accessToken"] == "tok.en.value"
    assert seen["url"] == "https://auth.dhan.co/app/generateAccessToken"
    assert seen["params"] == {"dhanClientId": "1111111111", "pin": "123456", "totp": "190544"}
    assert seen["headers"]["Accept"] == "application/json"


def test_missing_env_values_are_named(monkeypatch):
    monkeypatch.setattr(settings, "DHAN_PIN", "")
    with pytest.raises(auth.TokenError, match="DHAN_PIN"):
        auth.generate_access_token("190544", post=lambda *a, **k: pytest.fail("must not call Dhan"))


@pytest.mark.parametrize("resp", [
    FakeResponse(401, {"message": "Invalid TOTP"}),
    FakeResponse(200, {"status": "error"}),
    FakeResponse(500, bad_json=True),
])
def test_refusal_gives_reason_without_secrets(resp):
    with pytest.raises(auth.TokenError) as err:
        auth.generate_access_token("190544", post=lambda *a, **k: resp)
    text = str(err.value)
    assert "123456" not in text and "190544" not in text and "HTTP" in text and "30 seconds" in text


def test_network_error_does_not_leak_url():
    def post(*a, **k):
        raise requests.ConnectionError("failed for https://auth.dhan.co/...?pin=123456&totp=190544")

    with pytest.raises(auth.TokenError) as err:
        auth.generate_access_token("190544", post=post)
    assert "123456" not in str(err.value) and "190544" not in str(err.value) and "ConnectionError" in str(err.value)


# ---------- saving, and the expiry timestamp ----------
def test_renew_saves_token_keeps_env_lines_and_writes_timestamp(tmp_path):
    exp = datetime.now(IST) + timedelta(hours=24)
    token = make_jwt(exp)
    auth.renew("190544", post=lambda *a, **k: FakeResponse(200, {"accessToken": token, "expiryTime": "x"}))
    lines = (tmp_path / ".env").read_text().splitlines()
    assert f"DHAN_ACCESS_TOKEN={token}" in lines and "# my notes" in lines and "LIVE_ORDERS=1" in lines
    assert settings.DHAN_ACCESS_TOKEN == token
    state = json.loads(auth.state_path().read_text())
    assert datetime.fromisoformat(state["expiry"]) == datetime.fromtimestamp(int(exp.timestamp()), tz=IST)
    assert "190544" not in auth.state_path().read_text() and token not in auth.state_path().read_text()


def test_saved_timestamp_used_when_token_is_not_a_jwt(tmp_path):
    auth.save_token({"accessToken": "plain-token", "expiryTime": "2026-12-20T09:30:00"})
    assert auth.token_expiry() == datetime(2026, 12, 20, 9, 30, tzinfo=IST)   # no zone means IST


def test_timestamp_of_another_token_is_ignored():
    auth.save_token({"accessToken": "plain-token", "expiryTime": "2026-12-20T09:30:00"})
    settings.DHAN_ACCESS_TOKEN = "token-pasted-by-hand"
    assert auth.token_expiry() is None


# ---------- when to ask ----------
NOW = datetime(2026, 12, 19, 8, 0, tzinfo=IST)


def _set(expiry):
    auth.save_token({"accessToken": "plain-token", "expiryTime": expiry.isoformat()})


def test_no_token_means_ask():
    assert auth.needs_new_token(NOW, verify=lambda: pytest.fail("no token: nothing to verify")) is True


def test_valid_token_is_not_asked_again_and_dhan_is_not_called():
    _set(NOW + timedelta(hours=3))
    assert auth.needs_new_token(NOW, verify=lambda: pytest.fail("expiry is known")) is False


@pytest.mark.parametrize("delta", [timedelta(minutes=4), timedelta(0), -timedelta(hours=2)])
def test_ended_or_ending_within_five_minutes_means_ask(delta):
    _set(NOW + delta)
    assert auth.needs_new_token(NOW) is True


def test_unknown_expiry_asks_dhan_once():
    settings.DHAN_ACCESS_TOKEN = "token-pasted-by-hand"
    assert auth.needs_new_token(NOW, verify=lambda: True) is False
    assert auth.needs_new_token(NOW, verify=lambda: False) is True


def test_token_saved_by_another_process_is_picked_up(tmp_path):
    fresh = make_jwt(datetime.now(IST) + timedelta(hours=20))
    settings.DHAN_ACCESS_TOKEN = make_jwt(datetime.now(IST) - timedelta(hours=1))
    (tmp_path / ".env").write_text(f"DHAN_ACCESS_TOKEN={fresh}\n")
    assert auth.needs_new_token(verify=lambda: pytest.fail("fresh token has a readable expiry")) is False
    assert settings.DHAN_ACCESS_TOKEN == fresh


# ---------- the script ----------
def test_script_skips_asking_when_token_is_valid(capsys):
    from scripts import generate_token as gt

    _set(datetime.now(IST) + timedelta(hours=5))
    assert gt.main([], ask=lambda *_: pytest.fail("must not ask")) == 0
    assert "still valid" in capsys.readouterr().out


def test_script_asks_retries_and_saves(monkeypatch, capsys):
    from scripts import generate_token as gt

    answers = iter(["12", "190544", "654321"])
    replies = iter([FakeResponse(401, {"message": "Invalid TOTP"}),
                    FakeResponse(200, {"accessToken": "new.token.abc123", "expiryTime": "2030-01-01T00:00:00"})])
    monkeypatch.setattr(auth.requests, "post", lambda *a, **k: next(replies))
    monkeypatch.setattr(gt, "check_token", lambda: {"ok": 1})
    assert gt.main(["--force"], ask=lambda *_: next(answers)) == 0
    out = capsys.readouterr().out
    assert "6 digits" in out and "Invalid TOTP" in out and "abc123" in out and "VALID" in out
    assert "new.token.abc123" not in out


def test_script_gives_up_after_three_bad_codes(monkeypatch):
    from scripts import generate_token as gt

    monkeypatch.setattr(auth, "generate_access_token", lambda *a, **k: (_ for _ in ()).throw(auth.TokenError("no")))
    assert gt.main(["--force"], ask=lambda *_: "000000") == 1


# ---------- the Streamlit screen ----------
def test_streamlit_screen_asks_then_continues(monkeypatch):
    from streamlit.testing.v1 import AppTest

    state = {"needs": True, "got": None}
    monkeypatch.setattr(auth, "needs_new_token", lambda *a, **k: state["needs"])
    monkeypatch.setattr(auth, "token_expiry", lambda *a, **k: None)

    def fake_renew(code, **kw):
        if code != "190544":
            raise auth.TokenError("bad code")
        state["got"], state["needs"] = code, False

    monkeypatch.setattr(auth, "renew", fake_renew)

    def script():
        import streamlit as st

        from app.token_gate import require_valid_token
        require_valid_token()
        st.write("PAGE SHOWN")

    at = AppTest.from_function(script).run()
    assert at.title[0].value.startswith("Dhan access token")
    assert "PAGE SHOWN" not in [m.value for m in at.markdown]
    at.text_input[0].set_value("111111")
    at.button[0].click().run()
    assert at.error and "bad code" in at.error[0].value
    at.text_input[0].set_value("190544")
    at.button[0].click().run()
    assert state["got"] == "190544" and "PAGE SHOWN" in [m.value for m in at.markdown]
