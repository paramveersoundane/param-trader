import pandas as pd

from strategies import backtest_straddle_breakout as s


def frame(closes, index):
    c = pd.Series(closes, index=index, dtype=float)
    return pd.DataFrame({"open": c.shift(1).fillna(c.iloc[0]), "high": c + 1, "low": c - 1,
                         "close": c, "volume": 100.0, "strike": 25000.0})


def test_signal_and_exit():
    index = pd.date_range("2026-12-09 09:15", periods=40, freq="3min", tz="Asia/Kolkata")
    up = [0] * 20 + list(range(1, 21))
    spot = frame([25000 + 5 * x for x in up], index)
    ce, pe = frame([100 + 6 * x for x in up], index), frame([100.0] * 40, index)
    vix = pd.Series([12 + i * 0.01 for i in range(40)], index=index)
    bars = s.signals(spot, ce, pe, vix)
    assert bars.ce_entry_signal.any() and not bars.pe_entry_signal.any()
    trades = s.simulate(bars, ce, pe, 0, 0)
    assert 0 < len(trades) <= s.MAX_PER_DAY
    assert trades.exit_reason.iloc[0] == "target" if "exit_reason" in trades else True
    assert not s.signals(spot, ce, pe, -vix).ce_entry_signal.any()
