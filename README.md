# param-trader

Dhan API based trading research setup. Step 1: connectivity.

## Setup
```
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # then edit .env
python scripts/test_connection.py
```
Get your client id and access token from the Dhan web portal (DhanHQ Trading APIs).
Access tokens expire; generate a new one when the test reports an auth error.

The Streamlit chart works from the local candle cache; Nifty OHLCV is fetched only when you
click **Fetch / update from Dhan**. Support and resistance levels are saved per instrument
in `data/levels_<symbol>.json`.

Click **Fetch Dhan instrument list** to cache Dhan's security master. The option comparison
uses that local master to resolve NIFTY expiry/strike/CE/PE contracts; option candles are
downloaded only when **Fetch option candles** is clicked. Expired contracts are reported
instead of fetched. The Nifty option chain and expiries load only when **Refresh chain**
is clicked, then stay cached for reruns. Its
opt-in analysis shows prior-session classic pivots, put/call OI support and resistance, and
max pain for the selected expiry. **Pop out** opens a chart URL carrying the current symbol,
interval, lookback, and indicator settings; it uses the same local candle caches.
Choose an option strike and CE/PE in the chain panel, then click **Open option chart in new
tab** for a dedicated premium chart. It includes EMA(9/21), option-volume VWAP, ATR, RSI,
volume, MACD, Bollinger Bands, Supertrend, prior-session pivots, and an approximate
volume-at-price profile with POC/value-area levels. Missing option candles are fetched only
when **Fetch option candles from Dhan** is clicked in that chart.

For a selected NIFTY option, **Backtest selected option (3-minute EMA/VWAP)** aggregates
cached one-minute option candles into 3-minute bars. It tests long entries on an EMA(9/21)
bullish cross above the option's volume-weighted VWAP, enters at the next bar open, uses an
ATR(14) stop with a 2R target, and closes positions at each session end. Fees and slippage
are configurable and default to zero; results are premium points per unit, not lot-adjusted.
Below the Data table, **Nifty ATM weekly CE/PE backtest** evaluates long option-premium
setups on 3-minute bars. It uses each option premium's EMA(9/20) cross and VWAP, prior
session Nifty pivots, a 0.5x Nifty ATR proximity filter, a 2x ATR clearance from the
opposing pivot, and an option ATR(14) stop with a 2R target. The **Fetch / update
one-year roll-aware data from Dhan** button is the only action that requests this history;
it uses Nifty index candles and Dhan's rolling ATM weekly expired-options endpoint for
CE and PE using the NIFTY security ID, `expiryCode`, and interval as strings, `OPTIDX`,
and one request per Nifty trading day for one-minute history. It requests per-candle
strike metadata alongside OHLCV/OI/spot. Sessions already containing complete strike
metadata are skipped; older OHLCV-only cache sessions are re-fetched only after the
button is clicked. Each successful day is persisted so interrupted fetches can resume.
The endpoint remains rolling ATM, not a fixed-expiry contract feed: the backtest records
the returned strike and closes an open position at the last available close before a
strike change rather than calculating P&L across two different contracts.
The strategy logic is editable in `strategies/backtest_n.py`. The backtest dropdown
discovers `backtest_*.py` files in `strategies/`; each script must define `STRATEGY_NAME`
and `run(context)`, returning a `BacktestResult`. The context contains cached 3-minute
NIFTY, CE, and PE bars plus the selected date range and costs. `analysis/backtest.py`
contains reusable execution and reporting helpers. Strategy modules execute in the app
process, so only add trusted scripts; the runner passes cached bars, not a Dhan client.
Use **Save result snapshot** below the backtest metrics to save a timestamped run under
`strategies/backtest-results/<strategy-id>/`. Each snapshot contains `run.json`,
`bars.csv`, `trades.csv`, and a compact `llm_summary.md`. The portal also shows the
summary in an **LLM-ready summary** expander; ordinary Streamlit reruns do not create
duplicate snapshots.
Request parameters and sanitized Dhan error details are logged in the Streamlit server
terminal; credentials and candle values are not logged.
Dhan may restrict historical coverage, so the
portal reports the dates actually available and never fabricates a one-year result.
Open **Historical Data** in the sidebar or the **History data** link to visit
`/history-data`. This local-only portal lists the cached candle files, date span,
trading sessions, row count, size, and last update. Its persistent index is
`data/history_index.json`; it updates when caches are saved and rebuilds when cache
files change. Rebuilding the index reads local CSVs only and never contacts Dhan.
Historical requests reuse cached ranges; an already-cached past date is not fetched
again. The current session can be refreshed when explicitly requested.
The **Generate dynamic market-analysis prompt** expander builds copyable context from the
current local cache, selected option, saved levels, prior-session pivots, and the latest
option-chain snapshot. The prompt includes timestamps and does not claim cached data or the
option-chain snapshot is live.


. On a market day, start these in two terminals from the project folder:
python scripts/record_live.py
streamlit run app/streamlit_app.py


npx skills add dhan-oss/dhanhq-skills --skill dhanhq