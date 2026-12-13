"""Build 1-minute candles from Dhan live ticks and append them to data/live/<date>/."""
import csv
import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from config import settings

IST = ZoneInfo("Asia/Kolkata")
LIVE_DIR = settings.DATA_DIR / "live"
FIELDS = ["time", "open", "high", "low", "close", "volume", "strike", "expiry", "partial"]


def tick_time(ltt: str, now: datetime) -> datetime | None:
    """Turn Dhan's HH:MM:SS trade time into IST; None for stale snapshot ticks."""
    t = datetime.strptime(ltt, "%H:%M:%S").time()
    base = datetime.combine(now.date(), t, IST)
    # Accept either IST-based or UTC-based encoding of the exchange time.
    for candidate in (base, base + timedelta(hours=5, minutes=30)):
        if abs((now - candidate).total_seconds()) <= 120:
            return candidate
    return None


class CandleRecorder:
    def __init__(self, names: dict, root: Path = LIVE_DIR):
        self.names = names  # security_id -> (name, strike, expiry)
        self.root = root
        self.bars = {}  # security_id -> forming candle
        self.volume = {}  # security_id -> last cumulative day volume
        self.joined = set()  # ids whose current minute was seen from its start

    def on_tick(self, data, now: datetime | None = None) -> None:
        if not isinstance(data, dict) or "LTP" not in data or "LTT" not in data:
            return
        now = now or datetime.now(IST)
        sid = int(data["security_id"])
        when = tick_time(data["LTT"], now)
        if sid not in self.names or when is None:
            return
        if not "09:15" <= f"{when:%H:%M}" < "15:30":
            return
        minute = when.replace(second=0, microsecond=0)
        price = float(data["LTP"])
        total = data.get("volume")
        traded = 0
        if total is not None:
            traded = max(total - self.volume.get(sid, total), 0)
            self.volume[sid] = total
        bar = self.bars.get(sid)
        if bar and minute < bar["time"]:
            return
        if bar is None or minute > bar["time"]:
            if bar:
                self._write(sid, bar)
                self.joined.add(sid)
            _, strike, expiry = self.names[sid]
            bar = self.bars[sid] = dict(
                time=minute, open=price, high=price, low=price, close=price,
                volume=0, strike=strike, expiry=expiry,
                partial=int(sid not in self.joined))
        bar["high"] = max(bar["high"], price)
        bar["low"] = min(bar["low"], price)
        bar["close"] = price
        bar["volume"] += traded

    def mark_gap(self) -> None:
        """After a disconnect, flag forming and next candles as incomplete."""
        self.joined.clear()
        for bar in self.bars.values():
            bar["partial"] = 1

    def _folder(self, when: datetime) -> Path:
        folder = self.root / f"{when:%Y-%m-%d}"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _write(self, sid: int, bar: dict) -> None:
        path = self._folder(bar["time"]) / f"{self.names[sid][0]}.csv"
        new = not path.exists()
        with path.open("a", newline="") as handle:
            writer = csv.DictWriter(handle, FIELDS)
            if new:
                writer.writeheader()
            writer.writerow({**bar, "time": bar["time"].isoformat()})

    def snapshot(self) -> None:
        """Save the forming candles so the chart page can show them."""
        if not self.bars:
            return
        out = {self.names[s][0]: {**b, "time": b["time"].isoformat()}
               for s, b in list(self.bars.items())}
        folder = self._folder(max(b["time"] for b in self.bars.values()))
        temp = folder / "forming.tmp"
        temp.write_text(json.dumps(out))
        try:
            temp.replace(folder / "forming.json")
        except PermissionError:
            pass  # Windows: the chart is reading it; the next snapshot retries

    def flush(self) -> None:
        for sid, bar in self.bars.items():
            if datetime.now(IST) < bar["time"] + timedelta(minutes=1):
                bar["partial"] = 1
            self._write(sid, bar)
        self.bars.clear()


def load_day(folder: Path, name: str, forming: bool = False) -> pd.DataFrame:
    """One instrument's recorded candles; a complete row beats a partial duplicate."""
    path = folder / f"{name}.csv"
    frame = pd.read_csv(path) if path.exists() else pd.DataFrame(columns=FIELDS)
    live = folder / "forming.json"
    if forming and live.exists():
        row = json.loads(live.read_text()).get(name)
        if row:
            frame = pd.concat([frame, pd.DataFrame([row])])
    frame["time"] = pd.to_datetime(frame["time"], utc=True).dt.tz_convert(IST)
    frame = frame.sort_values(["time", "partial"], kind="stable")
    return frame.drop_duplicates("time").set_index("time")


def rolling_atm(folder: Path, side: str) -> pd.DataFrame:
    """ATM series in the same columns as the rolling-option cache, for backtests."""
    spot = load_day(folder, "NIFTY")["close"]
    atm = ((spot / 50 + 0.5) // 1) * 50
    parts = []
    for strike in atm.unique():
        option = load_day(folder, f"{side}_{strike:g}")
        times = atm.index[atm == strike].intersection(option.index)
        parts.append(option.loc[times].assign(spot=spot.loc[times]))
    columns = ["open", "high", "low", "close", "volume", "spot", "strike"]
    if not parts:
        return pd.DataFrame(columns=columns)
    return pd.concat(parts).sort_index()[columns]
