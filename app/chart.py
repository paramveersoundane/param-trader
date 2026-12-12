"""Plotly chart builder, reused by the Streamlit pages."""
import math

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots


def _day_tick_positions(index: pd.DatetimeIndex, max_ticks: int = 14) -> np.ndarray:
    """Positions of the first candle of each trading day, thinned to about max_ticks."""
    first = np.flatnonzero(~pd.Series(index.date).duplicated().to_numpy())
    step = max(1, math.ceil(len(first) / max_ticks))
    return first[::step]


def build_figure(
    view: pd.DataFrame,
    *,
    intraday: bool,
    ema_cols: dict[str, pd.Series],
    atr_series: pd.Series,
    atr_len: int,
    vwap_series: pd.Series | None = None,
    prev_day_levels: bool = False,
    height: int = 720,
) -> go.Figure:
    """Candles + overlays on top, ATR below. `view` and all series share the same index."""
    # Category axis: every candle sits right next to the previous one, so weekends, holidays and
    # overnight gaps take no space. (Plotly's date "rangebreaks" misplaced candles, so we avoid them.)
    fmt = "%Y-%m-%d %H:%M" if intraday else "%Y-%m-%d"
    x = view.index.strftime(fmt).tolist()

    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True, row_heights=[0.78, 0.22], vertical_spacing=0.03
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
        ),
        row=1,
        col=1,
    )
    for name, series in ema_cols.items():
        fig.add_trace(
            go.Scatter(x=x, y=series.values, name=name, mode="lines", line=dict(width=1.3)),
            row=1,
            col=1,
        )
    if vwap_series is not None and vwap_series.notna().any():
        fig.add_trace(
            go.Scatter(
                x=x, y=vwap_series.values, name="VWAP", mode="lines",
                line=dict(width=1.3, dash="dot"),
            ),
            row=1,
            col=1,
        )
    fig.add_trace(
        go.Scatter(x=x, y=atr_series.values, name=f"ATR({atr_len})", mode="lines"),
        row=2,
        col=1,
    )

    if prev_day_levels and intraday:
        daily = view.groupby(view.index.date).agg(high=("high", "max"), low=("low", "min"))
        if len(daily) >= 2:
            prev = daily.iloc[-2]
            fig.add_hline(
                y=prev["high"], line_dash="dash", line_width=1, row=1, col=1,
                annotation_text=f"Prev day high {prev['high']:.2f}", annotation_position="top left",
            )
            fig.add_hline(
                y=prev["low"], line_dash="dash", line_width=1, row=1, col=1,
                annotation_text=f"Prev day low {prev['low']:.2f}", annotation_position="bottom left",
            )

    ticks = _day_tick_positions(view.index)
    fig.update_xaxes(
        type="category",
        tickmode="array",
        tickvals=[x[i] for i in ticks],
        ticktext=[view.index[i].strftime("%d %b") for i in ticks],
        tickangle=0,
        showgrid=True,
    )

    fig.update_layout(
        height=height,
        xaxis_rangeslider_visible=False,
        hovermode="x unified",
        margin=dict(l=10, r=10, t=30, b=10),
        legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="left", x=0),
    )
    fig.update_yaxes(title_text="Price", row=1, col=1)
    fig.update_yaxes(title_text="ATR (pts)", row=2, col=1)
    return fig
