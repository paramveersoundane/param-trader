"""Persistent inventory for locally cached historical candle data."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from config import settings

INDEX_NAME = "history_index.json"
IST = ZoneInfo("Asia/Kolkata")
OHLCV_COLUMNS = {"open", "high", "low", "close", "volume"}
_CACHE_NAME = re.compile(r"^(?P<dataset>.+)_(?P<interval>\d+m|D)$", re.IGNORECASE)


class HistoryCatalogError(RuntimeError):
    """The local historical-data index could not be read or updated."""


def _index_path(data_dir: Path) -> Path:
    return data_dir / INDEX_NAME


def _dataset_name(path: Path) -> tuple[str, str] | None:
    match = _CACHE_NAME.fullmatch(path.stem)
    if match is None:
        return None
    interval = match.group("interval")
    return match.group("dataset"), "D" if interval.upper() == "D" else interval.lower()


def _record_from_frame(
    path: Path,
    dataset: str,
    interval: str,
    frame: pd.DataFrame,
) -> dict[str, object]:
    index = pd.DatetimeIndex(frame.index)
    if index.tz is None:
        index = index.tz_localize(IST)
    else:
        index = index.tz_convert(IST)
    sessions = sorted({timestamp.date().isoformat() for timestamp in index})
    stat = path.stat()
    modified = datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat()
    return {
        "filename": path.name,
        "dataset": dataset,
        "interval": interval,
        "rows": len(frame),
        "sessions": sessions,
        "start_date": sessions[0] if sessions else "",
        "end_date": sessions[-1] if sessions else "",
        "size_bytes": stat.st_size,
        "modified_at": modified,
        "mtime_ns": stat.st_mtime_ns,
    }


def _record_from_file(path: Path) -> dict[str, object]:
    identity = _dataset_name(path)
    if identity is None:
        raise HistoryCatalogError(f"Unrecognized history cache filename: {path.name}")
    dataset, interval = identity
    try:
        header = pd.read_csv(path, nrows=0)
        if not OHLCV_COLUMNS.issubset({str(column).lower() for column in header.columns}):
            raise HistoryCatalogError(
                f"The file {path.name} is not an OHLCV history cache."
            )
        index_column = header.columns[0]
        index_values = pd.read_csv(path, usecols=[index_column])[index_column]
    except (OSError, UnicodeDecodeError, pd.errors.ParserError, ValueError) as exc:
        raise HistoryCatalogError(f"Could not index {path.name}: {exc}") from exc

    timestamps = pd.to_datetime(index_values, utc=True, errors="coerce").dropna()
    if timestamps.empty:
        raise HistoryCatalogError(f"The history cache {path.name} contains no timestamps.")
    index = pd.DatetimeIndex(timestamps).tz_convert(IST)
    frame = pd.DataFrame(index=index)
    return _record_from_frame(path, dataset, interval, frame)


def _read_manifest(path: Path) -> dict[str, dict[str, object]]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HistoryCatalogError(f"Could not read the history index: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("version") != 1:
        raise HistoryCatalogError("The history index has an unsupported format.")
    records = payload.get("datasets")
    if not isinstance(records, dict) or any(
        not isinstance(filename, str) or not isinstance(record, dict)
        for filename, record in records.items()
    ):
        raise HistoryCatalogError("The history index has an invalid format.")
    return records


def _write_manifest(data_dir: Path, records: dict[str, dict[str, object]]) -> None:
    index_path = _index_path(data_dir)
    payload = {
        "version": 1,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "datasets": records,
    }
    temporary_path = index_path.with_suffix(".json.tmp")
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        temporary_path.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        temporary_path.replace(index_path)
    except OSError as exc:
        raise HistoryCatalogError(f"Could not save the history index: {exc}") from exc


def register_history_cache(
    path: Path,
    dataset: str,
    interval: int | str,
    frame: pd.DataFrame,
) -> None:
    """Update the index after a candle cache is successfully saved."""
    if frame.empty:
        return
    interval_label = "D" if interval == "D" else f"{int(interval)}m"
    records = _read_manifest(_index_path(path.parent))
    records[path.name] = _record_from_frame(
        path,
        dataset,
        interval_label,
        frame,
    )
    _write_manifest(path.parent, records)


def _current_cache_paths(data_dir: Path) -> list[Path]:
    return sorted(
        path
        for path in data_dir.glob("*.csv")
        if _dataset_name(path) is not None
    )


def _manifest_matches_files(
    records: dict[str, dict[str, object]],
    paths: list[Path],
) -> bool:
    if set(records) != {path.name for path in paths}:
        return False
    for path in paths:
        record = records[path.name]
        try:
            stat = path.stat()
        except OSError:
            return False
        if (
            record.get("size_bytes") != stat.st_size
            or record.get("mtime_ns") != stat.st_mtime_ns
        ):
            return False
    return True


def load_history_index(
    data_dir: Path | None = None,
    *,
    force_refresh: bool = False,
) -> pd.DataFrame:
    """Read the persistent index, rebuilding it when files changed or on request."""
    directory = data_dir or settings.DATA_DIR
    directory.mkdir(parents=True, exist_ok=True)
    index_path = _index_path(directory)
    records = {} if force_refresh else _read_manifest(index_path)
    paths = _current_cache_paths(directory)
    if force_refresh or not index_path.exists() or not _manifest_matches_files(records, paths):
        records = {path.name: _record_from_file(path) for path in paths}
        _write_manifest(directory, records)
    return pd.DataFrame(records.values()).sort_values(
        ["dataset", "interval"],
        ignore_index=True,
    ) if records else pd.DataFrame(
        columns=[
            "filename",
            "dataset",
            "interval",
            "rows",
            "sessions",
            "start_date",
            "end_date",
            "size_bytes",
            "modified_at",
            "mtime_ns",
        ]
    )
