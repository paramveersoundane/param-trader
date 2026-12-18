"""NIFTY opening-range + VWAP pullback scalper on 1-MINUTE candles, 09:15 to 11:30 IST.
Paper trades by default. Set TIMEFRAME_MIN = 5 below to go back to 5-minute candles.

    python scripts/paper_scalper.py --check   # test token, data and contracts; trades nothing
    python scripts/paper_scalper.py           # run the morning session

Log: data/paper_trades_YYYY-MM-DD.csv. Restarting on the same day resumes from that file.
Run only ONE copy at a time.
"""
import argparse
import csv
import json
import sys
import time
from datetime import datetime, timedelta, time as clock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analysis.costs import round_trip_charges
from analysis.indicators import ema, vwap
from config import settings, underlying
from core import instrument_master as im
from core import instruments, live_orders
from core.client import get_client, is_ok
from core.live_recorder import IST
from core.market_data import fetch_intraday

# ---------------------------------------------------------------- settings
DRY_RUN = True              # False sends REAL orders through core/live_orders.py

TIMEFRAME_MIN = 1           # candle size in minutes: 1 or 5
OR_MINUTES = 15             # opening range 09:15-09:30, whatever the candle size
QTY = 65                    # 1 lot
STOP_POINTS = 10.0
TARGET_POINTS = 15.0
TRAIL_TRIGGER = 10.0        # at entry + this ...
TRAIL_LOCK = 1.0            # ... the stop moves to entry + this
MAX_TRADES = 3
MAX_CONSECUTIVE_LOSSES = 2  # a loss = exit below the entry premium (charges not counted)
MAX_SPREAD = 1.0
MIN_PREMIUM = 60.0
PULLBACK_BUFFER = 10.0      # spot points around the opening-range edge
MIN_BODY = 0.5              # confirmation candle: body / (high - low)

OR_LOCK = clock(9, 30, 2)
ENTRY_FROM, ENTRY_TO = clock(9, 30, 5), clock(11, 15)
SQUARE_OFF, SHUTDOWN = clock(11, 28), clock(11, 30)
QUOTE_EVERY = 2.0
CANDLE = timedelta(minutes=TIMEFRAME_MIN)
SIGNAL_MAX_AGE = 20 if TIMEFRAME_MIN == 1 else 60   # seconds after candle close; older = not traded
RETRY_EVERY = 2             # seconds between tries while the finished candle is not there yet
HISTORY_DAYS = 3 if TIMEFRAME_MIN == 1 else 7        # earlier days fetched so EMA 20 is warm
LOG_FIELDS = ["time", "event", "symbol", "price", "stop", "target", "spot", "points",
              "charges_rs", "net_rs", "net_bidask_rs", "details"]


# ---------------------------------------------------------------- log
class Log:
    """Every event goes to the console and to the dated CSV."""

    def __init__(self, path: Path, now):
        self.path, self.now = path, now

    def __call__(self, event: str, details="", **values):
        row = {f: "" for f in LOG_FIELDS}
        row.update(values, event=event, time=f"{self.now():%Y-%m-%d %H:%M:%S}",
                   details=json.dumps(details) if isinstance(details, dict) else details)
        print(f"{row['time'][11:]} {event:<14}",
              " ".join(f"{k}={row[k]}" for k in LOG_FIELDS[2:] if row[k] != ""), flush=True)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            new = not self.path.exists()
            with self.path.open("a", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, LOG_FIELDS)
                if new:
                    writer.writeheader()
                writer.writerow(row)
        except OSError as exc:  # e.g. the file is open in Excel
            print(f"WARNING: could not write {self.path.name} ({exc}). Close it!", flush=True)

    def rows(self) -> list:
        if not self.path.exists():
            return []
        with self.path.open(newline="", encoding="utf-8") as handle:
            return list(csv.DictReader(handle))


