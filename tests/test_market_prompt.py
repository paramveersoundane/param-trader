from datetime import datetime

import pandas as pd

from analysis.market_prompt import build_dynamic_prompt
from core.levels import empty_levels


def test_dynamic_prompt_includes_data_freshness_option_context_and_backtest():
    index = pd.DatetimeIndex(["2026-12-11 15:25"], tz="Asia/Kolkata")
    candles = pd.DataFrame({
        "open": [100.0],
        "high": [102.0],
        "low": [99.0],
        "close": [101.0],
        "volume": [20],
    }, index=index)
    prompt = build_dynamic_prompt(
        symbol="NIFTY",
        interval="5-minute",
        candles=candles,
        cache_name="nifty_5m.csv",
        cache_updated_at=datetime(2026, 12, 12, 12, 0),
        indicators={"EMA 9": 100.5, "VWAP": None},
        levels=empty_levels(),
        option_name="NIFTY option",
        option_candles=candles,
        backtest_metrics={"trades": 3, "net_points": 12.5},
        option_chain={
            "expiry": "2026-12-15",
            "spot": 101.0,
            "at": "2026-12-12 12:00 IST",
            "rows": [],
            "analysis": {
                "max_pain": 100.0,
                "support": [{"strike": 95.0, "oi": 120000}],
                "resistance": [{"strike": 105.0, "oi": 90000}],
            },
        },
        daily_pivots={"P": 100.0, "R1": 102.0, "S1": 98.0},
    )
    assert "not a guaranteed live quote" in prompt
    assert "Latest Nifty candle: 2026-12-11 15:25 IST" in prompt
    assert "VWAP: unavailable" in prompt
    assert "NIFTY option" in prompt
    assert "net_points: 12.5" in prompt
    assert "Max pain: 100.00" in prompt
    assert "Put OI support: 95 (120,000 OI)" in prompt
    assert "Call OI resistance: 105 (90,000 OI)" in prompt
    assert "Prior-session classic pivot levels" in prompt
    assert "do not place orders" in prompt
