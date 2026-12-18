"""Build 1-minute candles from Dhan live ticks and append them to data/live/<date>/."""
import csv
import json
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from config import settings, underlying

IST = ZoneInfo("Asia/Kolkata")
LIVE_DIR = underlying.ACTIVE.live_dir
DEPTH_FIELDS = ["time", "name", "expiry", "ltp", "atp", "oi", "total_buy", "total_sell",
                "bid", "ask", "bid_qty5", "ask_qty5"]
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
        self.depth = {}  # security_id -> latest 5-level book (Full packets only)

    def on_tick(self, data, now: datetime | None = None) -> None:
        if not isinstance(data, dict) or "LTP" not in data or "LTT" not in data:
            return
        now = now or datetime.now(IST)
        sid = int(data["security_id"])
        # The book changes without trades, so keep it even when the last trade is old.
        if sid in self.names and "depth" in data and "09:15" <= f"{now:%H:%M}" < "15:30":
            self.depth[sid] = dict(
                time=now.isoformat(), expiry=self.names[sid][2], ltp=float(data["LTP"]),
                atp=float(data.get("avg_price", 0)), oi=data.get("OI", 0),
                total_buy=data.get("total_buy_quantity", 0),
                total_sell=data.get("total_sell_quantity", 0), levels=data["depth"])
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

    def snapshot_depth(self) -> None:
        """Save the latest books for the chart page."""
        if not self.depth:
            return
        out = {self.names[s][0]: d for s, d in list(self.depth.items())}
        folder = self._folder(max(datetime.fromisoformat(d["time"]) for d in out.values()))
        temp = folder / "depth.tmp"
        temp.write_text(json.dumps(out))
        try:
            temp.replace(folder / "depth.json")
        except PermissionError:
            pass  # Windows: retried on the next snapshot

    def log_depth(self) -> None:
        """Append one summary row per book; depth history cannot be fetched later."""
        now = datetime.now(IST)
        if not self.depth or not "09:15" <= f"{now:%H:%M}" < "15:30":
            return
        path = self._folder(now) / "depth_log.csv"
        new = not path.exists()
        with path.open("a", newline="") as handle:
            writer = csv.DictWriter(handle, DEPTH_FIELDS)
            if new:
                writer.writeheader()
            for sid, book in list(self.depth.items()):
                levels = book["levels"]
                writer.writerow({
                    **{k: book[k] for k in ("expiry", "ltp", "atp", "oi", "total_buy", "total_sell")},
                    "time": now.isoformat(timespec="seconds"), "name": self.names[sid][0],
                    "bid": levels[0]["bid_price"], "ask": levels[0]["ask_price"],
                    "bid_qty5": sum(x["bid_quantity"] for x in levels),
                    "ask_qty5": sum(x["ask_quantity"] for x in levels)})

    def flush(self) -> None:
        for sid, bar in self.bars.items():
            if datetime.now(IST) < bar["time"] + timedelta(minutes=1):
                bar["partial"] = 1
            self._write(sid, bar)
        self.bars.clear()


def read_shared(read):
    """Windows refuses a read while the file is being swapped in, so try again briefly."""
    for attempt in range(20):
        try:
            return read()
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


_day_cache: dict = {}


def _day_base(path: Path) -> pd.DataFrame:
    """One day's CSV, parsed, sorted and de-duplicated. Reused while the file is unchanged."""
    def read() -> pd.DataFrame:
        stamp = path.stat()
        key = (stamp.st_mtime_ns, stamp.st_size)
        hit = _day_cache.get(path) if settings.LIVECHART_FILE_CACHE else None
        if hit and hit[0] == key:
            return hit[1].copy()
        frame = pd.read_csv(path)
        frame["time"] = pd.to_datetime(frame["time"], utc=True).dt.tz_convert(IST)
        frame = frame.sort_values(["time", "partial"], kind="stable").drop_duplicates("time")
        if settings.LIVECHART_FILE_CACHE:
            if len(_day_cache) > 800:      # days x instruments is a few hundred; never grow without limit
                _day_cache.clear()
            _day_cache[path] = (key, frame)
        return frame.copy()
    return read_shared(read)


def load_day(folder: Path, name: str, forming: bool = False) -> pd.DataFrame:
    """One instrument's recorded candles; a complete row beats a partial duplicate."""
    path = folder / f"{name}.csv"
    if path.exists():
        frame = _day_base(path)
    else:
        frame = pd.DataFrame(columns=FIELDS)
        frame["time"] = pd.to_datetime(frame["time"], utc=True).dt.tz_convert(IST)
    live = folder / "forming.json"
    if forming and live.exists():
        row = json.loads(read_shared(live.read_text)).get(name)
        if row:
            extra = pd.DataFrame([row])
            extra["time"] = pd.to_datetime(extra["time"], utc=True).dt.tz_convert(IST)
            frame = pd.concat([frame, extra])
            frame = frame.sort_values(["time", "partial"], kind="stable").drop_duplicates("time")
    return frame.set_index("time")


def rolling_atm(folder: Path, side: str) -> pd.DataFrame:
    """ATM series in the same columns as the rolling-option cache, for backtests."""
    spot = load_day(folder, underlying.ACTIVE.name)["close"]
    step = underlying.ACTIVE.strike_step
    atm = ((spot / step + 0.5) // 1) * step
    parts = []
    for strike in atm.unique():
        option = load_day(folder, f"{side}_{strike:g}")
        times = atm.index[atm == strike].intersection(option.index)
        parts.append(option.loc[times].assign(spot=spot.loc[times]))
    columns = ["open", "high", "low", "close", "volume", "spot", "strike"]
    if not parts:
        return pd.DataFrame(columns=columns)
    return pd.concat(parts).sort_index()[columns]