# ---------------------------------------------------------------- strategy
class OrbEngine:
    """Feed closed bars (TIMEFRAME_MIN minutes each) in order. Returns 'CE' or 'PE' on an entry signal.

    A bar is a dict: open, high, low, close, ema7, ema20, fut_close, vwap.
    Sequence: breakout candle -> pullback candle -> the very next candle confirms.
    """

    def __init__(self, or_high: float, or_low: float, log):
        self.high, self.low, self.log = or_high, or_low, log
        self.reset()

    def reset(self):
        self.side = None       # direction of a live breakout
        self.pullback = None   # the previous bar, if it was a pullback

    def on_bar(self, bar: dict) -> str | None:
        close = bar["close"]
        # A close back inside the opening range cancels the breakout.
        if ((self.side == "CE" and close < self.high)
                or (self.side == "PE" and close > self.low)):
            self.log("INVALIDATED", f"{self.side}: closed back inside the range", spot=close)
            self.reset()

        if self.side:
            if self.pullback and self._confirms(bar, self.pullback):
                side = self.side
                self.log("SIGNAL", f"{side} confirmation candle", spot=close)
                self.reset()
                return side
            if self._is_pullback(bar):
                self.pullback = bar
                self.log("RETEST", f"{self.side} pullback; next candle must confirm", spot=close)
            else:
                self.pullback = None
            return None

        if close > self.high and bar["fut_close"] > bar["vwap"] and bar["ema7"] > bar["ema20"]:
            self.side = "CE"
        elif close < self.low and bar["fut_close"] < bar["vwap"] and bar["ema7"] < bar["ema20"]:
            self.side = "PE"
        if self.side:
            self.log("BREAKOUT", self.side, spot=close)
        return None

    def _is_pullback(self, bar) -> bool:
        if self.side == "CE":
            return bar["low"] <= self.high + PULLBACK_BUFFER or bar["low"] <= bar["ema7"]
        return bar["high"] >= self.low - PULLBACK_BUFFER or bar["high"] >= bar["ema7"]

    def _confirms(self, bar, previous) -> bool:
        size = bar["high"] - bar["low"]
        body = bar["close"] - bar["open"]
        if size <= 0 or abs(body) < MIN_BODY * size:
            return False
        if self.side == "CE":
            return body > 0 and bar["close"] > previous["high"]
        return body < 0 and bar["close"] < previous["low"]


# ---------------------------------------------------------------- position
def check_exit(position: dict, ltp: float, log) -> tuple[str, float] | None:
    """Apply stop, target and breakeven trail to one price. Returns (reason, fill)."""
    entry = position["entry"]
    if ltp <= position["stop"]:
        # Fill at the price seen, so a gap through the stop shows up as it would.
        return ("BREAKEVEN_STOP" if position["trailed"] else "STOP_LOSS"), ltp
    if ltp >= position["target"]:
        return "TARGET", position["target"]  # as a resting limit order would
    if not position["trailed"] and ltp >= entry + TRAIL_TRIGGER:
        position.update(stop=round(entry + TRAIL_LOCK, 2), trailed=True)
        log("TRAIL_SL", position, symbol=position["symbol"], price=ltp, stop=position["stop"])
    return None


def restore(rows: list) -> tuple[int, int, dict | None, bool]:
    """(trades today, consecutive losses, open position, live order already sent)."""
    trades, losses, position, live_sent = 0, 0, None, False
    for row in rows:
        if row["event"] == "ENTRY":
            trades, position = trades + 1, json.loads(row["details"])
        elif row["event"] == "TRAIL_SL" and position:
            position = json.loads(row["details"])
        elif row["event"] == "EXIT":
            losses = losses + 1 if float(row["points"]) < 0 else 0
            position = None
        elif row["event"] == "LIVE_ORDER":
            live_sent = True
    return trades, losses, position, live_sent


# ---------------------------------------------------------------- Dhan data
class Market:
    """All Dhan calls. The tests replace this with a fake."""

    def __init__(self):
        self.client = get_client()
        self.client.dhan_http.timeout = 5  # SDK default is 60 s, too long while in a trade
        today = datetime.now(IST).date()
        path = im.SECURITY_MASTER_PATH
        if not path.exists() or datetime.fromtimestamp(path.stat().st_mtime, IST).date() < today:
            print("Downloading today's instrument list from Dhan...", flush=True)
            im.fetch_security_master()
        self.master = im.load_security_master()
        self.expiry = min(e for e in im.option_expiries(self.master, "NIFTY") if e >= today)
        self.future = find_future(self.master, today)

    def candles(self, which: str):
        """Candles of the chosen size, a few days back so EMA 20 is warm at 09:30."""
        inst = instruments.NIFTY if which == "spot" else self.future
        today = datetime.now(IST).date()
        return fetch_intraday(inst, TIMEFRAME_MIN, today - timedelta(days=HISTORY_DAYS), today)

    def option(self, strike: int, side: str):
        return im.resolve_option_contract(self.master, self.expiry, strike, side, "NIFTY")

    def quote(self, security_id: str, segment: str = "NSE_FNO") -> dict | None:
        """{'ltp', 'bid', 'ask'} or None if Dhan did not answer."""
        reply = self.client.quote_data({segment: [int(security_id)]})
        try:
            if not is_ok(reply):
                raise ValueError(reply.get("remarks"))
            item = reply["data"]["data"][segment][str(security_id)]
            depth = item.get("depth") or {}
            best = {k: float((depth.get(k) or [{}])[0].get("price") or 0) for k in ("buy", "sell")}
            ltp = float(item["last_price"])
            return {"ltp": ltp, "bid": best["buy"], "ask": best["sell"]} if ltp > 0 else None
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            print(f"Quote failed: {str(exc)[:160]}", flush=True)
            return None


