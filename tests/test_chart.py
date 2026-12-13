import pandas as pd

from app.chart import _category_labels, build_figure


def _view():
    index = pd.DatetimeIndex([
        "2026-12-10 09:15",
        "2026-12-10 09:20",
        "2026-12-11 09:15",
        "2026-12-11 09:20",
    ], tz="Asia/Kolkata")
    return pd.DataFrame({
        "open": [25000, 25010, 25100, 25110],
        "high": [25020, 25030, 25120, 25130],
        "low": [24990, 25000, 25090, 25100],
        "close": [25010, 25020, 25110, 25120],
        "volume": [100, 120, 110, 130],
    }, index=index)


def test_chart_uses_unique_category_labels_crosshair_and_formatted_price_axis():
    view = _view()
    figure = build_figure(
        view,
        intraday=True,
        panels=[{"title": "Volume", "series": view["volume"], "kind": "bar"}],
    )
    categories = list(figure.layout.xaxis.categoryarray)
    assert len(categories) == len(set(categories)) == len(view)
    assert categories[0].startswith("10 Dec 09:15")
    assert categories[2].startswith("11 Dec 09:15")
    assert figure.layout.xaxis.type == "category"
    assert figure.layout.xaxis.tickmode == "auto"
    assert figure.layout.xaxis.showspikes is True
    assert figure.layout.xaxis.spikemode == "across"
    assert figure.layout.xaxis.spikedash == "dot"
    assert figure.layout.xaxis.spikesnap == "cursor"
    assert figure.layout.hovermode == "x"
    assert figure.layout.yaxis.tickformat == ",.0f"
    assert not figure.layout.xaxis.rangebreaks
    assert "%{open:,.2f}" in figure.data[0].hovertemplate


def test_chart_adds_only_requested_indicator_panes_and_supports_premium_precision():
    view = _view()
    figure = build_figure(
        view,
        intraday=False,
        price_decimals=2,
        panels=[
            {"title": "RSI", "series": pd.Series([50, 55, 60, 65], index=view.index)},
            {"title": "Volume", "series": view["volume"], "kind": "bar"},
        ],
    )
    assert len(figure.data) == 3
    assert figure.layout.yaxis.tickformat == ",.2f"
    assert figure.layout.yaxis2.title.text == "RSI"
    assert figure.layout.yaxis3.title.text == "Volume"
    assert figure.layout.yaxis3.tickformat == ",.0f"


def test_intraday_axis_category_labels_include_year_for_long_ranges():
    index = pd.DatetimeIndex([
        "2025-01-02 09:15",
        "2026-01-05 09:15",
    ], tz="Asia/Kolkata")
    labels = _category_labels(index, intraday=True)
    assert labels[0].startswith("02 Jan 2025")
    assert labels[1].startswith("05 Jan 2026")
    assert len(labels) == len(set(labels))


def test_price_levels_draw_only_enabled_lines_with_exact_price_labels():
    figure = build_figure(
        _view(),
        intraday=True,
        price_levels=[
            {"enabled": True, "label": "Resistance", "price": 25010.25, "color": "#ef5350"},
            {"enabled": False, "label": "Disabled", "price": 25100, "color": "#26a69a"},
        ],
    )
    assert len(figure.layout.shapes) == 1
    assert figure.layout.annotations[0].text == "Resistance 25,010.25"


def test_comparison_option_pane_draws_aligned_premium_candles():
    view = _view()
    premium = pd.DataFrame(
        {
            "open": [100.1, 101.2, 102.3, 103.4],
            "high": [101.0, 102.0, 103.0, 104.0],
            "low": [99.5, 100.5, 101.5, 102.5],
            "close": [100.7, 101.8, 102.9, 103.8],
        },
        index=view.index,
    )
    figure = build_figure(
        view,
        intraday=True,
        panels=[{
            "title": "Option premium",
            "name": "NIFTY option",
            "candles": premium,
            "decimals": 2,
        }],
    )
    assert len(figure.data) == 2
    assert figure.data[1].type == "candlestick"
    assert list(figure.data[1].x) == list(figure.data[0].x)
    assert figure.layout.yaxis2.tickformat == ",.2f"


def test_vwap_label_can_identify_option_volume():
    view = _view()
    figure = build_figure(
        view,
        intraday=True,
        vwap_series=view["close"],
        vwap_name="VWAP (option volume)",
        price_decimals=2,
    )

    assert figure.data[1].name == "VWAP (option volume)"
    assert "VWAP (option volume)" in figure.data[1].hovertemplate
