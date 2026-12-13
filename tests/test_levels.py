import pandas as pd
import pytest

from core import levels


@pytest.fixture
def sample_view():
    index = pd.DatetimeIndex([
        "2026-12-10 09:15", "2026-12-10 09:20", "2026-12-10 09:25",
        "2026-12-10 09:30", "2026-12-10 09:35", "2026-12-10 09:40",
        "2026-12-10 09:45", "2026-12-10 09:50",
        "2026-12-11 09:15", "2026-12-11 09:20", "2026-12-11 09:25",
        "2026-12-11 09:30", "2026-12-11 09:35", "2026-12-11 09:40",
        "2026-12-11 09:45", "2026-12-11 09:50", "2026-12-11 09:55",
        "2026-12-11 10:00",
    ], tz="Asia/Kolkata")
    close = [
        100, 103, 101, 105, 102, 104, 103, 101,
        110, 108, 112, 109, 114, 111, 110, 107, 109, 111,
    ]
    return pd.DataFrame({
        "open": close,
        "high": [value + 1 for value in close],
        "low": [value - 1 for value in close],
        "close": close,
        "volume": 100,
    }, index=index)


def test_levels_persist_and_reload_by_symbol(tmp_path, monkeypatch):
    monkeypatch.setattr(levels.settings, "DATA_DIR", tmp_path)
    rows = [{
        "enabled": True,
        "label": "Resistance A",
        "price": 125.5,
        "type": "Resistance",
        "color": "#112233",
    }]
    saved = levels.save_levels("NIFTY", rows)
    loaded = levels.load_levels("nifty")
    pd.testing.assert_frame_equal(saved, loaded)
    assert levels.levels_path("nifty").name == "levels_nifty.json"


def test_normalization_skips_empty_editor_rows_and_rejects_bad_prices():
    result = levels.normalize_levels(pd.DataFrame([
        {"enabled": True, "label": "", "price": None, "type": "Resistance", "color": ""},
        {"enabled": True, "label": "Support A", "price": 99, "type": "Support",
         "color": "#26a69a"},
    ]))
    assert len(result) == 1
    with pytest.raises(ValueError, match="positive finite"):
        levels.normalize_levels([{
            "enabled": True, "label": "Bad", "price": float("inf"),
            "type": "Resistance", "color": "#ef5350",
        }])


def test_level_type_color_and_symbol_are_validated():
    with pytest.raises(ValueError, match="type must"):
        levels.normalize_levels([{
            "enabled": True, "label": "Bad", "price": 100, "type": "Other",
            "color": "#ef5350",
        }])
    with pytest.raises(ValueError, match="color"):
        levels.normalize_levels([{
            "enabled": True, "label": "Bad", "price": 100, "type": "Support",
            "color": "red",
        }])
    with pytest.raises(ValueError, match="Invalid symbol"):
        levels.levels_path("../nifty")


def test_suggestions_cover_previous_day_swings_and_round_numbers(sample_view):
    candidates = levels.suggest_levels(sample_view, last_price=111, round_step=100)
    labels = {row["label"] for row in candidates}
    assert "Previous day high" in labels
    assert "Previous day low" in labels
    assert any(label.startswith("Swing high") for label in labels)
    assert any(label.startswith("Swing low") for label in labels)
    assert any(label.startswith("Round ") for label in labels)
    assert all(row["selected"] is False for row in candidates)


def test_merge_levels_skips_duplicates_but_keeps_both_types():
    from core.levels import empty_levels, merge_levels
    row = {"enabled": True, "label": "R", "price": 25000.0, "type": "Resistance", "color": "#ef5350"}
    levels, added = merge_levels(empty_levels(), [row, row, {**row, "type": "Support"}])
    assert added == 2 and len(levels) == 2
