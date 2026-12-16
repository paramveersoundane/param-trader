"""Main market-analysis portal rendered by the Streamlit router."""
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from analysis.backtest import (  # noqa: E402
    BacktestResult,
    aggregate_intraday,
    backtest_ema_vwap,
)
from analysis.indicators import (  # noqa: E402
    atr,
    bollinger_bands,
    classic_pivots,
    ema,
    macd,
    opening_range,
    rsi,
    sma,
    supertrend,
    vwap,
)
from analysis.market_prompt import build_dynamic_prompt  # noqa: E402
from app.chart import build_figure  # noqa: E402
from app.interactive_chart import chart_html  # noqa: E402
from app.option_chart import render_option_chart_popout  # noqa: E402
from app.option_panel import option_chain_panel  # noqa: E402
from core import instruments  # noqa: E402
from core.instrument_master import (  # noqa: E402
    InstrumentMasterError,
    fetch_security_master,
    load_security_master,
    option_expiries,
    option_strikes,
    resolve_option_contract,
    restore_india_vix,
    save_india_vix,
)
from core.levels import (  # noqa: E402
    LEVEL_COLORS,
    LEVEL_COLUMNS,
    empty_levels,
    load_levels,
    merge_levels,
    normalize_levels,
    save_levels,
    suggest_levels,
)
from core.market_data import (  # noqa: E402
    DataFetchError,
    align_close,
    cache_age_note,
    cache_path,
    get_history,
    load_cached,
)
from core.option_history import (  # noqa: E402
    fetch_rolling_option_history,
    load_rolling_option_history,
    rolling_option_instrument,
)
from strategies.contracts import StrategyContext  # noqa: E402
from strategies.registry import (  # noqa: E402
    StrategyLoadError,
    available_strategies,
    load_strategy,
)
from strategies.results import (  # noqa: E402
    BacktestResultSaveError,
    format_llm_summary,
    save_backtest_result,
)

def _query_bool(name: str, default: bool) -> bool:
    value = st.query_params.get(name)
    if value is None:
        return default
    return value.lower() in {"1", "true", "yes"}


def _query_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        return max(minimum, min(maximum, int(st.query_params.get(name, default))))
    except (TypeError, ValueError):
        return default


def _query_float(name: str, default: float, minimum: float, maximum: float) -> float:
    try:
        return max(minimum, min(maximum, float(st.query_params.get(name, default))))
    except (TypeError, ValueError):
        return default


def _query_choice(name: str, choices: list[str], default: str) -> str:
    value = st.query_params.get(name, default)
    return value if value in choices else default


popout = _query_bool("popout", False)
top_padding = ".35rem" if popout else "3rem"
st.markdown(
    f"<style>.block-container{{padding:{top_padding} .75rem .5rem;max-width:none}}"
    + ("header[data-testid='stHeader']{display:none}" if popout else "")
    + "</style>",
    unsafe_allow_html=True,
)
if _query_bool("option_chart", False):
    render_option_chart_popout()
    st.stop()

vix_restore_error = None
try:
    restore_india_vix()
except InstrumentMasterError as exc:
    vix_restore_error = str(exc)
header_slot = st.container()


@st.cache_data(show_spinner=False)
def read_cache(symbol: str, interval: str, file_mtime: float):
    """Read the CSV cache; file_mtime in the key refreshes it when new data is saved."""
    inst = instruments.get(symbol)
    return load_cached(inst, "D" if interval == "D" else int(interval))


@st.cache_data(show_spinner=False, max_entries=6)
def three_minute_bars(file_path: str, file_mtime: float, _candles: pd.DataFrame):
    """Convert once per saved file; reruns reuse the result."""
    return aggregate_intraday(_candles, 3)


def _set_level_session(symbol: str, levels: pd.DataFrame) -> None:
    st.session_state[f"levels_base_{symbol}"] = levels.copy()
    st.session_state[f"levels_saved_{symbol}"] = levels.copy()
    # A new editor key discards edits still held by the old table widget.
    version_key = f"levels_version_{symbol}"
    st.session_state[version_key] = st.session_state.get(version_key, 0) + 1


def _remember_levels(symbol: str, levels: pd.DataFrame) -> None:
    history = st.session_state.setdefault(f"levels_history_{symbol}", [])
    history.append(levels.copy())
    del history[:-30]


def _undo_levels(symbol: str) -> None:
    history = st.session_state.get(f"levels_history_{symbol}")
    if not history:
        return
    try:
        _set_level_session(symbol, save_levels(symbol, history[-1]))
        history.pop()
        st.session_state["levels_action_message"] = "Undid the last change."
    except (OSError, ValueError) as exc:
        st.session_state["levels_action_error"] = str(exc)


def _clear_levels(symbol: str) -> None:
    try:
        _remember_levels(symbol, load_levels(symbol))
        _set_level_session(symbol, save_levels(symbol, empty_levels()))
        st.session_state["levels_action_message"] = "Cleared all levels. Undo brings them back."
    except (OSError, ValueError) as exc:
        st.session_state["levels_action_error"] = str(exc)


def _add_quick_level(symbol: str, level_type: str, price_key: str) -> None:
    try:
        price = float(st.session_state[price_key])
        current = load_levels(symbol)
        addition = pd.DataFrame([{
            "enabled": True,
            "label": f"{level_type} {price:,.2f}",
            "price": price,
            "type": level_type,
            "color": LEVEL_COLORS[level_type],
        }])
        merged, added = merge_levels(current, addition)
        if added:
            _remember_levels(symbol, current)
            _set_level_session(symbol, save_levels(symbol, merged))
            message = f"Added {level_type.lower()} at {price:,.2f}."
        else:
            message = f"There is already a {level_type.lower()} at {price:,.2f}."
        st.session_state["levels_action_message"] = message
        st.session_state["levels_action_error"] = ""
    except (OSError, ValueError) as exc:
        st.session_state["levels_action_error"] = str(exc)


