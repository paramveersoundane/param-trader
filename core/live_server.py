"""Localhost-only server for the live chart. Serves market data, never credentials."""
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from config import settings, underlying
from core import live_orders, live_view, paper_trades, recorder_control

PORT = underlying.ACTIVE.port
TOKEN = secrets.token_hex(16)  # only our own page can read it
PAGE = Path(__file__).with_name("live_chart.html")


def charts_mode() -> str:
    """'sync' when LIVECHART_CHARTS=sync in .env, otherwise 'independent'."""
    return "sync" if settings.LIVECHART_CHARTS == "sync" else "independent"


def page_flags() -> dict:
    """The .env speed switches the page needs. Read at startup (restart Streamlit to change)."""
    return {"rsi": settings.LIVECHART_RSI, "spotPane": settings.LIVECHART_SPOT_PANE,
            "spotIndicators": settings.LIVECHART_SPOT_INDICATORS, "slGuide": settings.LIVECHART_SL_GUIDE,
            "llmPrompt": settings.LIVECHART_LLM_PROMPT, "signals": settings.LIVECHART_SIGNALS,
            "paper": settings.LIVECHART_PAPER, "recorderBox": settings.LIVECHART_RECORDER_BOX,
            "pauseHidden": settings.LIVECHART_PAUSE_HIDDEN, "maxLots": settings.LIVE_MAX_LOTS,
            "pollMs": int(settings.LIVECHART_POLL_SECONDS * 1000),
            "realPollMs": int(settings.LIVECHART_REAL_POLL_SECONDS * 1000),
            "recorderPollMs": int(settings.LIVECHART_RECORDER_POLL_SECONDS * 1000)}


def page_bytes() -> bytes:
    html = PAGE.read_bytes()
    return (html.replace(b"__TOKEN__", TOKEN.encode()).replace(b"__CHARTS__", charts_mode().encode())
            .replace(b"__FLAGS__", json.dumps(page_flags()).encode()))


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.headers.get("Host") not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
            return self.send_error(403)
        url = urlparse(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            if url.path == "/":
                return self.reply(page_bytes(), "text/html; charset=utf-8")
            if url.path == "/ip":
                try:
                    data = live_orders.ip_status()
                except Exception as exc:  # noqa: BLE001 - show the real reason
                    data = {"error": str(exc)[:200]}
            elif url.path == "/real":
                data = live_orders.status()
            elif url.path == "/recorder":
                data = recorder_control.status()
            elif url.path == "/trades":
                data = paper_trades.load()
            elif url.path == "/meta":
                data = live_view.contracts()
            elif url.path == "/data" and query.get("side") in ("CE", "PE"):
                data = live_view.payload(
                    query["side"], int(query["strike"]), query.get("expiry", ""),
                    3 if query.get("min") == "3" else 1, query.get("strategy", ""),
                    held=query.get("held", ""), prompt=query.get("prompt") == "1")
            else:
                return self.send_error(404)
            self.reply(json.dumps(data, default=float).encode(), "application/json")
        except ConnectionError:
            pass  # the browser closed the request (refresh or tab closed)
        except Exception as exc:  # noqa: BLE001 - file may be mid-write; page retries
            print(f"Chart server error: {exc!r}")
            self.send_error(500, type(exc).__name__)

    def do_POST(self):
        # JSON content type forces a CORS preflight, so other web pages cannot post here.
        if (self.headers.get("Host") not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")
                or self.headers.get("Content-Type") != "application/json"
                or self.path not in ("/trades", "/real", "/real-cancel", "/ip", "/recorder")):
            return self.send_error(403)
        try:
            body = self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 4096))
            body = json.loads(body)
            if self.path != "/trades" and self.headers.get("X-Token") != TOKEN:
                return self.send_error(403)
            if self.path == "/trades":
                data = paper_trades.save(body)
            else:
                try:
                    if self.path == "/recorder":
                        action = body.get("action")
                        if action not in ("start", "stop"):
                            return self.send_error(400)
                        data = (recorder_control.start() if action == "start"
                                else recorder_control.stop())
                    elif self.path == "/ip":
                        data = {"message": live_orders.register_ip(str(body["ip"]))}
                    else:
                        data = (live_orders.place(body) if self.path == "/real"
                            else live_orders.cancel(str(body["order_id"])) or {})
                except (live_orders.Blocked, recorder_control.Blocked) as exc:
                    data = {"blocked": str(exc)}
            self.reply(json.dumps(data).encode(), "application/json")
        except Exception as exc:  # noqa: BLE001 - report to the page
            print(f"Chart server POST {self.path} failed: {exc!r}")
            if self.path != "/real":
                return self.send_error(400, type(exc).__name__)
            # An order is logged before it is sent, so no log row means nothing left this PC.
            logged = any(r["id"] == str(body.get("id")) for r in live_orders.log())
            text = (f"{type(exc).__name__}: {str(exc)[:160]}")
            data = ({"error": f"CHECK THE DHAN APP. {text}"} if logged
                    else {"blocked": text})
            self.reply(json.dumps(data).encode(), "application/json")

    def reply(self, body: bytes, kind: str):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle(self):
        try:
            super().handle()
        except ConnectionError:
            pass

    def log_message(self, *args):
        pass


def start() -> str:
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{PORT}/"
