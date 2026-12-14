"""Localhost-only server for the live chart. Serves market data, never credentials."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from core import live_view

PORT = 8765
PAGE = Path(__file__).with_name("live_chart.html")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.headers.get("Host") not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
            return self.send_error(403)
        url = urlparse(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            if url.path == "/":
                if not PAGE.exists():
                    return self.send_error(
                        500, "live_chart.html missing", "Apply the live chart patch again.")
                return self.reply(PAGE.read_bytes(), "text/html; charset=utf-8")
            if url.path == "/meta":
                data = live_view.contracts()
            elif url.path == "/data" and query.get("side") in ("CE", "PE"):
                data = live_view.payload(
                    query["side"], int(query["strike"]), query.get("expiry", ""),
                    3 if query.get("min") == "3" else 1, query.get("strategy", ""))
            else:
                return self.send_error(404)
            self.reply(json.dumps(data, default=float).encode(), "application/json")
        except Exception as exc:  # noqa: BLE001 - file may be mid-write; page retries
            self.send_error(500, type(exc).__name__)

    def reply(self, body: bytes, kind: str):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def start() -> str:
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{PORT}/"
