"""Persistence and suggestions for user-defined support and resistance levels."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import pandas as pd

from config import settings

LEVEL_COLUMNS = ["enabled", "label", "price", "type", "color"]
LEVEL_TYPES = ("Resistance", "Support")
LEVEL_COLORS = {"Resistance": "#ef5350", "Support": "#26a69a"}
_SYMBOL_PATTERN = re.compile(r"^[a-z0-9_-]+$")
_COLOR_PATTERN = re.compile(r"^#[0-9a-fA-F]{6}$")


def levels_path(symbol: str) -> Path:
    key = symbol.lower()
    if not _SYMBOL_PATTERN.fullmatch(key):
        raise ValueError(f"Invalid symbol for levels file: {symbol!r}")
    return settings.DATA_DIR / f"levels_{key}.json"


def empty_levels() -> pd.DataFrame:
    return pd.DataFrame({
        "enabled": pd.Series(dtype="bool"),
        "label": pd.Series(dtype="str"),
        "price": pd.Series(dtype="float64"),
        "type": pd.Series(dtype="str"),
        "color": pd.Series(dtype="str"),
    }, columns=LEVEL_COLUMNS)


def normalize_levels(rows: pd.DataFrame | list[dict[str, Any]]) -> pd.DataFrame:
    """Validate editor values and return the stable on-disk level schema."""
    records = rows.to_dict("records") if isinstance(rows, pd.DataFrame) else rows
    normalized = []
    for row_number, row in enumerate(records, start=1):
        label_value = row.get("label")
        label = "" if pd.isna(label_value) else str(label_value).strip()
        price_value = row.get("price")
        if not label and (price_value is None or pd.isna(price_value) or price_value == ""):
            continue
        if not label:
            raise ValueError(f"Level row {row_number}: label is required.")
        if price_value is None or pd.isna(price_value) or price_value == "":
            raise ValueError(f"Level row {row_number}: price is required.")
        try:
            price = float(price_value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Level row {row_number}: price must be numeric.") from exc
        if not math.isfinite(price) or price <= 0:
            raise ValueError(f"Level row {row_number}: price must be a positive finite number.")

        level_type = str(row.get("type", ""))
        if level_type not in LEVEL_TYPES:
            raise ValueError(
                f"Level row {row_number}: type must be Resistance or Support."
            )
        enabled_value = row.get("enabled", True)
        if enabled_value is None or pd.isna(enabled_value):
            enabled_value = True
        if isinstance(enabled_value, str):
            if enabled_value.lower() not in {"true", "false"}:
                raise ValueError(f"Level row {row_number}: enabled must be true or false.")
            enabled = enabled_value.lower() == "true"
        else:
            enabled = bool(enabled_value)
        color_value = row.get("color")
        color = (
            LEVEL_COLORS[level_type]
            if color_value is None or pd.isna(color_value) or not str(color_value).strip()
            else str(color_value)
        )
        if not _COLOR_PATTERN.fullmatch(color):
            raise ValueError(f"Level row {row_number}: color must be a six-digit hex value.")
        normalized.append({
            "enabled": enabled,
            "label": label,
            "price": price,
            "type": level_type,
            "color": color,
        })
    if not normalized:
        return empty_levels()
    return pd.DataFrame(normalized, columns=LEVEL_COLUMNS)


def load_levels(symbol: str) -> pd.DataFrame:
    path = levels_path(symbol)
    if not path.exists():
        return empty_levels()
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError(f"Levels file must contain a JSON list: {path.name}")
    return normalize_levels(payload)


def save_levels(symbol: str, rows: pd.DataFrame | list[dict[str, Any]]) -> pd.DataFrame:
    normalized = normalize_levels(rows)
    path = levels_path(symbol)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(normalized.to_dict("records"), indent=2) + "\n",
        encoding="utf-8",
    )
    return normalized


def merge_levels(current: pd.DataFrame, additions: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Append levels, skipping any with the same type and price. Returns (levels, added)."""
    rows = normalize_levels(current).to_dict("records")
    added = 0
    for new in normalize_levels(additions).to_dict("records"):
        match = next((row for row in rows if row["type"] == new["type"]
                      and abs(row["price"] - new["price"]) < 0.005), None)
        if match is None:
            rows.append(new)
            added += 1
        elif not match["enabled"]:
            match["enabled"] = True
            added += 1
    return normalize_levels(rows), added


def suggest_levels(view: pd.DataFrame, last_price: float, round_step: int = 100) -> list[dict]:
    """Suggest prior-day extremes, recent swing points and nearby round prices."""
    if view.empty:
        return []
    if round_step < 1:
        raise ValueError("round_step must be at least 1")
    candidates: list[dict] = []

    def add(label: str, price: float, level_type: str) -> None:
        if any(
            item["type"] == level_type and math.isclose(item["price"], price, abs_tol=0.01)
            for item in candidates
        ):
            return
        candidates.append({
            "selected": False,
            "enabled": True,
            "label": label,
            "price": float(price),
            "type": level_type,
            "color": LEVEL_COLORS[level_type],
        })

    daily = view.groupby(view.index.date).agg(high=("high", "max"), low=("low", "min"))
    if len(daily) >= 2:
        previous = daily.iloc[-2]
        add("Previous day high", previous["high"],
            "Resistance" if previous["high"] >= last_price else "Support")
        add("Previous day low", previous["low"],
            "Resistance" if previous["low"] >= last_price else "Support")

    recent = view.tail(500)
    swing_highs = recent["high"].rolling(5, center=True, min_periods=5).max()
    swing_lows = recent["low"].rolling(5, center=True, min_periods=5).min()
    high_points = recent.loc[recent["high"].eq(swing_highs), "high"].tail(5)
    low_points = recent.loc[recent["low"].eq(swing_lows), "low"].tail(5)
    for timestamp, price in high_points.items():
        level_type = "Resistance" if price >= last_price else "Support"
        add(f"Swing high {timestamp:%d %b %H:%M}", price, level_type)
    for timestamp, price in low_points.items():
        level_type = "Resistance" if price >= last_price else "Support"
        add(f"Swing low {timestamp:%d %b %H:%M}", price, level_type)

    center = math.floor(last_price / round_step) * round_step
    for price in range(center - 2 * round_step, center + 3 * round_step, round_step):
        level_type = "Resistance" if price >= last_price else "Support"
        add(f"Round {price:,.0f}", price, level_type)
    return candidates
