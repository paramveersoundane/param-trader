import sys

import pandas as pd
import pytest

from analysis.backtest import BacktestResult
from strategies import registry
from strategies.contracts import StrategyContext


def test_custom_backtest_scripts_are_discovered_without_importing_them(tmp_path, monkeypatch):
    marker = tmp_path / "imported.txt"
    script = tmp_path / "backtest_custom.py"
    script.write_text(
        f"from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text('loaded')\n"
        "STRATEGY_NAME = 'Custom'\n"
        "def run(context):\n"
        "    return context\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(registry, "STRATEGY_DIRECTORY", tmp_path)

    assert registry.available_strategies() == ["backtest_custom"]
    assert not marker.exists()

    strategy = registry.load_strategy("backtest_custom")

    assert strategy.STRATEGY_NAME == "Custom"
    assert marker.read_text(encoding="utf-8") == "loaded"
    sys.modules.pop("strategies.backtest_custom", None)


def test_strategy_loader_rejects_paths_outside_the_strategy_folder():
    with pytest.raises(registry.StrategyLoadError, match="backtest_<name>"):
        registry.load_strategy("../backtest_custom")


def test_backtest_n_template_uses_the_standard_result_contract():
    strategy = registry.load_strategy("backtest_n")
    empty = pd.DataFrame(
        columns=["open", "high", "low", "close", "volume"],
        index=pd.DatetimeIndex([], tz="Asia/Kolkata"),
    )

    result = strategy.run(StrategyContext(empty, empty, empty))

    assert isinstance(result, BacktestResult)
    assert result.trades.empty
    assert result.metrics["trades"] == 0
    sys.modules.pop("strategies.backtest_n", None)
