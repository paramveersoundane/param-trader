"""Plotly chart builder, reused by the Streamlit pages."""
import math
from collections.abc import Mapping, Sequence

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots


def _category_labels(index: pd.DatetimeIndex, intraday: bool) -> list[str]:
    if not intraday:
        return index.strftime("%Y-%m-%d").tolist()

    use_year = bool(len(index) and (index[-1] - index[0]).days > 365)
    labels: list[str] = []
    seen: set[str] = set()
    previous_day = None
    day_number = -1
    for timestamp in index:
        day = timestamp.date()
        if day != previous_day:
            day_number += 1
            date_format = "%d %b %Y" if use_year else "%d %b"
            label = f"{timestamp:{date_format}} {timestamp:%H:%M}"
            if label in seen:
                label = f"{timestamp:%Y-%m-%d %H:%M}"
            previous_day = day
        else:
            token = "".join(
                "\u200b" if day_number & (1 << bit) else "\u2060"
                for bit in range(max(1, day_number.bit_length()))
            )
            label = timestamp.strftime("%H:%M") + "\u2063" + token
        if label in seen:
            label = f"{timestamp:%Y-%m-%d %H:%M}"
        seen.add(label)
        labels.append(label)
    return labels


def _day_tick_positions(index: pd.DatetimeIndex, max_ticks: int = 14) -> np.ndarray:
    """Positions of the first candle of each trading day, thinned to about max_ticks."""
    first = np.flatnonzero(~pd.Series(index.date).duplicated().to_numpy())
    step = max(1, math.ceil(len(first) / max_ticks))
    return first[::step]


