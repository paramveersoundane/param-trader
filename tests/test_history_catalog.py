import json
from datetime import date

import pandas as pd

from config import settings
from core import history_catalog, market_data
from core.instruments import NIFTY


def _candles(sessions):
    index = pd.DatetimeIndex(
        [pd.Timestamp(session, tz="Asia/Kolkata") for session in sessions],
        name="time",
    )
    return pd.DataFrame(
        {
            "open": [100.0] * len(index),
            "high": [102.0] * len(index),
            "low": [99.0] * len(index),
            "close": [101.0] * len(index),
            "volume": [20.0] * len(index),
        },
        index=index,
    )


def test_history_index_scans_cache_files_and_persists_inventory(tmp_path):
    _candles(["2026-12-01 09:15", "2026-12-02 09:15"]).to_csv(
        tmp_path / "nifty_1m.csv"
    )
    _candles(["2026-12-02 09:15"]).to_csv(
        tmp_path / "nifty_atm_weekly_ce_1m.csv"
    )
    pd.DataFrame({"arbitrary": [1]}).to_csv(
        tmp_path / "dhan_security_master.csv",
        index=False,
    )

    inventory = history_catalog.load_history_index(tmp_path)

    assert inventory[["dataset", "interval", "rows"]].values.tolist() == [
        ["nifty", "1m", 2],
        ["nifty_atm_weekly_ce", "1m", 1],
    ]
    assert inventory.iloc[0]["sessions"] == ["2026-12-01", "2026-12-02"]
    assert json.loads((tmp_path / "history_index.json").read_text())["version"] == 1


def test_history_index_rebuilds_after_a_cache_file_changes(tmp_path):
    cache_path = tmp_path / "nifty_1m.csv"
    _candles(["2026-12-01 09:15"]).to_csv(cache_path)
    first = history_catalog.load_history_index(tmp_path)
    assert first.iloc[0]["rows"] == 1

    _candles(["2026-12-01 09:15", "2026-12-02 09:15"]).to_csv(cache_path)
    refreshed = history_catalog.load_history_index(tmp_path)

    assert refreshed.iloc[0]["rows"] == 2
    assert refreshed.iloc[0]["end_date"] == "2026-12-02"


def test_history_index_explicit_rebuild_recovers_a_corrupt_manifest(tmp_path):
    _candles(["2026-12-01 09:15"]).to_csv(tmp_path / "nifty_1m.csv")
    (tmp_path / "history_index.json").write_text("{invalid", encoding="utf-8")

    rebuilt = history_catalog.load_history_index(tmp_path, force_refresh=True)

    assert len(rebuilt) == 1
    assert rebuilt.iloc[0]["rows"] == 1


def test_get_history_reuses_cached_historical_range_and_updates_index(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    _candles(["2026-12-01 09:15", "2026-12-02 09:15"]).to_csv(
        market_data.cache_path(NIFTY, 1)
    )

    def unexpected_fetch(*args):
        raise AssertionError("A fully cached historical range must not be fetched.")

    monkeypatch.setattr(market_data, "_fetch", unexpected_fetch)
    history = market_data.get_history(
        NIFTY,
        1,
        date(2026, 12, 1),
        date(2026, 12, 2),
    )

    assert len(history) == 2
    inventory = history_catalog.load_history_index(tmp_path)
    assert inventory.iloc[0]["filename"] == "nifty_1m.csv"


def test_get_history_keeps_downloaded_chunk_when_a_later_one_fails(tmp_path, monkeypatch):
    from datetime import date

    import pandas as pd

    from config import settings
    from core import instruments, market_data

    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    monkeypatch.setattr(market_data, "get_client", lambda: None)
    monkeypatch.setattr(market_data.time, "sleep", lambda _: None)
    calls = []

    def chunk(client, inst, interval, start, end):
        if calls:
            raise market_data.DataFetchError("boom")
        calls.append(start)
        index = pd.DatetimeIndex([f"{start} 09:15"], tz=market_data.IST, name="time")
        return pd.DataFrame(1.0, index=index, columns=market_data.COLUMNS)

    monkeypatch.setattr(market_data, "_intraday_chunk", chunk)
    try:
        market_data.get_history(instruments.NIFTY, 1, date(2026, 1, 1), date(2026, 3, 31))
    except market_data.DataFetchError:
        pass
    assert len(market_data.load_cached(instruments.NIFTY, 1)) == 1