def find_future(master, today, with_expiry=False):
    """Nearest-expiry NIFTY future (the current month) from the instrument list."""
    columns = im._column_map(master)

    def col(*names):
        found = im._find_column(columns, *names)
        if found is None:
            raise im.InstrumentMasterError(f"Instrument list lacks a column: {names[0]}")
        return found

    kind = col("SEM_INSTRUMENT_NAME", "INSTRUMENT")
    ids = col("SEM_SMST_SECURITY_ID", "SECURITY_ID")
    expiry = col("SEM_EXPIRY_DATE", "SM_EXPIRY_DATE")
    rows = master[master[kind].astype(str).str.upper() == "FUTIDX"]
    name = im._find_column(columns, "UNDERLYING_SYMBOL", "SEM_UNDERLYING_SYMBOL")
    if name is not None:
        rows = rows[rows[name].astype(str).str.upper() == "NIFTY"]
    else:  # compact list: symbols look like NIFTY-Dec2026-FUT
        rows = rows[rows[col("SEM_TRADING_SYMBOL")].astype(str).str.upper().str.startswith("NIFTY-")]
    exchange = im._find_column(columns, "EXCH_ID", "SEM_EXM_EXCH_ID")
    if exchange is not None:
        rows = rows[rows[exchange].astype(str).str.upper().isin({"NSE", "NSE_FNO"})]
    dated = [(im._parse_expiry(r[expiry]), r[ids]) for _, r in rows.iterrows()]
    dated = sorted((d, str(i).removesuffix(".0")) for d, i in dated if d and d >= today)
    if not dated:
        raise im.InstrumentMasterError("No NIFTY future found in the instrument list.")
    future = instruments.Instrument("NIFTY_FUT", dated[0][1], "NSE_FNO", "FUTIDX")
    return (future, dated[0][0]) if with_expiry else future


def build_bars(spot, future, now) -> list:
    """Today's CLOSED candles that exist for both spot and future, with indicators."""
    spot = spot[spot.index + CANDLE <= now]
    future = future[future.index + CANDLE <= now]
    if spot.empty or future.empty:
        return []
    table = spot[["open", "high", "low", "close"]].assign(
        ema7=ema(spot.close, 7), ema20=ema(spot.close, 20))
    table = table.join(future.assign(vwap=vwap(future))[["close", "vwap"]]
                       .rename(columns={"close": "fut_close"}), how="inner").dropna()
    table = table[(table.index.date == now.date()) & (table.index.time >= clock(9, 15))]
    return [{"start": t.to_pydatetime(), **row} for t, row in table.to_dict("index").items()]


