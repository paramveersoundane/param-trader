"""Permanent log of paper trades in data/paper_trades.csv. Nothing here places orders."""
import csv
import threading
from datetime import datetime

from analysis.costs import round_trip_charges
from config import underlying
from core import live_recorder as rec

FIELDS = ["id", "date", "entry_time", "name", "expiry", "entry", "sl", "target", "test",
          "exit_time", "exit", "reason", "points", "charges_rs", "net_rs"]
_lock = threading.Lock()


def _path():
    return rec.LIVE_DIR.parent / "paper_trades.csv"


def load() -> list:
    path = _path()
    if not path.exists():
        return []
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def save(trade: dict, now=None) -> list:
    """Open a trade, or close the open one. Closed trades are never rewritten."""
    now = now or datetime.now(rec.IST)
    with _lock:
        rows = load()
        row = next((r for r in rows if r["id"] == str(trade["id"])), None)
        if row is None:
            if any(not r["exit"] for r in rows):
                raise ValueError("A paper trade is already open")
            row = {f: "" for f in FIELDS}
            row.update(id=str(int(trade["id"])), date=f"{now:%Y-%m-%d}",
                       entry_time=f"{now:%H:%M:%S}", name=str(trade["name"]),
                       expiry=str(trade["expiry"]), test=int(bool(trade.get("test"))),
                       **{k: float(trade[k]) for k in ("entry", "sl", "target")})
            rows.append(row)
        if trade.get("closed") and not row["exit"]:
            entry, out = float(row["entry"]), float(trade["out"])
            lot = underlying.ACTIVE.lot_size(row["expiry"])
            charges = round_trip_charges(entry, out, lot)
            row.update(exit_time=f"{now:%Y-%m-%d %H:%M:%S}", exit=out,
                       reason=str(trade["closed"]), points=round(out - entry, 2),
                       charges_rs=round(charges, 2),
                       net_rs=round((out - entry) * lot - charges, 2))
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        with temp.open("w", newline="") as handle:
            writer = csv.DictWriter(handle, FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        temp.replace(path)
        return rows
