"""Persistence helpers for strategy backtest result snapshots."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import pandas as pd

from analysis.backtest import BacktestResult
from strategies.contracts import StrategyContext

_STRATEGY_ID = re.compile(r"^backtest_[a-zA-Z0-9_]+$")
RESULTS_DIRECTORY = Path(__file__).resolve().parent / "backtest-results"


class BacktestResultSaveError(RuntimeError):
    """A strategy backtest result could not be saved."""


def _coverage(frame: pd.DataFrame) -> dict[str, str | None]:
    if frame.empty:
        return {"start": None, "end": None}
    return {"start": str(frame.index.min()), "end": str(frame.index.max())}


def _coverage_text(frame: pd.DataFrame) -> str:
    if frame.empty:
        return "no cached rows"
    return f"{frame.index.min():%Y-%m-%d} to {frame.index.max():%Y-%m-%d}"


def format_llm_summary(
    strategy_id: str,
    strategy_name: str,
    result: BacktestResult,
    context: StrategyContext,
) -> str:
    """Create a compact, factual summary suitable for sharing with another LLM."""
    metrics = result.metrics
    trade_count = metrics.get("trades", len(result.trades))
    trade_label = "trade" if trade_count == 1 else "trades"
    wins = metrics.get("wins", 0)
    losses = metrics.get("losses", 0)
    win_label = "win" if wins == 1 else "wins"
    loss_label = "loss" if losses == 1 else "losses"
    result_window = (
        f"{result.bars.index.min()} to {result.bars.index.max()}"
        if not result.bars.empty
        else "no result bars"
    )
    profit_factor = metrics.get("profit_factor")
    profit_factor_text = (
        f"{profit_factor:.2f}" if profit_factor is not None else "n/a"
    )
    return "\n".join(
        [
            f"Strategy: {strategy_name} (`{strategy_id}`)",
            "Source: local cached 1-minute NIFTY and rolling ATM weekly CE/PE, "
            "aggregated to 3-minute bars; no network fetch during this run.",
            f"Result window: {result_window} ({len(result.bars):,} bars).",
            "Cached coverage: "
            f"NIFTY {_coverage_text(context.underlying)}; "
            f"CE {_coverage_text(context.calls)}; "
            f"PE {_coverage_text(context.puts)}.",
            (
                f"Results: {trade_count} {trade_label}, "
                f"{wins} {win_label}, {losses} {loss_label}, "
                f"{metrics.get('win_rate_pct', 0.0):.1f}% win rate; "
                f"net {metrics.get('net_points', 0.0):+,.2f} premium points/unit, "
                f"expectancy {metrics.get('expectancy_points', 0.0):+,.2f}, "
                f"max drawdown {metrics.get('max_drawdown_points', 0.0):,.2f}, "
                f"profit factor {profit_factor_text}."
            ),
            (
                f"Settings: EMA {context.fast}/{context.slow}, ATR "
                f"{context.atr_length}, near {context.near_atr:g}x ATR, opposing "
                f"clearance {context.far_atr:g}x ATR, target {context.reward_risk:g}R, "
                f"slippage {context.slippage_bps:g} bps/side, "
                f"fees {context.fee_bps:g} bps/side."
            ),
            "Interpretation: historical backtest only; the result period is limited "
            "to the common cached-data overlap.",
        ]
    )


def save_backtest_result(
    strategy_id: str,
    strategy_name: str,
    result: BacktestResult,
    context: StrategyContext,
    *,
    results_directory: Path | None = None,
    saved_at: datetime | None = None,
) -> Path:
    """Save metrics, all result bars/trades, and run settings in a unique folder."""
    if not _STRATEGY_ID.fullmatch(strategy_id):
        raise ValueError("strategy_id must match backtest_<name>.")
    if not strategy_name.strip():
        raise ValueError("strategy_name cannot be empty.")

    timestamp = saved_at or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        raise ValueError("saved_at must be timezone-aware.")
    timestamp = timestamp.astimezone(timezone.utc)
    run_id = timestamp.strftime("%Y%m%dT%H%M%S.%fZ")
    root = results_directory or RESULTS_DIRECTORY
    strategy_directory = root / strategy_id

    try:
        strategy_directory.mkdir(parents=True, exist_ok=True)
        run_directory = strategy_directory / run_id
        suffix = 1
        while run_directory.exists():
            run_directory = strategy_directory / f"{run_id}_{suffix:02d}"
            suffix += 1

        metadata = {
            "strategy_id": strategy_id,
            "strategy_name": strategy_name,
            "saved_at": timestamp.isoformat(),
            "requested_start": (
                context.start.isoformat() if context.start is not None else None
            ),
            "data_coverage": {
                "underlying": _coverage(context.underlying),
                "calls": _coverage(context.calls),
                "puts": _coverage(context.puts),
            },
            "settings": {
                "fast": context.fast,
                "slow": context.slow,
                "atr_length": context.atr_length,
                "near_atr": context.near_atr,
                "far_atr": context.far_atr,
                "reward_risk": context.reward_risk,
                "slippage_bps": context.slippage_bps,
                "fee_bps": context.fee_bps,
            },
            "metrics": result.metrics,
        }

        with TemporaryDirectory(prefix=".saving-", dir=str(strategy_directory)) as temp:
            temp_directory = Path(temp)
            (temp_directory / "run.json").write_text(
                json.dumps(metadata, indent=2, allow_nan=False) + "\n",
                encoding="utf-8",
            )
            (temp_directory / "llm_summary.md").write_text(
                format_llm_summary(
                    strategy_id,
                    strategy_name,
                    result,
                    context,
                )
                + "\n",
                encoding="utf-8",
            )
            result.bars.to_csv(
                temp_directory / "bars.csv",
                index=True,
                index_label="timestamp",
            )
            result.trades.to_csv(
                temp_directory / "trades.csv",
                index=False,
            )
            temp_directory.replace(run_directory)
    except (OSError, TypeError, ValueError) as exc:
        raise BacktestResultSaveError(f"Could not save backtest results: {exc}") from exc

    return run_directory