def _add_selected_suggestions(symbol: str) -> None:
    suggestions = st.session_state.get(f"level_suggestions_current_{symbol}")
    if not isinstance(suggestions, pd.DataFrame):
        st.session_state["levels_action_error"] = "Generate suggestions before adding them."
        return
    selected = suggestions[suggestions["selected"].fillna(False)]
    if selected.empty:
        st.session_state["levels_action_message"] = "No suggested levels selected."
        return
    try:
        current = load_levels(symbol)
        additions = selected.drop(columns=["selected"])
        merged, added = merge_levels(current, additions)
        if added:
            _remember_levels(symbol, current)
            _set_level_session(symbol, save_levels(symbol, merged))
        st.session_state.pop(f"level_suggestions_base_{symbol}", None)
        st.session_state.pop(f"level_suggestions_current_{symbol}", None)
        st.session_state.pop(f"level_suggestions_editor_{symbol}", None)
        st.session_state["levels_action_message"] = (
            f"Added {added} suggested level(s)."
        )
        st.session_state["levels_action_error"] = ""
    except (OSError, ValueError) as exc:
        st.session_state["levels_action_error"] = str(exc)


with st.sidebar:
    symbols = sorted(instruments.INSTRUMENTS)
    symbol_default = _query_choice("symbol", symbols, "nifty")
    symbol = st.selectbox("Instrument", symbols, index=symbols.index(symbol_default))
    interval_choices = ["1", "5", "15", "25", "60", "D"]
    interval_default = _query_choice("interval", interval_choices, "5")
    interval = st.selectbox("Interval", interval_choices, index=interval_choices.index(interval_default),
                            format_func=lambda v: "Daily" if v == "D" else f"{v} min")
    lookback = st.slider(
        "Lookback (calendar days)", 3, 365, _query_int("lookback", 30, 3, 365)
    )
    st.divider()
    show_ema = st.checkbox("EMA", value=_query_bool("show_ema", True))
    ema_fast = st.number_input("EMA fast", 2, 200, _query_int("ema_fast", 9, 2, 200))
    ema_slow = st.number_input("EMA slow", 2, 400, _query_int("ema_slow", 21, 2, 400))
    show_sma = st.checkbox("SMA", value=_query_bool("show_sma", False))
    sma_len = st.number_input("SMA length", 2, 400, _query_int("sma_len", 20, 2, 400))
    show_bollinger = st.checkbox("Bollinger Bands", value=_query_bool("show_bollinger", False))
    bollinger_len = st.number_input(
        "Bollinger length", 2, 200, _query_int("bollinger_len", 20, 2, 200)
    )
    bollinger_deviations = st.number_input(
        "Bollinger deviations", 0.1, 5.0,
        _query_float("bollinger_deviations", 2.0, 0.1, 5.0), 0.1
    )
    show_supertrend = st.checkbox("Supertrend", value=_query_bool("show_supertrend", False))
    supertrend_len = st.number_input(
        "Supertrend length", 2, 100, _query_int("supertrend_len", 10, 2, 100)
    )
    supertrend_multiplier = st.number_input(
        "Supertrend multiplier", 0.1, 10.0,
        _query_float("supertrend_multiplier", 3.0, 0.1, 10.0), 0.1
    )
    st.divider()
    show_volume = st.checkbox("Volume pane", value=_query_bool("show_volume", False))
    show_rsi = st.checkbox("RSI pane", value=_query_bool("show_rsi", False))
    rsi_len = st.number_input("RSI length", 2, 100, _query_int("rsi_len", 14, 2, 100))
    show_macd = st.checkbox("MACD pane", value=_query_bool("show_macd", False))
    macd_slow = st.number_input("MACD slow", 3, 200, _query_int("macd_slow", 26, 3, 200))
    macd_fast = st.number_input("MACD fast", 2, 100, _query_int("macd_fast", 12, 2, 100))
    macd_signal = st.number_input(
        "MACD signal", 2, 100, _query_int("macd_signal", 9, 2, 100)
    )
    show_atr = st.checkbox("ATR pane", value=_query_bool("show_atr", False))
    atr_len = st.number_input("ATR length", 2, 100, _query_int("atr_len", 14, 2, 100))
    st.divider()
    show_vwap = st.checkbox(
        "VWAP (index volume)", value=_query_bool("show_vwap", interval != "D")
    )
    show_prev = st.checkbox(
        "Previous day high / low (intraday)", value=_query_bool("show_prev", False)
    )
    show_levels = st.checkbox(
        "Saved price levels", value=_query_bool("show_levels", True)
    )
    show_pivots = st.checkbox(
        "Classic pivot points", value=_query_bool("show_pivots", False)
    )
    show_opening_range = st.checkbox(
        "Opening range (first 15 min)", value=_query_bool("show_opening_range", False)
    )
    show_option_chain = st.checkbox(
        "Option chain (Nifty)", value=_query_bool("show_option_chain", True)
    )
    st.divider()
    if instruments.VIX is not None:
        show_vix = st.checkbox("India VIX pane", value=_query_bool("show_vix", False))
        fetch_vix_clicked = st.button("Fetch / update India VIX", width="stretch")
    else:
        show_vix = False
        fetch_vix_clicked = False
        st.caption("Fetch the Dhan instrument list to resolve India VIX.")
    fetch_master_clicked = st.button("Fetch Dhan instrument list", width="stretch")
    fetch_clicked = st.button("Fetch / update from Dhan", width="stretch")
    compare_option = st.checkbox(
        "Compare option premium",
        value=_query_bool("compare_option", False),
        disabled=symbol != "nifty",
    )
    run_option_backtest = st.checkbox(
        "Backtest selected option (3-minute EMA/VWAP)",
        value=False,
        disabled=symbol != "nifty",
    )
    if run_option_backtest:
        st.caption(
            "Long-only option premium: EMA(9/21) cross above VWAP, "
            "1×ATR(14) stop, 2R target; no overnight positions."
        )
        slippage_bps = st.number_input(
            "Slippage (bps per side)", min_value=0.0, max_value=100.0,
            value=20.0, step=0.5,
            help=(
                "Adverse execution cost applied on entry and exit. 1 bp is 0.01% "
                "of the option premium. 0 means no slippage; fees are separate."
            ),
        )
        fee_bps = st.number_input(
            "Fees (bps per side)", min_value=0.0, max_value=100.0,
            value=0.0, step=0.5,
        )
    else:
        slippage_bps = 0.0
        fee_bps = 0.0
    if symbol != "nifty":
        compare_option = False
        run_option_backtest = False
        st.caption("Option comparison is available with the Nifty index chart.")
    option_expiry = None
    option_strike = None
    option_type = _query_choice("option_type", ["CE", "PE"], "CE")
    option_master = None
    fetch_option_clicked = False
    if compare_option or run_option_backtest:
        try:
            option_master = load_security_master()
            if option_master is None:
                st.caption("Fetch the Dhan instrument list to resolve option contracts.")
            else:
                expiries = [
                    expiry for expiry in option_expiries(option_master)
                    if expiry >= date.today()
                ]
                if expiries:
                    expiry_values = [value.isoformat() for value in expiries]
                    expiry_default = _query_choice(
                        "option_expiry", expiry_values, expiry_values[0]
                    )
                    expiry_text = st.selectbox(
                        "Option expiry",
                        expiry_values,
                        index=expiry_values.index(expiry_default),
                    )
                    option_expiry = date.fromisoformat(expiry_text)
                    strikes = option_strikes(option_master, option_expiry)
                    if strikes:
                        strike_values = [str(value) for value in strikes]
                        strike_default = _query_choice(
                            "option_strike", strike_values, strike_values[len(strike_values) // 2]
                        )
                        option_strike = float(st.selectbox(
                            "Option strike",
                            strike_values,
                            index=strike_values.index(strike_default),
                        ))
                        option_type = st.selectbox(
                            "Option type", ["CE", "PE"], index=["CE", "PE"].index(option_type)
                        )
                        fetch_option_clicked = st.button(
                            "Fetch option 1-minute data"
                            if run_option_backtest and not compare_option
                            else "Fetch option candles",
                            width="stretch",
                            disabled=interval == "D" and compare_option and not run_option_backtest,
                        )
                        if interval == "D" and compare_option and not run_option_backtest:
                            st.caption("Option comparison requires an intraday index interval.")
                    else:
                        st.info("No option strikes for this expiry in the cached master.")
                else:
                    st.info("No upcoming option expiries found in the cached Dhan instrument list.")
        except (InstrumentMasterError, ValueError) as exc:
            st.error(f"Could not read option contracts: {exc}")

if vix_restore_error:
    st.sidebar.error(f"Could not restore India VIX metadata: {vix_restore_error}")

if st.session_state.get("instrument_master_message"):
    st.sidebar.success(st.session_state.pop("instrument_master_message"))

iv = "D" if interval == "D" else int(interval)
intraday = interval != "D"

if fetch_master_clicked:
    with st.spinner("Fetching Dhan's instrument list..."):
        try:
            master = fetch_security_master()
            vix_instrument = instruments.india_vix_from_master(master)
            save_india_vix(vix_instrument)
            st.session_state["instrument_master_message"] = (
                f"India VIX resolved from Dhan's master "
                f"(ID {vix_instrument.security_id}, {vix_instrument.exchange_segment})."
            )
            st.rerun()
        except (InstrumentMasterError, ValueError) as exc:
            st.sidebar.error(f"Instrument list fetch failed: {exc}")

option_contract = None
if (compare_option or run_option_backtest) and option_master is not None \
        and option_expiry is not None \
        and option_strike is not None:
    try:
        option_contract = resolve_option_contract(
            option_master,
            option_expiry,
            option_strike,
            option_type,
        )
    except InstrumentMasterError as exc:
        st.sidebar.error(f"Option contract unavailable: {exc}")
    else:
        if option_expiry < date.today():
            st.sidebar.warning(
                f"{option_contract.name} has expired. Existing local candles can be analyzed, "
                "but this page does not fetch expired contracts."
            )
        if fetch_option_clicked and option_expiry >= date.today():
            with st.spinner("Fetching option candles from Dhan..."):
                today = date.today()
                fetch_intervals = []
                if compare_option and iv != "D":
                    fetch_intervals.append(iv)
                if run_option_backtest:
                    fetch_intervals.append(1)
                updated_intervals = []
                for fetch_interval in sorted(set(fetch_intervals)):
                    try:
                        option_data = get_history(
                            option_contract,
                            fetch_interval,
                            today - timedelta(days=lookback),
                            today,
                        )
                    except DataFetchError as exc:
                        st.sidebar.error(
                            f"Option {fetch_interval}-minute fetch failed: {exc}"
                        )
                    else:
                        if option_data.empty:
                            st.sidebar.warning(
                                f"Dhan returned no {fetch_interval}-minute candles "
                                f"for {option_contract.name}."
                            )
                        else:
                            updated_intervals.append(fetch_interval)
                if updated_intervals:
                    st.cache_data.clear()
                    labels = ", ".join(f"{value}m" for value in updated_intervals)
                    st.sidebar.success(
                        f"Option cache updated for {option_contract.name} ({labels})."
                    )

vix_instrument = instruments.VIX
if fetch_vix_clicked and vix_instrument is not None:
    start = date.today() - timedelta(days=lookback)
    end = date.today()
    if interval == "D":
        try:
            vix_daily = get_history(vix_instrument, "D", start, end)
        except DataFetchError as exc:
            st.sidebar.error(f"India VIX daily fetch failed: {exc}")
        else:
            if vix_daily.empty:
                st.sidebar.info("Dhan returned no daily India VIX candles for this range.")
            else:
                st.sidebar.success("India VIX daily cache updated.")
    else:
        intraday_error = None
        try:
            vix_intraday = get_history(vix_instrument, iv, start, end)
        except DataFetchError as exc:
            intraday_error = exc
            vix_intraday = load_cached(vix_instrument, iv)
        if vix_intraday is not None and not vix_intraday.empty:
            if intraday_error:
                st.sidebar.warning(
                    f"Intraday update failed; using cached India VIX intraday data: {intraday_error}"
                )
            else:
                st.sidebar.success("India VIX intraday cache updated.")
        else:
            if intraday_error is None:
                intraday_error = DataFetchError("Dhan returned no intraday VIX candles.")
            try:
                vix_daily = get_history(vix_instrument, "D", start, end)
            except DataFetchError as exc:
                st.sidebar.error(
                    f"Intraday India VIX unavailable ({intraday_error}); "
                    f"daily fallback also failed: {exc}"
                )
            else:
                if vix_daily.empty:
                    st.sidebar.error(
                        f"Intraday India VIX unavailable ({intraday_error}); "
                        "the daily fallback returned no candles."
                    )
                else:
                    st.sidebar.warning(
                        "Intraday India VIX unavailable; daily VIX was cached as a fallback."
                    )

if show_macd and int(macd_fast) >= int(macd_slow):
    st.sidebar.error("MACD fast length must be less than the slow length.")
    show_macd = False

inst = instruments.get(symbol)
interval_text = "daily" if interval == "D" else f"{interval}-minute"

if fetch_clicked:
    with st.spinner("Fetching from Dhan..."):
        try:
            today = date.today()
            get_history(inst, iv, today - timedelta(days=lookback), today)
            st.cache_data.clear()
            st.sidebar.success("Cache updated.")
        except DataFetchError as exc:
            st.sidebar.error(f"Fetch failed: {exc}")
        except Exception as exc:  # noqa: BLE001
            st.sidebar.error(f"Error: {exc}")

path = cache_path(inst, iv)
mtime = path.stat().st_mtime if path.exists() else 0.0
full = read_cache(symbol, interval, mtime)

if full is None or full.empty:
    st.info(f"No cached {interval_text} data for {inst.name} yet. Click **Fetch / update from Dhan** "
            f"in the sidebar, or run: python scripts/fetch_history.py --interval {interval} --days {lookback}")
    st.stop()

level_base_key = f"levels_base_{symbol}"
level_saved_key = f"levels_saved_{symbol}"
level_load_error = None
if level_base_key not in st.session_state:
    try:
        initial_levels = load_levels(symbol)
    except (OSError, ValueError) as exc:
        initial_levels = empty_levels()
        level_load_error = str(exc)
    st.session_state[level_base_key] = initial_levels.copy()
    st.session_state[level_saved_key] = initial_levels.copy()
levels_for_chart = st.session_state[level_saved_key]
if level_load_error:
    st.error(f"Could not load saved levels: {level_load_error}")

# Indicators use the whole cache so they are warmed up, then we trim to the lookback.
ema_cols_full = {}
if show_ema:
    ema_cols_full = {
        f"EMA {ema_fast}": ema(full["close"], int(ema_fast)),
        f"EMA {ema_slow}": ema(full["close"], int(ema_slow)),
    }
overlay_full = {}
if show_sma:
    overlay_full[f"SMA {sma_len}"] = sma(full["close"], int(sma_len))
if show_bollinger:
    middle, upper, lower = bollinger_bands(
        full["close"], int(bollinger_len), float(bollinger_deviations)
    )
    overlay_full.update({
        f"BB middle ({bollinger_len})": middle,
        f"BB upper ({bollinger_len}, {bollinger_deviations:g})": upper,
        f"BB lower ({bollinger_len}, {bollinger_deviations:g})": lower,
    })
if show_supertrend:
    overlay_full["Supertrend"] = supertrend(
        full, int(supertrend_len), float(supertrend_multiplier)
    )["supertrend"]

atr_full = atr(full, int(atr_len))
vwap_full = vwap(full) if (show_vwap and intraday) else None
opening_full = opening_range(full) if (show_opening_range and intraday) else None
if opening_full is not None:
    overlay_full["Opening range high"] = opening_full["high"]
    overlay_full["Opening range low"] = opening_full["low"]
macd_full = macd(full["close"], int(macd_fast), int(macd_slow), int(macd_signal)) \
    if show_macd else None

cutoff = full.index[-1] - pd.Timedelta(days=lookback)
mask = full.index >= cutoff
view = full[mask]
ema_cols = {k: v[mask] for k, v in ema_cols_full.items()}
overlay_cols = {k: v[mask] for k, v in overlay_full.items()}
atr_view = atr_full[mask]
vwap_view = vwap_full[mask] if vwap_full is not None else None
vix_view = None
vix_source = None
if show_vix and vix_instrument is not None and symbol != "india_vix":
    if intraday:
        vix_intraday = load_cached(vix_instrument, iv)
        if vix_intraday is not None and not vix_intraday.empty:
            vix_view = align_close(vix_intraday, view.index)
            vix_source = "intraday"
        else:
            vix_daily = load_cached(vix_instrument, "D")
            if vix_daily is not None and not vix_daily.empty:
                vix_view = align_close(vix_daily, view.index, daily=True)
                vix_source = "daily"
            else:
                st.info(
                    "India VIX is not cached yet. Use **Fetch / update India VIX** in the "
                    "sidebar; no network request is made automatically."
                )
    else:
        vix_daily = load_cached(vix_instrument, "D")
        if vix_daily is not None and not vix_daily.empty:
            vix_view = align_close(vix_daily, view.index, daily=True)
            vix_source = "daily"
        else:
            st.info(
                "No cached daily India VIX data. Use **Fetch / update India VIX** in the sidebar."
            )

option_backtest_result = None
option_backtest_path = None
if run_option_backtest:
    if option_contract is None:
        st.info("Fetch the Dhan instrument list, then select an option contract to backtest.")
    elif option_expiry is None:
        st.info("Select an option expiry, strike, and CE/PE contract in the sidebar.")
    else:
        option_backtest_path = cache_path(option_contract, 1)
        try:
            option_one_minute = load_cached(option_contract, 1)
        except (DataFetchError, OSError, ValueError, pd.errors.ParserError) as exc:
            st.error(f"Could not read the cached one-minute option candles: {exc}")
        else:
            if option_one_minute is None or option_one_minute.empty:
                st.info(
                    f"No one-minute cache for {option_contract.name}. Click **Fetch option "
                    "1-minute data** in the sidebar; no network request is made automatically."
                )
            else:
                try:
                    option_three_minute = aggregate_intraday(option_one_minute, 3)
                    start = option_three_minute.index[-1] - pd.Timedelta(days=lookback)
                    option_backtest_result = backtest_ema_vwap(
                        option_three_minute,
                        start=start,
                        fast=9,
                        slow=21,
                        atr_length=14,
                        reward_risk=2.0,
                        slippage_bps=float(slippage_bps),
                        fee_bps=float(fee_bps),
                    )
                except (IndexError, ValueError) as exc:
                    st.error(f"Could not prepare the option backtest: {exc}")

# Header numbers
last = float(view["close"].iloc[-1])
if intraday:
    day_close = view.groupby(view.index.date)["close"].last()
    prev_close = float(day_close.iloc[-2]) if len(day_close) > 1 else float(view["open"].iloc[0])
else:
    prev_close = float(view["close"].iloc[-2]) if len(view) > 1 else last
change = last - prev_close
atr_now = float(atr_view.iloc[-1])

price_levels = levels_for_chart.to_dict("records") if show_levels else []
daily_pivots = classic_pivots(full)
if show_pivots and intraday:
    price_levels.extend(
        {"label": f"Pivot {name}", "price": value, "color": "#78909c"}
        for name, value in daily_pivots.items()
    )

panels = []
if show_atr:
    panels.append({"title": "ATR (pts)", "name": f"ATR({int(atr_len)})", "series": atr_view})
if show_volume:
    panels.append({
        "title": "Volume",
        "name": "Volume",
        "series": view["volume"],
        "kind": "bar",
        "decimals": 0,
    })
if show_rsi:
    panels.append({
        "title": f"RSI({int(rsi_len)})",
        "name": f"RSI({int(rsi_len)})",
        "series": rsi(full["close"], int(rsi_len))[mask],
        "decimals": 1,
    })
if macd_full is not None:
    panels.append({
        "title": "MACD",
        "series": pd.DataFrame({
            "MACD": macd_full[0][mask],
            "Signal": macd_full[1][mask],
            "Histogram": macd_full[2][mask],
        }),
    })
if vix_view is not None:
    panels.append({
        "title": "India VIX (daily fallback)" if vix_source == "daily" and intraday
        else "India VIX",
        "series": vix_view,
        "decimals": 2,
    })

option_prompt_candles = None
if compare_option and option_contract is not None and intraday:
    try:
        option_full = load_cached(option_contract, iv)
    except (DataFetchError, OSError, ValueError, pd.errors.ParserError) as exc:
        st.error(f"Could not read the cached option candles: {exc}")
    else:
        if option_full is None or option_full.empty:
            st.info(
                f"No cached candles for {option_contract.name}. Use **Fetch option candles** "
                "in the sidebar; no network request is made automatically."
            )
        else:
            option_aligned = option_full.reindex(view.index)
            option_aligned = option_aligned[option_aligned.index >= cutoff]
            if option_aligned["close"].notna().any():
                option_prompt_candles = option_aligned
                panels.append({
                    "title": f"Option premium: {option_contract.name}",
                    "name": option_contract.name,
                    "candles": option_aligned,
                    "decimals": 2,
                })
            else:
                st.info(
                    f"No {option_contract.name} candles align with the index timestamps."
                )

popout_params = {
    "popout": "1",
    "symbol": symbol,
    "interval": interval,
    "lookback": lookback,
    "show_ema": show_ema,
    "ema_fast": ema_fast,
    "ema_slow": ema_slow,
    "show_sma": show_sma,
    "sma_len": sma_len,
    "show_bollinger": show_bollinger,
    "bollinger_len": bollinger_len,
    "bollinger_deviations": bollinger_deviations,
    "show_supertrend": show_supertrend,
    "supertrend_len": supertrend_len,
    "supertrend_multiplier": supertrend_multiplier,
    "show_volume": show_volume,
    "show_rsi": show_rsi,
    "rsi_len": rsi_len,
    "show_macd": show_macd,
    "macd_slow": macd_slow,
    "macd_fast": macd_fast,
    "macd_signal": macd_signal,
    "show_atr": show_atr,
    "atr_len": atr_len,
    "show_vwap": show_vwap,
    "show_prev": show_prev,
    "show_pivots": show_pivots,
    "show_levels": show_levels,
    "show_opening_range": show_opening_range,
    "show_vix": show_vix,
    "compare_option": compare_option,
    "show_option_chain": show_option_chain,
}
if option_expiry is not None:
    popout_params["option_expiry"] = option_expiry.isoformat()
if option_strike is not None:
    popout_params["option_strike"] = option_strike
popout_params["option_type"] = option_type
context_url = st.context.url
if isinstance(context_url, bytes):
    context_url = context_url.decode("utf-8")
elif context_url is None:
    context_url = ""
else:
    context_url = str(context_url)
current_url = urlsplit(context_url)
popout_url = urlunsplit((
    current_url.scheme,
    current_url.netloc,
    current_url.path,
    urlencode({key: str(value).lower() if isinstance(value, bool) else str(value)
               for key, value in popout_params.items()}),
    "",
))
color = "#26a69a" if change >= 0 else "#ef5350"
title_col, history_col, popout_col = header_slot.columns(
    [7, 1, 1],
    vertical_alignment="center",
)
title_col.html(
    f"<div style='font-size:1.5rem;font-weight:600;font-variant-numeric:tabular-nums'>"
    f"{inst.name} {last:,.2f} <span style='color:{color};font-size:1.1rem'>"
    f"{change:+,.2f} ({change / prev_close * 100:+.2f}%)</span></div>"
)
history_col.page_link(
    "history_data.py",
    label="History data",
    icon=":material/database:",
    width="stretch",
)
if not popout:
    popout_col.link_button("Pop out", popout_url, width="stretch")

show_chain = symbol == "nifty" and show_option_chain
if show_chain:
    chart_col, chain_col = st.columns([3.3, 1], gap="small")
else:
    chart_col, chain_col = st.container(), None

chart_height = 900 if popout else 760
fig = build_figure(
    view,
    intraday=intraday,
    ema_cols=ema_cols,
    atr_series=atr_view if show_atr else None,
    atr_len=int(atr_len),
    vwap_series=vwap_view,
    prev_day_levels=show_prev,
    overlay_series=overlay_cols,
    panels=panels,
    price_levels=price_levels,
    height=chart_height,
)
with chart_col:
    st.iframe(
        chart_html(
            fig,
            key=f"zoom_{symbol}_{interval}_{lookback}",
            dark=st.context.theme.type != "light",
        ),
        height=chart_height + 30,
    )
    st.caption(f"Source: local cache ({path.name}). Last candle: {view.index[-1]:%Y-%m-%d %H:%M} IST.")
    age_note = cache_age_note(view.index[-1], iv)
    if age_note:
        st.warning(age_note)
    if vix_source == "daily" and intraday:
        st.caption("India VIX is shown from daily candles because intraday VIX data is unavailable.")
if chain_col is not None:
    with chain_col:
        option_chain_panel(inst, daily_pivots, interval, int(lookback))

if run_option_backtest and option_backtest_result is not None:
    st.subheader(f"3-minute backtest: {option_contract.name}")
    metrics = option_backtest_result.metrics
    metric_columns = st.columns(5)
    metric_columns[0].metric("Trades", f"{metrics['trades']:,}")
    metric_columns[1].metric("Win rate", f"{metrics['win_rate_pct']:.1f}%")
    metric_columns[2].metric("Net points / unit", f"{metrics['net_points']:+,.2f}")
    metric_columns[3].metric(
        "Expectancy / trade", f"{metrics['expectancy_points']:+,.2f}"
    )
    metric_columns[4].metric(
        "Max drawdown", f"{metrics['max_drawdown_points']:,.2f}"
    )
    st.caption(
        "EMA(9/21) bullish cross confirmed by option VWAP; entry at the next 3-minute "
        "open; ATR(14) stop, 2R target, stop-first if both levels trade in one candle, "
        "and positions close at session end. Results are premium points per unit, not "
        f"lot-adjusted. Configured costs: {slippage_bps:g} bps slippage and "
        f"{fee_bps:g} bps fees per side."
    )
    if option_backtest_result.bars["volume"].gt(0).sum() == 0:
        st.warning("Option candles have no traded volume, so VWAP and entry signals are unavailable.")
    elif option_backtest_result.trades.empty:
        st.info("No qualifying EMA/VWAP entry signals occurred in this lookback.")
    else:
        st.dataframe(
            option_backtest_result.trades.tail(50),
            width="stretch",
            hide_index=True,
        )

with st.expander("Generate dynamic market-analysis prompt", expanded=False):
    index_vwap = vwap(full).iloc[-1]
    current_index_ema_fast = ema(full["close"], 9).iloc[-1]
    current_index_ema_slow = ema(full["close"], 21).iloc[-1]
    current_index_atr = atr(full, 14).iloc[-1]
    prompt_indicators = {
        "Nifty EMA(9)": float(current_index_ema_fast)
        if pd.notna(current_index_ema_fast) else None,
        "Nifty EMA(21)": float(current_index_ema_slow)
        if pd.notna(current_index_ema_slow) else None,
        "Nifty VWAP (requires non-zero index volume)": float(index_vwap)
        if pd.notna(index_vwap) else None,
        "Nifty ATR(14)": float(current_index_atr)
        if pd.notna(current_index_atr) else None,
    }
    option_prompt_bars = option_prompt_candles
    option_prompt_indicators = None
    option_updated_at = None
    if option_backtest_result is not None:
        option_prompt_bars = option_backtest_result.bars
        if not option_prompt_bars.empty:
            latest_option = option_prompt_bars.iloc[-1]
            option_prompt_indicators = {
                "EMA(9)": float(latest_option["ema_fast"])
                if pd.notna(latest_option["ema_fast"]) else None,
                "EMA(21)": float(latest_option["ema_slow"])
                if pd.notna(latest_option["ema_slow"]) else None,
                "VWAP": float(latest_option["vwap"])
                if pd.notna(latest_option["vwap"]) else None,
                "ATR(14)": float(latest_option["atr"])
                if pd.notna(latest_option["atr"]) else None,
            }
    prompt_option_name = option_contract.name if option_contract is not None else None
    if option_contract is not None:
        prompt_option_path = cache_path(option_contract, 1)
        if prompt_option_path.exists():
            option_updated_at = datetime.fromtimestamp(
                prompt_option_path.stat().st_mtime,
                tz=ZoneInfo("Asia/Kolkata"),
            )
    index_cache_updated_at = datetime.fromtimestamp(
        path.stat().st_mtime,
        tz=ZoneInfo("Asia/Kolkata"),
    ) if path.exists() else None
    chain_snapshot = st.session_state.get(f"oc_data_{inst.name}")
    prompt = build_dynamic_prompt(
        symbol=inst.name,
        interval=interval_text,
        candles=view,
        cache_name=path.name,
        cache_updated_at=index_cache_updated_at,
        indicators=prompt_indicators,
        levels=levels_for_chart,
        option_name=prompt_option_name,
        option_candles=option_prompt_bars,
        option_indicators=option_prompt_indicators,
        option_cache_updated_at=option_updated_at,
        backtest_metrics=(
            option_backtest_result.metrics if option_backtest_result is not None else None
        ),
        option_chain=chain_snapshot,
        daily_pivots=daily_pivots,
    )
    st.caption(
        "Copy/paste this prompt into chat. It uses local candle caches and the latest "
        "Dhan option-chain snapshot loaded in this session."
    )
    st.code(prompt, language="text")

if popout:
    st.stop()

price_input_key = f"quick_level_price_{symbol}"
quick_cols = st.columns([1.2, 1, 1, 1, 1], vertical_alignment="bottom")
quick_cols[0].number_input(
    "Quick-add price", min_value=0.01, value=float(last), step=0.05, format="%.2f",
    key=price_input_key,
)
quick_cols[1].button(
    "Add resistance",
    width="stretch",
    on_click=_add_quick_level,
    args=(symbol, "Resistance", price_input_key),
)
quick_cols[2].button(
    "Add support",
    width="stretch",
    on_click=_add_quick_level,
    args=(symbol, "Support", price_input_key),
)

has_history = bool(st.session_state.get(f"levels_history_{symbol}"))
quick_cols[3].button(
    "Undo last change", width="stretch", on_click=_undo_levels, args=(symbol,),
    disabled=not has_history,
)
quick_cols[4].button(
    "Clear all levels", width="stretch", on_click=_clear_levels, args=(symbol,),
    disabled=levels_for_chart.empty,
)

st.subheader("Support and resistance levels")
level_editor_key = f"levels_editor_{symbol}_{st.session_state.get(f'levels_version_{symbol}', 0)}"
try:
    edited_levels = st.data_editor(
        st.session_state[level_base_key],
        num_rows="dynamic",
        hide_index=True,
        width="stretch",
        key=level_editor_key,
        column_config={
            "enabled": st.column_config.CheckboxColumn("Enabled", default=True),
            "label": st.column_config.TextColumn("Label", required=True),
            "price": st.column_config.NumberColumn(
                "Price", min_value=0.01, format="%.2f", required=True
            ),
            "type": st.column_config.SelectboxColumn(
                "Type", options=["Resistance", "Support"], required=True
            ),
            "color": st.column_config.TextColumn("Color", help="Hex color, e.g. #ef5350"),
        },
    )
    normalized_levels = normalize_levels(edited_levels)
    saved_levels = st.session_state[level_saved_key]
    if not normalized_levels.equals(saved_levels):
        _remember_levels(symbol, saved_levels)
        st.session_state[level_saved_key] = save_levels(symbol, normalized_levels)
        st.session_state["levels_action_error"] = ""
        st.rerun()
except (OSError, ValueError) as exc:
    st.error(f"Could not save levels: {exc}")

if st.button("Suggest levels", width="stretch"):
    suggestions = suggest_levels(view, last)
    st.session_state[f"level_suggestions_base_{symbol}"] = pd.DataFrame(
        suggestions,
        columns=["selected", *LEVEL_COLUMNS],
    )

suggestions_key = f"level_suggestions_base_{symbol}"
if suggestions_key in st.session_state:
    suggested_levels = st.data_editor(
        st.session_state[suggestions_key],
        hide_index=True,
        width="stretch",
        key=f"level_suggestions_editor_{symbol}",
        column_config={
            "selected": st.column_config.CheckboxColumn("Add", default=False),
            "enabled": st.column_config.CheckboxColumn("Enabled", default=True),
            "label": st.column_config.TextColumn("Label"),
            "price": st.column_config.NumberColumn("Price", format="%.2f"),
            "type": st.column_config.SelectboxColumn(
                "Type", options=["Resistance", "Support"]
            ),
            "color": st.column_config.TextColumn("Color"),
        },
    )
    st.session_state[f"level_suggestions_current_{symbol}"] = suggested_levels
    st.button(
        "Add selected suggestions",
        on_click=_add_selected_suggestions,
        args=(symbol,),
    )

if st.session_state.get("levels_action_error"):
    st.error(st.session_state.pop("levels_action_error"))
if st.session_state.get("levels_action_message"):
    st.success(st.session_state.pop("levels_action_message"))

if not levels_for_chart.empty:
    level_summary = levels_for_chart.copy()
    level_summary["Distance (pts)"] = level_summary["price"] - last
    level_summary["Distance (ATR)"] = (
        level_summary["Distance (pts)"] / atr_now
        if pd.notna(atr_now) and atr_now != 0
        else float("nan")
    )
    above_price = level_summary[
        level_summary["enabled"]
        & level_summary["type"].eq("Resistance")
        & level_summary["price"].gt(last)
    ]
    nearest_index = None
    if not above_price.empty:
        nearest_index = (above_price["price"] - last).idxmin()
        nearest = level_summary.loc[nearest_index]
        st.success(
            f"Nearest resistance above price: {nearest['label']} "
            f"at {nearest['price']:,.2f} "
            f"({nearest['Distance (pts)']:+,.2f} pts, "
            f"{nearest['Distance (ATR)']:+.2f} ATR)"
        )
    else:
        st.info("No enabled resistance above the last close.")

    def highlight_nearest(row):
        fill = "background-color: #594900; font-weight: bold" if row.name == nearest_index else ""
        return [fill] * len(row)

    st.dataframe(
        level_summary.style.apply(highlight_nearest, axis=1),
        width="stretch",
        hide_index=True,
    )

with st.expander("Data"):
    st.dataframe(view.tail(300), width="stretch")

st.subheader("Nifty ATM weekly CE/PE backtest")
st.caption(
    "Buy ATM weekly CE when its premium EMA(9/20) crosses up its volume VWAP and "
    "Nifty is near prior-session support; buy PE on the same premium setup near "
    "prior-session resistance. Near = 0.5x Nifty ATR(14), opposing-level clearance "
    ">= 2x ATR. Stop = 1x option ATR(14), target = 2R; one position at a time, "
    "closed by session end. Premium points are per unit, not lot-adjusted."
)
strategy_ids = available_strategies()
if strategy_ids:
    selected_strategy = st.selectbox(
        "Strategy script",
        strategy_ids,
        format_func=lambda strategy_id: f"{strategy_id}.py",
        help="Scripts in strategies/ named backtest_<name>.py appear here.",
    )
    st.caption(
        "Edit or add a Python file in strategies/. Each script must define "
        "STRATEGY_NAME and run(context), returning a BacktestResult."
    )
    st.caption(
        "Scripts execute locally in the app process. Only add trusted code; the runner "
        "passes cached bars and does not provide a Dhan client."
    )
else:
    selected_strategy = None
    st.warning("No strategy scripts were found in the strategies folder.")

cost_col, fee_col, fetch_col = st.columns([1, 1, 2])
with cost_col:
    rolling_slippage_bps = st.number_input(
        "Rolling backtest slippage (bps / side)",
        min_value=0.0,
        max_value=100.0,
        value=20.0,
        step=0.5,
        help=(
            "Adverse execution cost applied on entry and exit. 1 bp is 0.01% "
            "of the option premium. 0 means no slippage; fees are separate."
        ),
        key="rolling_backtest_slippage_bps",
    )
with fee_col:
    rolling_fee_bps = st.number_input(
        "Rolling backtest fees (bps / side)",
        min_value=0.0,
        max_value=100.0,
        value=0.0,
        step=0.5,
        key="rolling_backtest_fee_bps",
    )
with fetch_col:
    fetch_rolling_backtest_clicked = st.button(
        "Fetch / update one-year roll-aware data from Dhan",
        width="stretch",
    )
    st.caption(
        "This explicitly fetches per-candle strike metadata; cached sessions without "
        "it are re-fetched only after clicking."
    )

rolling_start_date = date.today() - timedelta(days=365)
if fetch_rolling_backtest_clicked:
    try:
        with st.spinner("Fetching Nifty and rolling ATM weekly option history..."):
            index_history = get_history(
                instruments.NIFTY, 1, rolling_start_date, date.today()
            )
            if index_history.empty:
                raise DataFetchError("Dhan returned no Nifty one-minute candles.")
            trading_days = set(index_history.index.date)
            call_history = fetch_rolling_option_history(
                "CE",
                rolling_start_date,
                date.today(),
                interval=1,
                trading_days=trading_days,
            )
            put_history = fetch_rolling_option_history(
                "PE",
                rolling_start_date,
                date.today(),
                interval=1,
                trading_days=trading_days,
            )
    except (DataFetchError, RuntimeError, OSError, ValueError) as exc:
        st.error(f"Could not fetch the rolling option backtest data: {exc}")
    else:
        if call_history.empty or put_history.empty:
            st.warning(
                "Dhan returned no complete rolling ATM weekly CE/PE history for this "
                "range. Check the selected Dhan API access and retry."
            )
        else:
            st.cache_data.clear()
            st.success(
                "Nifty and strike-aware rolling ATM weekly CE/PE one-minute caches "
                "updated. The backtest below now uses local data."
            )
            st.rerun()

try:
    spot_one_minute = load_cached(instruments.NIFTY, 1)
    call_one_minute = load_rolling_option_history("CE", 1)
    put_one_minute = load_rolling_option_history("PE", 1)
except (DataFetchError, OSError, ValueError, pd.errors.ParserError) as exc:
    st.error(f"Could not read the cached rolling backtest data: {exc}")
else:
    histories = (spot_one_minute, call_one_minute, put_one_minute)
    if any(history is None or history.empty for history in histories):
        st.info(
            "The local cache does not yet contain all three one-minute histories. "
            "Use the button above to fetch them; no Dhan request is made automatically."
        )
    elif any(
        "strike" not in history.columns or not history["strike"].notna().all()
        for history in (call_one_minute, put_one_minute)
    ):
        st.warning(
            "Backtest skipped: the cached option history lacks per-candle strike "
            "metadata. Slippage is unrelated. Click the fetch button above to update "
            "those sessions before backtesting."
        )
    else:
        spot_three_minute, call_three_minute, put_three_minute = [
            three_minute_bars(str(file), file.stat().st_mtime, history)
            for file, history in zip(
                [cache_path(instruments.NIFTY, 1)]
                + [cache_path(rolling_option_instrument(side), 1) for side in ("CE", "PE")],
                histories,
            )
        ]
        common_start = max(
            spot_three_minute.index[0],
            call_three_minute.index[0],
            put_three_minute.index[0],
        )
        common_end = min(
            spot_three_minute.index[-1],
            call_three_minute.index[-1],
            put_three_minute.index[-1],
        )
        if common_start > common_end:
            st.warning("The cached Nifty, CE, and PE candle ranges do not overlap.")
        else:
            common_days = (common_end.date() - common_start.date()).days + 1
            st.caption(
                f"Common cached coverage: {common_start:%Y-%m-%d} to "
                f"{common_end:%Y-%m-%d} ({common_days} calendar days)."
            )
            if common_start.date() > rolling_start_date:
                st.warning(
                    "The local cache covers less than one year. Results below use "
                    "only the overlapping dates shown above."
                )
            try:
                if selected_strategy is None:
                    raise StrategyLoadError("No strategy script is selected.")
                strategy = load_strategy(selected_strategy)
                description = getattr(strategy, "STRATEGY_DESCRIPTION", "")
                st.caption(
                    f"Running strategy: {strategy.STRATEGY_NAME}"
                    + (f" — {description}" if description else "")
                )
                strategy_context = StrategyContext(
                    underlying=spot_three_minute,
                    calls=call_three_minute,
                    puts=put_three_minute,
                    start=pd.Timestamp(rolling_start_date, tz="Asia/Kolkata"),
                    slippage_bps=float(rolling_slippage_bps),
                    fee_bps=float(rolling_fee_bps),
                )
                rolling_result = strategy.run(strategy_context)
                if not isinstance(rolling_result, BacktestResult):
                    raise StrategyLoadError(
                        "The selected strategy must return BacktestResult."
                    )
            except (
                StrategyLoadError,
                ImportError,
                OSError,
                SyntaxError,
                AttributeError,
                TypeError,
                ValueError,
                RuntimeError,
            ) as exc:
                st.error(f"Could not run strategy {selected_strategy}: {exc}")
            else:
                if rolling_result.bars.empty:
                    st.info("No common candles fall inside the requested one-year window.")
                else:
                    metrics = rolling_result.metrics
                    llm_summary = format_llm_summary(
                        selected_strategy,
                        strategy.STRATEGY_NAME,
                        rolling_result,
                        strategy_context,
                    )
                    with st.container(horizontal=True):
                        st.metric("Trades", f"{metrics['trades']:,}", border=True)
                        st.metric(
                            "Win rate / accuracy",
                            f"{metrics['win_rate_pct']:.1f}%",
                            border=True,
                        )
                        st.metric(
                            "Net premium points / unit",
                            f"{metrics['net_points']:+,.2f}",
                            border=True,
                        )
                        st.metric(
                            "Expectancy / trade",
                            f"{metrics['expectancy_points']:+,.2f}",
                            border=True,
                        )
                        st.metric(
                            "Max drawdown",
                            f"{metrics['max_drawdown_points']:,.2f}",
                            border=True,
                        )
                    with st.expander("LLM-ready summary"):
                        st.code(llm_summary)
                    if st.button(
                        "Save result snapshot",
                        key=f"save_backtest_result_{selected_strategy}",
                    ):
                        try:
                            saved_path = save_backtest_result(
                                selected_strategy,
                                strategy.STRATEGY_NAME,
                                rolling_result,
                                strategy_context,
                            )
                        except BacktestResultSaveError as exc:
                            st.error(str(exc))
                        else:
                            relative_path = saved_path.relative_to(
                                Path(__file__).resolve().parent.parent
                            )
                            st.success(
                                "Saved this result, all trade rows, and strategy bars to "
                                f"`{relative_path.as_posix()}`."
                            )
                    if rolling_result.bars["ce_vwap"].isna().all() \
                            and rolling_result.bars["pe_vwap"].isna().all():
                        st.warning(
                            "Option volume is missing or zero, so premium VWAP signals "
                            "cannot be calculated."
                        )
                    elif rolling_result.trades.empty:
                        st.info(
                            "No qualifying EMA/VWAP and prior-day support/resistance "
                            "setups occurred in the cached period."
                        )
                    else:
                        st.dataframe(
                            rolling_result.trades.tail(50),
                            width="stretch",
                            hide_index=True,
                        )
