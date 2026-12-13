"""Discovery and loading for explicitly selected local strategy scripts."""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType

STRATEGY_DIRECTORY = Path(__file__).resolve().parent
_STRATEGY_NAME = re.compile(r"^backtest_[a-zA-Z0-9_]+$")


class StrategyLoadError(RuntimeError):
    """A strategy script is missing or does not implement the runner contract."""


def available_strategies() -> list[str]:
    """Return strategy module names without importing or executing their code."""
    return sorted(
        path.stem
        for path in STRATEGY_DIRECTORY.glob("backtest_*.py")
        if _STRATEGY_NAME.fullmatch(path.stem)
    )


def load_strategy(strategy_id: str) -> ModuleType:
    """Import one selected strategy and verify its required metadata and run function."""
    if not _STRATEGY_NAME.fullmatch(strategy_id):
        raise StrategyLoadError("Strategy names must match backtest_<name>.py.")
    if strategy_id not in available_strategies():
        raise StrategyLoadError(f"Strategy '{strategy_id}' was not found.")

    path = STRATEGY_DIRECTORY / f"{strategy_id}.py"
    module_name = f"strategies.{strategy_id}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise StrategyLoadError(f"Could not load strategy script {path.name}.")

    module = importlib.util.module_from_spec(spec)
    sys.modules.pop(module_name, None)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except (ImportError, NameError, OSError, SyntaxError) as exc:
        sys.modules.pop(module_name, None)
        raise StrategyLoadError(f"Could not import {path.name}: {exc}") from exc

    strategy_name = getattr(module, "STRATEGY_NAME", None)
    if not isinstance(strategy_name, str) or not strategy_name.strip():
        sys.modules.pop(module_name, None)
        raise StrategyLoadError(f"{path.name} must define STRATEGY_NAME.")
    if not callable(getattr(module, "run", None)):
        sys.modules.pop(module_name, None)
        raise StrategyLoadError(f"{path.name} must define run(context).")
    return module