# ---------------------------------------------------------------- session
class Session:
    def __init__(self, market, log, now=lambda: datetime.now(IST), sleep=time.sleep):
        self.market, self.log, self.now, self.sleep = market, log, now, sleep
        self.trades, self.losses, self.position, self.halted = restore(log.rows())
        self.engine = None
        self.done = None        # start time of the last bar given to the engine
        self.boundary = None    # last candle boundary fully handled
        self.retry_at = None
        self.last_quote = None

    # ---- loop ----
    def run(self):
        self.log("START", f"DRY_RUN={DRY_RUN} expiry={self.market.expiry} "
                          f"future_id={self.market.future.security_id} "
                          f"trades_so_far={self.trades} losses_in_row={self.losses}")
        while True:
            now = self.now()
            try:
                if self.position:
                    self.manage(now)
                    wait = QUOTE_EVERY
                else:
                    reason = self.finished(now)
                    if reason:
                        break
                    self.poll_candles(now)
                    wait = 0.5
            except Exception as exc:  # noqa: BLE001 - one bad reply must not end the session
                self.log("ERROR", f"{type(exc).__name__}: {str(exc)[:200]}")
                wait = QUOTE_EVERY
            self.sleep(wait)
        closed = [r for r in self.log.rows() if r["event"] == "EXIT"]
        total = lambda key: round(sum(float(r[key]) for r in closed if r[key]), 2)
        self.log("SHUTDOWN", f"{reason}; trades={len(closed)}", points=total("points"),
                 charges_rs=total("charges_rs"), net_rs=total("net_rs"),
                 net_bidask_rs=total("net_bidask_rs"))

    def finished(self, now) -> str | None:
        if self.halted:
            return "a REAL order was sent; manage it in the Dhan app"
        if self.trades >= MAX_TRADES:
            return "maximum trades reached"
        if self.losses >= MAX_CONSECUTIVE_LOSSES:
            return "consecutive-loss limit reached"
        if now.time() > ENTRY_TO:
            return "entry window closed"
        return None

    # ---- candles and entries ----
    def poll_candles(self, now):
        boundary = now.replace(minute=now.minute // TIMEFRAME_MIN * TIMEFRAME_MIN, second=0,
                               microsecond=0)
        if (now.time() < OR_LOCK or boundary == self.boundary
                or now < boundary + timedelta(seconds=2)
                or (self.retry_at and now < self.retry_at)):
            return
        self.retry_at = now + timedelta(seconds=RETRY_EVERY)
        bars = build_bars(self.market.candles("spot"), self.market.candles("future"), now)
        complete = bool(bars) and bars[-1]["start"] >= boundary - CANDLE

        if self.engine is None:
            first = [b for b in bars if b["start"].time() < clock(9, 30)]
            if len(first) == OR_MINUTES // TIMEFRAME_MIN:
                high, low = max(b["high"] for b in first), min(b["low"] for b in first)
                self.engine = OrbEngine(high, low, self.log)
                self.log("ORB_LOCKED", f"OR_High={high} OR_Low={low}")
            else:
                complete = False

        if self.engine:
            for bar in bars:
                if bar["start"].time() < clock(9, 30) or (self.done and bar["start"] <= self.done):
                    continue
                self.done = bar["start"]
                self.log("BAR", f"{bar['start']:%H:%M} O={bar['open']} H={bar['high']} "
                                f"L={bar['low']} C={bar['close']} EMA7={bar['ema7']:.2f} "
                                f"EMA20={bar['ema20']:.2f} FUT={bar['fut_close']} "
                                f"VWAP={bar['vwap']:.2f}")
                side = self.engine.on_bar(bar)
                if not side:
                    continue
                # Judge freshness now: the candle fetch itself may have been slow.
                moment = self.now()
                age = (moment - bar["start"] - CANDLE).total_seconds()
                if age > SIGNAL_MAX_AGE or not ENTRY_FROM <= moment.time() <= ENTRY_TO:
                    self.log("SKIP", f"signal is {age:.0f}s old or outside the entry window")
                elif not self.finished(moment) and not self.position:
                    self.enter(side, bar["close"])

        if complete:
            self.boundary, self.retry_at = boundary, None
        elif now > boundary + timedelta(seconds=SIGNAL_MAX_AGE):
            self.log("DATA_MISSING", f"no finished candle for {boundary - CANDLE:%H:%M}")
            self.boundary, self.retry_at = boundary, None

    def enter(self, side: str, spot: float):
        atm = int(spot / 50 + 0.5) * 50
        strike = atm - 50 if side == "CE" else atm + 50   # one step in the money
        contract = self.market.option(strike, side)
        symbol = f"{side}_{strike}"
        quote = self.market.quote(contract.security_id)
        if not quote:
            return self.log("SKIP", "no option quote", symbol=symbol, spot=spot)
        ltp, bid, ask = quote["ltp"], quote["bid"], quote["ask"]
        if bid <= 0 or ask <= 0 or ask - bid > MAX_SPREAD + 1e-9 or ltp < MIN_PREMIUM:
            return self.log("SKIP", f"liquidity filter: bid={bid} ask={ask} ltp={ltp}",
                            symbol=symbol, spot=spot)

        if DRY_RUN:
            position = {"symbol": symbol, "security_id": contract.security_id,
                        "expiry": self.market.expiry.isoformat(), "entry": ltp,
                        "entry_ask": ask, "stop": round(ltp - STOP_POINTS, 2),
                        "target": round(ltp + TARGET_POINTS, 2), "trailed": False}
            self.position, self.last_quote = position, quote
            self.trades += 1
            self.log("ENTRY", position, symbol=symbol, price=ltp, spot=spot,
                     stop=position["stop"], target=position["target"])
        else:
            # Your existing REAL order path, unchanged. Its own checks still apply:
            # LIVE_ORDERS=1, recorder running, price band, one position, daily loss limit.
            # Dhan holds the stop and target. This script does NOT trail, track or square
            # off a real position, so it stops after one order attempt.
            body = {"id": int(time.time()), "name": symbol,
                    "expiry": self.market.expiry.isoformat(), "limit": ask,
                    "sl": STOP_POINTS, "target": TARGET_POINTS, "trail": 0}
            try:
                row = live_orders.place(body)
            except live_orders.Blocked as exc:
                return self.log("SKIP", f"live order blocked: {exc}", symbol=symbol)
            except Exception:
                self.halted = True   # outcome unknown: never send another
                self.log("LIVE_ORDER", "ERROR: CHECK THE DHAN APP", symbol=symbol)
                raise
            self.halted = True
            self.log("LIVE_ORDER", f"{row['status']} {row['message']} id={row['order_id']}. "
                                   "Manage and square off in the Dhan app.",
                     symbol=symbol, price=ask)

    # ---- open paper position ----
    def manage(self, now):
        position = self.position
        quote = self.market.quote(position["security_id"])
        if quote:
            self.last_quote = quote
        if now.time() >= SQUARE_OFF:
            if quote:
                self.close("TIME_EXIT", quote["ltp"], quote)
            elif now.time() >= clock(11, 29, 30):   # no answer for 90 s: book and leave
                last = self.last_quote or {"ltp": position["entry"], "bid": 0}
                self.close("TIME_EXIT_STALE_PRICE", last["ltp"], last)
            return
        if quote:
            result = check_exit(position, quote["ltp"], self.log)
            if result:
                self.close(*result, quote)

    def close(self, reason: str, price: float, quote: dict):
        position, entry = self.position, self.position["entry"]
        charges = round_trip_charges(entry, price, QTY)
        points = round(price - entry, 2)
        # Harsher view: bought at the ask, sold at the bid.
        harsh = ""
        if quote.get("bid", 0) > 0:
            bid, ask = min(quote["bid"], price), position["entry_ask"]
            harsh = round((bid - ask) * QTY - round_trip_charges(ask, bid, QTY), 2)
        self.log("EXIT", reason, symbol=position["symbol"], price=price, stop=position["stop"],
                 target=position["target"], points=points, charges_rs=round(charges, 2),
                 net_rs=round(points * QTY - charges, 2), net_bidask_rs=harsh)
        self.losses = self.losses + 1 if points < 0 else 0
        self.position = None


