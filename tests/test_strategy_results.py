import json
from datetime import datetime, timezone

import pandas as pd
import pytest

from analysis.backtest import BacktestResult
from strategies.contracts import StrategyContext
from strategies.results import format_llm_summary, save_backtest_result


def test_saves_timestamped_metrics_bars_and_trades(tmp_path):
    index = pd.date_range(
        "2026-12-11 09:15",
        periods=2,
        freq="3min",
        tz="Asia/Kolkata",
    )
    bars = pd.DataFrame({"close": [100.0, 102.0]}, index=index)
    trades = pd.DataFrame({"net_points": [2.0]}, index=index[:1])
    result = BacktestResult(
        bars=bars,
        trades=trades,
        metrics={
            "trades": 1,
            "wins": 1,
            "losses": 0,
            "win_rate_pct": 100.0,
        },
    )
    context = StrategyContext(
        underlying=bars,
        calls=bars,
        puts=bars,
        start=pd.Timestamp("2026-01-01", tz="Asia/Kolkata"),
        slippage_bps=1.5,
    )
    saved_at = datetime(2026, 12, 12, 14, 0, tzinfo=timezone.utc)

    first = save_backtest_result(
        "backtest_n",
        "NIFTY test",
        result,
        context,
        results_directory=tmp_path,
        saved_at=saved_at,
    )
    second = save_backtest_result(
        "backtest_n",
        "NIFTY test",
        result,
        context,
        results_directory=tmp_path,
        saved_at=saved_at,
    )

    assert first.parent == tmp_path / "backtest_n"
    assert first != second
    assert json.loads((first / "run.json").read_text(encoding="utf-8")) == {
        "strategy_id": "backtest_n",
        "strategy_name": "NIFTY test",
        "saved_at": saved_at.isoformat(),
        "requested_start": context.start.isoformat(),
        "data_coverage": {
            "underlying": {"start": str(index[0]), "end": str(index[-1])},
            "calls": {"start": str(index[0]), "end": str(index[-1])},
            "puts": {"start": str(index[0]), "end": str(index[-1])},
        },
        "settings": {
            "fast": 9,
            "slow": 20,
            "atr_length": 14,
            "near_atr": 0.5,
            "far_atr": 2.0,
            "reward_risk": 2.0,
            "slippage_bps": 1.5,
            "fee_bps": 0.0,
        },
        "metrics": {
            "trades": 1,
            "wins": 1,
            "losses": 0,
            "win_rate_pct": 100.0,
        },
    }
    assert pd.read_csv(first / "bars.csv")["close"].tolist() == [100.0, 102.0]
    assert pd.read_csv(first / "trades.csv")["net_points"].tolist() == [2.0]
    saved_summary = (first / "llm_summary.md").read_text(encoding="utf-8")
    assert "Strategy: NIFTY test" in saved_summary
    assert "Results: 1 trade, 1 win, 0 losses, 100.0% win rate" in saved_summary


def test_llm_summary_reports_no_trades_and_common_cache_coverage():
    index = pd.date_range("2026-05-22 09:15", periods=1, tz="Asia/Kolkata")
    frame = pd.DataFrame({"close": [100.0]}, index=index)
    result = BacktestResult(
        bars=frame,
        trades=pd.DataFrame(),
        metrics={
            "trades": 0,
            "win_rate_pct": 0.0,
            "net_points": 0.0,
            "expectancy_points": 0.0,
            "max_drawdown_points": 0.0,
            "profit_factor": None,
        },
    )
    context = StrategyContext(frame, frame, frame)

    summary = format_llm_summary("backtest_orb", "ORB", result, context)

    assert "2026-05-22" in summary
    assert "Results: 0 trades" in summary
    assert "profit factor n/a" in summary


def test_rejects_strategy_id_path_traversal(tmp_path):
    empty = pd.DataFrame()
    result = BacktestResult(empty, empty, {})

    with pytest.raises(ValueError, match="strategy_id"):
        save_backtest_result(
            "../outside",
            "Invalid",
            result,
            StrategyContext(empty, empty, empty),
            results_directory=tmp_path,
        )
