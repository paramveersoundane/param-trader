"""Start and stop scripts/record_live.py from the live chart.

The recorder stays a separate process, so it keeps recording when Streamlit reruns or
restarts. The two sides talk through small files in data/live/:
  recorder_status.json  written by the recorder every few seconds (pid, heartbeat, detail)
  recorder.stop         written here; the recorder sees it, saves its candles and exits
Places no orders.
"""
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from config import settings, underlying

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "record_live.py"
LIVE_DIR = underlying.ACTIVE.live_dir
FRESH_SECONDS = 15        # a heartbeat older than this means the recorder is not running
CLOSE = "15:31"           # same cut-off as scripts/record_live.py

_lock = threading.Lock()
_child: subprocess.Popen | None = None


class Blocked(Exception):
    """A start or stop request that was refused; the text is shown on the page."""


class AlreadyRunning(Exception):
    """Another recorder process is alive; two would write the same files and double the feed."""


def _paths(live_dir: Path | None = None) -> tuple[Path, Path, Path]:
    base = live_dir or LIVE_DIR
    return base / "recorder_status.json", base / "recorder.stop", base / "recorder.log"


def _now() -> datetime:
    from core.live_recorder import IST
    return datetime.now(IST)


# ---------- recorder side ----------
class Heartbeat:
    """Used inside scripts/record_live.py: report status, and notice a stop request."""

    def __init__(self, live_dir: Path | None = None):
        self.status_file, self.stop_file, _ = _paths(live_dir)
        other = status(live_dir)
        if other["running"] and other.get("pid") != os.getpid():
            raise AlreadyRunning(
                f"Another recorder is already running (process {other.get('pid')}). "
                "Use Stop recording in the live chart first.")
        self.started = time.time()
        self.detail = "starting"
        self.ticks = 0
        self.stop_file.parent.mkdir(parents=True, exist_ok=True)
        self.stop_file.unlink(missing_ok=True)   # a stop request from an earlier run is stale
        self.beat()                              # claim the slot at once so a second start is refused

    def beat(self, running: bool = True, detail: str | None = None) -> None:
        if detail is not None:
            self.detail = detail
        data = {"pid": os.getpid(), "running": running, "started": self.started,
                "beat": time.time(), "detail": self.detail, "ticks": self.ticks}
        temp = self.status_file.with_suffix(".tmp")
        temp.write_text(json.dumps(data))
        try:
            temp.replace(self.status_file)
        except PermissionError:
            pass  # Windows: the page is reading it; the next beat retries

    def stop_requested(self) -> bool:
        return self.stop_file.exists()

    def finish(self, detail: str) -> None:
        self.beat(running=False, detail=detail)
        self.stop_file.unlink(missing_ok=True)


# ---------- chart server side ----------
def status(live_dir: Path | None = None) -> dict:
    status_file, stop_file, _ = _paths(live_dir)
    out = {"running": False, "detail": "Not recording.", "stopping": False}
    try:
        data = json.loads(status_file.read_text())
    except (OSError, ValueError):
        data = None
    if data:
        age = time.time() - float(data.get("beat", 0))
        if data.get("running") and age <= FRESH_SECONDS:
            out.update(running=True, pid=data.get("pid"), started=data.get("started"),
                       detail=data.get("detail", ""), ticks=data.get("ticks", 0),
                       stopping=stop_file.exists())
        elif data.get("running"):
            out["detail"] = "The recorder stopped without saying why. Check data/live/recorder.log."
        else:
            out["detail"] = data.get("detail") or out["detail"]
    if _child is not None and _child.poll() is not None and not out["running"] and not data:
        out["detail"] = f"The recorder exited at once (code {_child.returncode}). See data/live/recorder.log."
    return out


def _check_can_start() -> None:
    if not settings.DHAN_CLIENT_ID or not settings.DHAN_ACCESS_TOKEN:
        raise Blocked("Missing DHAN_CLIENT_ID or DHAN_ACCESS_TOKEN in .env.")
    from core.instrument_master import load_security_master
    if load_security_master() is None:
        raise Blocked("Fetch the instrument list from the Market Portal first.")
    if f"{_now():%H:%M}" >= CLOSE:
        raise Blocked("The market is closed. Start the recorder before 15:31.")


def start(live_dir: Path | None = None) -> dict:
    global _child
    with _lock:
        if status(live_dir)["running"] or (_child is not None and _child.poll() is None):
            raise Blocked("The recorder is already running.")
        _check_can_start()
        status_file, stop_file, log_file = _paths(live_dir)
        status_file.parent.mkdir(parents=True, exist_ok=True)
        stop_file.unlink(missing_ok=True)
        status_file.unlink(missing_ok=True)
        log = log_file.open("a")
        log.write(f"\n--- started {_now():%Y-%m-%d %H:%M:%S} ---\n")
        log.flush()
        kwargs = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" \
            else {"start_new_session": True}
        _child = subprocess.Popen(
            [sys.executable, "-u", str(SCRIPT)], cwd=ROOT, stdin=subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT, **kwargs)
        log.close()
    return status(live_dir)


def stop(live_dir: Path | None = None) -> dict:
    with _lock:
        current = status(live_dir)
        if not current["running"]:
            raise Blocked("The recorder is not running.")
        _, stop_file, _ = _paths(live_dir)
        stop_file.write_text(str(time.time()))
    return status(live_dir)
