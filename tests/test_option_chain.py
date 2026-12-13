from core.option_chain import analyze_chain, atm_window


def _chain():
    return {f"{k}.000000": {"ce": {"last_price": 100, "previous_close_price": 90, "oi": 1}, "pe": {}}
            for k in range(25700, 26250, 50)}


def test_five_strikes_with_atm_in_the_middle():
    rows = atm_window(25941.95, _chain())
    assert [r["strike"] for r in rows] == [25850, 25900, 25950, 26000, 26050]
    assert [r["atm"] for r in rows] == [False, False, True, False, False]
    assert rows[0]["ce_change"] == 10 and rows[0]["pe_ltp"] is None


def test_window_stays_five_wide_at_the_edge():
    assert len(atm_window(20000, _chain())) == 5


def test_analyze_chain_calculates_max_pain_and_oi_levels():
    oc = {
        "100": {"ce": {"oi": 20}, "pe": {"oi": 100}},
        "105": {"ce": {"oi": 120}, "pe": {"oi": 80}},
        "110": {"ce": {"oi": 100}, "pe": {"oi": 10}},
        "115": {"ce": {"oi": 200}, "pe": {"oi": 0}},
        "not-a-strike": {"ce": {"oi": 1}, "pe": {"oi": 1}},
    }

    result = analyze_chain(105, oc, levels_count=2)

    assert result["max_pain"] == 105
    assert result["support"] == [
        {"strike": 100.0, "oi": 100.0},
        {"strike": 105.0, "oi": 80.0},
    ]
    assert result["resistance"] == [
        {"strike": 115.0, "oi": 200.0},
        {"strike": 105.0, "oi": 120.0},
    ]


def test_analyze_chain_handles_missing_or_invalid_open_interest():
    assert analyze_chain(100, {"100": {"ce": {"oi": None}, "pe": {}}}) == {
        "max_pain": None,
        "support": [],
        "resistance": [],
    }