def build_figure(
    view: pd.DataFrame,
    *,
    intraday: bool,
    ema_cols: Mapping[str, pd.Series] | None = None,
    atr_series: pd.Series | None = None,
    atr_len: int = 14,
    vwap_series: pd.Series | None = None,
    vwap_name: str = "VWAP (index volume)",
    prev_day_levels: bool = False,
    height: int = 720,
    overlay_series: Mapping[str, pd.Series] | None = None,
    panels: Sequence[dict] | None = None,
    price_levels: Sequence[dict] | None = None,
    price_decimals: int = 0,
) -> go.Figure:
    """Draw price overlays and only the requested indicator panes."""
    x = _category_labels(view.index, intraday)
    selected_panels = list(panels) if panels is not None else []
    if panels is None and atr_series is not None:
        selected_panels.append({
            "title": "ATR (pts)",
            "series": atr_series,
            "name": f"ATR({atr_len})",
        })

    pane_count = len(selected_panels)
    heights = [0.7] + ([0.3 / pane_count] * pane_count if pane_count else [])
    fig = make_subplots(
        rows=1 + pane_count,
        cols=1,
        shared_xaxes=True,
        row_heights=heights,
        vertical_spacing=0.045 if pane_count else 0,
    )
    fig.add_trace(
        go.Candlestick(
            x=x,
            open=view["open"],
            high=view["high"],
            low=view["low"],
            close=view["close"],
            name="Price",
            increasing_line_color="#26a69a",
            decreasing_line_color="#ef5350",
            hovertemplate=(
                "%{x}<br>Open: %{open:,.2f}<br>High: %{high:,.2f}"
                "<br>Low: %{low:,.2f}<br>Close: %{close:,.2f}<extra></extra>"
            ),
        ),
        row=1,
        col=1,
    )
    for series_group in (ema_cols or {}, overlay_series or {}):
        for name, series in series_group.items():
            fig.add_trace(
                go.Scatter(
                    x=x,
                    y=series.to_numpy(),
                    name=name,
                    mode="lines",
                    line=dict(width=1.3),
                    hovertemplate=f"{name}: %{{y:,.{price_decimals}f}}<extra></extra>",
                ),
                row=1,
                col=1,
            )
    if vwap_series is not None and vwap_series.notna().any():
        fig.add_trace(
            go.Scatter(
                x=x,
                y=vwap_series.to_numpy(),
                name=vwap_name,
                mode="lines",
                line=dict(width=1.3, dash="dot"),
                hovertemplate=f"{vwap_name}: %{{y:,.2f}}<extra></extra>",
            ),
            row=1,
            col=1,
        )

    for row, panel in enumerate(selected_panels, start=2):
        candles = panel.get("candles")
        if isinstance(candles, pd.DataFrame):
            fig.add_trace(
                go.Candlestick(
                    x=x,
                    open=candles["open"],
                    high=candles["high"],
                    low=candles["low"],
                    close=candles["close"],
                    name=panel.get("name", panel["title"]),
                    increasing_line_color="#26a69a",
                    decreasing_line_color="#ef5350",
                    hovertemplate=(
                        "%{x}<br>Open: %{open:,.2f}<br>High: %{high:,.2f}"
                        "<br>Low: %{low:,.2f}<br>Close: %{close:,.2f}<extra></extra>"
                    ),
                ),
                row=row,
                col=1,
            )
            continue
        series = panel["series"]
        series_map = series.to_frame(name=panel.get("name", panel["title"])) if isinstance(
            series, pd.Series
        ) else series
        for name in series_map.columns:
            values = series_map[name]
            is_bar = panel.get("kind") == "bar" or name.lower() in {"histogram", "volume"}
            trace_args = dict(
                x=x,
                y=values.to_numpy(),
                name=panel.get("name", name) if len(series_map.columns) == 1 else name,
                hovertemplate=f"%{{fullData.name}}: %{{y:,.{panel.get('decimals', 2)}f}}<extra></extra>",
            )
            if is_bar:
                trace = go.Bar(**trace_args)
            else:
                trace = go.Scatter(mode="lines", line=dict(width=1.3), **trace_args)
            fig.add_trace(trace, row=row, col=1)

    if prev_day_levels and intraday:
        daily = view.groupby(view.index.date).agg(high=("high", "max"), low=("low", "min"))
        if len(daily) >= 2:
            previous = daily.iloc[-2]
            fig.add_hline(
                y=previous["high"],
                line_dash="dash",
                line_width=1,
                annotation_text=f"Prev day high {previous['high']:,.2f}",
                annotation_position="top left",
                row=1,
                col=1,
            )
            fig.add_hline(
                y=previous["low"],
                line_dash="dash",
                line_width=1,
                annotation_text=f"Prev day low {previous['low']:,.2f}",
                annotation_position="bottom left",
                row=1,
                col=1,
            )

    for level in price_levels or ():
        if not level.get("enabled", True):
            continue
        price = float(level["price"])
        label = str(level.get("label", "Level"))
        color = str(level.get("color", "#888888"))
        # Support sits dashed with its label below, so it never hides a resistance.
        support = level.get("type") == "Support"
        price_text = f"{price:,.2f}"
        fig.add_hline(
            y=price,
            line_color=color,
            line_width=1.2,
            line_dash="dash" if support else "solid",
            annotation_text=label if price_text in label else f"{label} {price_text}",
            annotation_position="bottom right" if support else "top right",
            row=1,
            col=1,
        )

    fig.update_xaxes(
        type="category",
        categoryorder="array",
        categoryarray=x,
        tickmode="auto",
        nticks=14,
        tickangle=0,
        showgrid=True,
        showspikes=True,
        spikemode="across",
        spikedash="dot",
        spikesnap="cursor",
    )
    # A frame around every pane keeps price and indicators visibly apart.
    frame = dict(showline=True, mirror=True, linewidth=1.5, linecolor="#888888")
    fig.update_xaxes(**frame)
    fig.update_yaxes(**frame)
    fig.update_layout(
        height=height,
        xaxis_rangeslider_visible=False,
        hovermode="x",
        hoverlabel=dict(namelength=-1),
        margin=dict(l=10, r=10, t=30, b=10),
        legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="left", x=0),
    )
    fig.update_yaxes(title_text="Price", tickformat=f",.{price_decimals}f", row=1, col=1)
    for row, panel in enumerate(selected_panels, start=2):
        decimals = panel.get("decimals", 0 if panel.get("kind") == "bar" else 2)
        fig.update_yaxes(
            title_text=panel["title"],
            tickformat=f",.{decimals}f",
            row=row,
            col=1,
        )
    return fig
