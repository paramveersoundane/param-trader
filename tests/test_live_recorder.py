import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from core.live_recorder import IST, CandleRecorder, load_day, rolling_atm, tick_time


def at(text):
    return datetime.fromisoformat(f"2026-12-14 {text}").replace(tzinfo=IST)


class RecorderTest(unittest.TestCase):
    def test_tick_time(self):
        self.assertEqual(tick_time("10:00:00", at("10:00:01")), at("10:00:00"))
        self.assertEqual(tick_time("04:30:00", at("10:00:01")), at("10:00:00"))
        self.assertIsNone(tick_time("15:29:59", at("09:00:00")))

    def test_candles_volume_and_atm(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec = CandleRecorder({13: ("NIFTY", "", ""), 7: ("CE_25000", 25000, "x")}, Path(tmp))
            for clock, price, total in [("10:00:30", 100, 500), ("10:01:00", 110, 600),
                                        ("10:01:30", 90, 650), ("10:02:00", 95, 700)]:
                rec.on_tick({"security_id": 13, "LTP": "25010", "LTT": clock}, at(clock))
                rec.on_tick({"security_id": 7, "LTP": str(price), "LTT": clock,
                             "volume": total}, at(clock))
            folder = Path(tmp) / "2026-12-14"
            bars = load_day(folder, "CE_25000")
            self.assertEqual(list(bars.partial), [1, 0])
            self.assertEqual(list(bars.loc[at("10:01:00"), ["high", "low", "volume"]]),
                             [110, 90, 150])
            self.assertEqual(len(rolling_atm(folder, "CE")), 2)


if __name__ == "__main__":
    unittest.main()
