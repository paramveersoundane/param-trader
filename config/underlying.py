"""Which index the live chart, recorder and paper trading work on.

NIFTY is the default. A second copy of the app runs SENSEX with its own recorder, data
folder (data/sensex/), chart port and paper-trade log, started by run_sensex.bat, which sets
LIVE_UNDERLYING=SENSEX. Do not put LIVE_UNDERLYING in .env.
"""
import os
from dataclasses import dataclass
from datetime import date

from config import settings

TICK = 0.05  # option price tick on both exchanges


@dataclass(frozen=True)
class Underlying:
    name: str
    index_id: str              # Dhan security id of the index, on the IDX_I segment
    option_segment: str        # NSE_FNO or BSE_FNO; also the MarketFeed attribute name
    strike_step: int
    exchange_rate: float       # exchange transaction charge on premium, each side
    port: int                  # live chart server
    folder: str                # "" keeps NIFTY's old data/live; otherwise data/<folder>/live
    lot_rule: tuple            # ((first expiry date, lot size), ...) oldest first
    orders_env: str            # REAL orders are off unless this .env value is 1
    strategies: bool           # the bundled strategies are tuned for NIFTY only
    sl_rupees: float = 0.0     # >0: default stop = this many rupees for one lot
    reward: float = 1.5        # default target = reward x stop
    sl_points: float = 10.0    # default stop in premium points when sl_rupees is 0
    order_caps: tuple = (30, 100, 30)   # largest stop, target and trail (points) a REAL order may use

    @property
    def data_root(self):
        return settings.DATA_DIR / self.folder if self.folder else settings.DATA_DIR

    @property
    def live_dir(self):
        return self.data_root / "live"

    def lot_size(self, expiry) -> int:
        """Lot for contracts expiring on that date. The instrument master is the authority
        when placing real orders; this rule feeds defaults, paper P&L and the page."""
        day = date.fromisoformat(str(expiry)[:10]) if expiry else date.today()
        size = self.lot_rule[0][1]
        for start, lot in self.lot_rule:
            if day >= start:
                size = lot
        return size

    def defaults(self, expiry) -> dict:
        """Default stop, target and trail in premium points for the order boxes."""
        if self.sl_rupees:
            stop = self.sl_rupees / self.lot_size(expiry)
        else:
            stop = self.sl_points
        stop = round(round(stop / TICK) * TICK, 2)
        return {"sl": stop, "tgt": round(round(stop * self.reward / TICK) * TICK, 2), "trail": 0}

    def info(self, expiry="") -> dict:
        return {"name": self.name, "step": self.strike_step, "lot": self.lot_size(expiry),
                "defaults": self.defaults(expiry), "sl_rupees": self.sl_rupees,
                "orders_env": self.orders_env}


PROFILES = {
    "NIFTY": Underlying(
        "NIFTY", "13", "NSE_FNO", 50, 0.0003553, 8765, "", ((date.min, 65),),
        "LIVE_ORDERS", True),
    # SENSEX: weekly Thursday expiry on BSE. Lot 20 until the December 2026 expiries and 25
    # from the January 2027 expiry (BSE notice 20260930-58). Stop Rs 650 for one lot, 1:1.5.
    "SENSEX": Underlying(
        "SENSEX", "51", "BSE_FNO", 100, 0.000325, 8766, "sensex",
        ((date.min, 20), (date(2027, 1, 1), 25)), "LIVE_ORDERS_SENSEX", False, sl_rupees=650.0,
        order_caps=(100, 300, 100)),
}


def _choose() -> Underlying:
    name = os.getenv("LIVE_UNDERLYING", "NIFTY").strip().strip("'\"").upper() or "NIFTY"
    if name not in PROFILES:
        raise RuntimeError(f"LIVE_UNDERLYING={name!r} is not one of {', '.join(PROFILES)}.")
    return PROFILES[name]


ACTIVE = _choose()
