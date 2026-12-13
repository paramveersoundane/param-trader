"""Build a copyable, timestamp-aware prompt from the current local market snapshot."""
from __future__ import annotations

from datetime import datetime
from math import isfinite

import pandas as pd


def _candles_text(candles: pd.DataFrame, limit: int = 12) -> str:
    if candles.empty:
        return "Unavailable."
    lines = ["time,open,high,low,close,volume"]
    for timestamp, row in candles.tail(limit).iterrows():
        lines.append(
            f"{timestamp:%Y-%m-%d %H:%M},{row['open']:.2f},{row['high']:.2f},"
            f"{row['low']:.2f},{row['close']:.2f},{row['volume']:.0f}"
        )
    return "\n".join(lines)


def build_dynamic_prompt(
    *,
    symbol: str,
    interval: str,
    candles: pd.DataFrame,
    cache_name: str,
    cache_updated_at: datetime | None,
    indicators: dict[str, float | None],
    levels: pd.DataFrame,
    option_name: str | None = None,
    option_candles: pd.DataFrame | None = None,
    option_indicators: dict[str, float | None] | None = None,
    option_cache_updated_at: datetime | None = None,
    backtest_metrics: dict[str, float | int | None] | None = None,
    option_chain: dict | None = None,
    daily_pivots: dict[str, float] | None = None,
) -> str:
    """Return a concise analysis prompt whose freshness and data limitations are explicit."""
    latest = candles.index[-1] if not candles.empty else None
    cache_time = (
        cache_updated_at.strftime("%Y-%m-%d %H:%M:%S %Z")
        if cache_updated_at is not None
        else "unknown"
    )
    indicator_lines = []
    for name, value in indicators.items():
        display = f"{value:,.2f}" if value is not None and isfinite(value) else "unavailable"
        indicator_lines.append(f"- {name}: {display}")

    level_lines = []
    if not levels.empty:
        for _, level in levels[levels["enabled"]].iterrows():
            level_lines.append(
                f"- {level['type']} {level['label']}: {float(level['price']):,.2f}"
            )
    if not level_lines:
        level_lines.append("- No enabled saved levels.")

    sections = [
        f"You are a market-analysis assistant. Analyze the supplied {symbol} snapshot and "
        "selected option data; do not place orders or claim certainty.",
        (
            f"Data source: local cache file {cache_name}; cache file updated {cache_time}. "
            f"Latest Nifty candle: {latest:%Y-%m-%d %H:%M %Z}."
            if latest is not None
            else f"Data source: local cache file {cache_name}; no Nifty candles are available."
        ),
        "This is cached historical data, not a guaranteed live quote. State its age and "
        "limitations; do not invent missing values.",
        f"Nifty timeframe: {interval}. Recent OHLCV candles (up to 12):\n{_candles_text(candles)}",
        "Current indicator readings:\n" + ("\n".join(indicator_lines) or "- None available."),
        "Saved support/resistance levels:\n" + "\n".join(level_lines),
        "Prior-session classic pivot levels:\n" + (
            "\n".join(f"- {name}: {value:,.2f}" for name, value in daily_pivots.items())
            if daily_pivots
            else "- Unavailable; at least two sessions are needed."
        ),
    ]

    if option_name is not None:
        option_text = _candles_text(option_candles) if option_candles is not None else "Unavailable."
        option_cache_time = (
            option_cache_updated_at.strftime("%Y-%m-%d %H:%M:%S %Z")
            if option_cache_updated_at is not None
            else "unknown"
        )
        sections.append(
            f"Selected option contract: {option_name}; its one-minute cache file was updated "
            f"{option_cache_time}. Recent option OHLCV candles (up to 12):\n{option_text}"
        )
        if option_indicators:
            option_values = []
            for name, value in option_indicators.items():
                display = (
                    f"{value:,.2f}" if value is not None and isfinite(value)
                    else "unavailable"
                )
                option_values.append(f"- {name}: {display}")
            sections.append("Selected option indicator readings:\n" + "\n".join(option_values))
    if option_chain:
        rows = option_chain.get("rows", [])
        analysis = option_chain.get("analysis", {})
        chain_lines = [
            f"Dhan snapshot expiry {option_chain.get('expiry')}, spot "
            f"{option_chain.get('spot', float('nan')):,.2f}, refreshed "
            f"{option_chain.get('at', 'unknown')}; not guaranteed to be current."
        ]
        chain_lines.extend(
            f"- Strike {row['strike']:,.0f}: CE LTP {row.get('ce_ltp')}, "
            f"PE LTP {row.get('pe_ltp')}, CE OI {row.get('ce_oi')}, "
            f"PE OI {row.get('pe_oi')}"
            for row in rows
        )
        max_pain = analysis.get("max_pain")
        chain_lines.append(
            f"Max pain: {max_pain:,.2f}" if max_pain is not None else "Max pain: unavailable."
        )
        for key, label in (("support", "Put OI support"), ("resistance", "Call OI resistance")):
            levels = analysis.get(key, [])
            level_text = ", ".join(
                f"{level['strike']:,.0f} ({level['oi']:,.0f} OI)" for level in levels
            )
            chain_lines.append(f"{label}: {level_text or 'unavailable'}")
        sections.append("Automatically loaded option-chain snapshot:\n" + "\n".join(chain_lines))
    if backtest_metrics is not None:
        sections.append(
            "Historical backtest metrics (option premium points, not a forecast):\n"
            + "\n".join(f"- {key}: {value}" for key, value in backtest_metrics.items())
        )

    sections.append(
        "Please respond with: (1) neutral/bullish/bearish scenarios and the evidence, "
        "(2) nearby levels and what would invalidate each scenario, (3) option-specific "
        "risks including expiry and premium decay, and (4) what additional data is missing. "
        "Separate observations from speculation and do not recommend a guaranteed outcome."
    )
    return "\n\n".join(sections)