# ---------------------------------------------------------------- entry point
def check(market) -> None:
    """Pre-flight: prove every Dhan call works. Places nothing."""
    for which in ("spot", "future"):
        frame = market.candles(which)
        print(f"{which:<7}: {len(frame)} candles, last {frame.index[-1]:%d-%b %H:%M}, "
              f"volume {frame.volume.iloc[-1]:.0f}" if len(frame) else f"{which}: NO DATA")
    spot = market.quote(instruments.NIFTY.security_id, "IDX_I")
    print("NIFTY  :", spot)
    if spot:
        strike = int(spot["ltp"] / 50 + 0.5) * 50 - 50
        contract = market.option(strike, "CE")
        print(f"option : {market.expiry} {strike} CE (id {contract.security_id})",
              market.quote(contract.security_id))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="test data access and exit")
    args = parser.parse_args()
    if underlying.ACTIVE.name != "NIFTY":
        sys.exit("This script is NIFTY only. Unset LIVE_UNDERLYING.")
    if args.check:
        return check(Market())
    now = datetime.now(IST)
    path = settings.DATA_DIR / f"paper_trades_{now:%Y-%m-%d}.csv"
    log = Log(path, lambda: datetime.now(IST))
    if now.weekday() > 4:
        sys.exit("Weekend: market closed.")
    if now.time() >= SHUTDOWN and not restore(log.rows())[2]:
        sys.exit("The 09:15-11:30 session is over.")
    if not DRY_RUN and input("REAL MONEY. Type REAL to continue: ").strip() != "REAL":
        sys.exit("Cancelled.")
    market = Market()
    while datetime.now(IST).time() < clock(9, 15):
        print("Waiting for 09:15...", flush=True)
        time.sleep(min(30, max(1, (datetime.combine(now.date(), clock(9, 15), IST)
                                   - datetime.now(IST)).total_seconds())))
    try:
        Session(market, log).run()
    except KeyboardInterrupt:
        log("STOPPED", "Ctrl+C. An open paper trade resumes if you start again today.")
    print(f"Log: {path}")


if __name__ == "__main__":
    main()