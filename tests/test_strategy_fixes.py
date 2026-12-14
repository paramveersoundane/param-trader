import numpy as np
import pandas as pd

from analysis.indicators import session_anchor, vwap
from strategies.backtest_vwap_trailing import _simulate_trailing_options
from strategies.registry import available_strategies


def frame(rows, start="2026-03-10 10:00"):
    index = pd.date_range(start, periods=len(rows), freq="3min", tz="Asia/Kolkata")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close", "strike"], index=index)


def simulate(option):
    signals = pd.DataFrame({"ce_entry_signal": False, "pe_entry_signal": False},
                           index=option.index)
    signals.iloc[0, 0] = True
    risk = pd.Series(10.0, index=option.index)
    return _simulate_trailing_options(signals, option, option, risk, risk, 0, 0)


def test_index_without_volume_still_has_an_anchor():
    spot = frame([[100, 102, 98, 100, 0]] * 3).assign(volume=0.0)
    assert vwap(spot).isna().all()
    assert np.allclose(session_anchor(spot), 100)


def test_trailing_fills_next_open_and_never_exits_on_another_strike():
    option = frame([[100, 101, 99, 100, 25000],
                    [104, 106, 103, 105, 25000],
                    [60, 61, 59, 60, 25050]])  # ATM rolled: a different contract
    trade = simulate(option).iloc[0]
    assert trade["entry_price"] == 104 and trade["exit_price"] == 105
    assert trade["exit_reason"] == "strike_roll"


def test_trailing_skips_fill_when_strike_changes():
    option = frame([[100, 101, 99, 100, 25000], [60, 61, 59, 60, 25050]])
    assert simulate(option).empty


def test_pivot_reversal_is_discovered():
    assert "backtest_orb_vwap_momentum" in available_strategies()
