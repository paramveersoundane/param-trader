# param-trader

A Python and Streamlit portal for **NIFTY weekly option buying** on the DhanHQ API.
It downloads history, backtests strategies, records live prices and market depth,
shows a live chart with indicators and signals, keeps a paper-trade log, and can send
**real Dhan Super Orders** when you turn that on.

> **Read this first**
> - This is a personal tool, not financial advice. **No strategy in it has been shown to be profitable.**
>   Earlier zero-cost backtests of two strategies lost money (-208 and -222 premium points).
> - Real orders are **off by default**. Real money is only at risk after you set `LIVE_ORDERS=1`.
> - Parts of the live and order code have been tested only with simulated data (see section 12).
> - Keep your Dhan token and `data/` folder private (see section 10).

---

## 1. What it does

| Area | What you can do |
|---|---|
| History | Download and cache NIFTY, India VIX and rolling ATM CE/PE candles (1 min and up) |
| Backtest | Run strategy files on cached data, with slippage and Dhan/NSE charges |
| Live recording | Build 1-minute candles from the Dhan WebSocket and save 5-level option depth |
| Live chart | NIFTY and option charts, indicators, strategy markers, depth, VIX, SL guide |
| Paper trading | One-click paper buys with SL and target, saved with daily accuracy and net P&L |
| Real orders | Limit Super Order (entry, SL, target, optional trail) and a waiting limit order |
| Safety | Two-click confirm, daily loss and order limits, IP check, fail-closed checks |
| LLM helper | Copies the current market data as a structured prompt |

## 2. Pages in the portal

- **Market Portal**: option chain, history download, backtests, indicators.
- **Historical Data**: what is cached locally and how complete it is.
- **Live Signals**: polls Dhan every 60 seconds, shows signals. No orders.
- **Live Chart**: the main trading screen (served by a small local server on port 8765).

## 3. Live Chart features

- Five strike buttons around ATM with CE and PE prices. "Follow ATM" tracks the market.
- 1-minute or 3-minute candles, drawn with TradingView Lightweight Charts. The newest
  candle updates without a page reload.
- Option chart, option RSI and NIFTY chart on one scrollable screen. Each indicator has an on/off box.
- Header: NIFTY with change in points and percent, live India VIX.
- 5-level market depth, total buy and sell quantity, OI.
- Strategy markers on **closed candles only**, plus a signal line with limit, SL and target.
  Signals expire after 3 minutes and are never sent as orders.
- **Paper order** with editable SL and target, drawn on the chart.
- **REAL order box**: limit, SL, target, trail; click once to arm, click again within 5 seconds to send.
- **Waiting limit** block for a price below the market.
- **Is my SL safe?** box: ATR, suggested stop levels, and how often a recent entry hit the stop first.
- Collapsible tables: live trades (Dhan), paper trades by day, all paper trades. A "today only" tick box.
- LLM prompt generator: copies prices, VIX, pivots, depth and the last 20 candles.
- IP check and "Register this IP" button.

## 4. What is calculated

| Calculation | Detail |
|---|---|
| EMA 9 and 20, SMA | on close |
| Bollinger Bands | 20 periods, 2 standard deviations |
| ATR | Wilder, 14 periods |
| Supertrend | 10 periods, multiplier 3 |
| RSI | 14 periods |
| MACD | available in the Market Portal |
| VWAP | session VWAP from price and volume (options only on the live chart) |
| Pivots | previous-day P, R1, R2, S1, S2 on NIFTY |
| Opening range, volume profile | used by strategies and the Market Portal |
| Charges | brokerage Rs 20 per order, STT, exchange, SEBI, stamp duty, GST. Estimate only |
| Net P&L | gross minus charges, FIFO-paired from Dhan's trade book |
| Slippage | assumed adverse basis points per side in backtests |
| Daily loss check | today's net loss plus the new trade's planned loss and charges must stay within Rs 1,500 |
| SL guide | stop levels from Supertrend, Bollinger lower, VWAP minus 0.5 ATR, swing low minus 0.5 ATR, price minus 1 ATR |

## 5. Dhan APIs used

| Purpose | Dhan call (via the `dhanhq` SDK unless noted) |
|---|---|
| Historical daily and intraday candles | `historical_daily_data`, `intraday_minute_data` |
| Expired rolling ATM options | rolling option endpoint (`/charts/rollingoption`), one day per call |
| Option chain | `expiry_list`, `option_chain` |
| Live prices and depth | WebSocket market feed: Ticker (index, VIX), Full (options, 5 levels) |
| Instrument list | Dhan's public security master CSV |
| Real orders | `place_super_order`, `cancel_super_order` |
| Account state | `get_super_order_list`, `get_positions`, `get_trade_book` |
| Static IP | `get_ip`, `set_ip`, `modify_ip` |

Rate limits (data API 5 per second, option chain 1 per 3 seconds) are in `config/limit.py`.
The official Dhan skill for Claude, with API notes, is at https://github.com/dhan-oss/dhanhq-skills.

## 6. File structure

```
param-trader/
  .env                      your secrets (never commit)
  requirements.txt
  config/
    settings.py             reads .env, paths
    limit.py                Dhan rate limits and error codes
  core/
    client.py               authenticated Dhan client
    instruments.py          NIFTY and index definitions
    instrument_master.py    security master, option contracts, India VIX
    market_data.py          candle download and local cache
    option_history.py       rolling ATM option history with strike data
    option_chain.py         live option chain
    history_catalog.py      index of cached history (data/history_index.json)
    levels.py               support and resistance levels
    live_recorder.py        ticks to 1-minute candles and depth
    live_view.py            builds the live chart data, indicators, signals
    live_server.py          local server for the chart (127.0.0.1:8765)
    live_chart.html         the chart screen (browser side)
    live_orders.py          REAL orders, limits, charges, IP check
    paper_trades.py         paper trade log
  analysis/
    indicators.py           EMA, ATR, Supertrend, RSI, VWAP, pivots
    backtest.py             shared simulator and metrics
    costs.py                charges and day P&L
    market_prompt.py        LLM prompt for the Market Portal
    session_report.py       report by VIX, time of day, expiry day
  strategies/
    backtest_*.py           one strategy per file (registry picks them up)
    contracts.py            StrategyContext shared by all strategies
    registry.py, results.py discovery and saved result snapshots
  app/
    streamlit_app.py        entry point and navigation
    main_portal.py, history_data.py, live_signals.py, live_chart.py
    chart.py, interactive_chart.py, option_chart.py, option_panel.py
  scripts/
    test_connection.py      checks your token (hides secrets)
    fetch_history.py        download history
    fetch_vix.py            download India VIX candles
    record_live.py          live recorder (run during market hours)
    analyze_sessions.py     Phase 1 report
    evaluate_strategies.py  compare strategies, older vs recent data
    diagnose_backtest.py, study_support_bounce.py
    create_claude_code_handoff_zip.py
  tests/                    pytest suite
  data/                     everything that is saved (see section 9)
  handoff/                  brief for Claude Code
```

## 7. Strategies

`backtest_n` (EMA/VWAP with support and resistance), `backtest_orb_vwap_momentum`
(filtered pivot reversal), `backtest_opening_range_trend`, `backtest_support_bounce`,
`backtest_vwap_squeeze`, `backtest_vwap_squeeze_tuned`, `backtest_vwap_trailing`,
`backtest_straddle_breakout` (needs India VIX data; run `python scripts/fetch_vix.py`).

To add one, create `strategies/backtest_<name>.py` with `run(context)`. Entry signals use
the columns `ce_entry_signal` and `pe_entry_signal`; the live chart shows them.
The straddle strategy has only run on synthetic data.

## 8. Run it locally (Windows)

1. Install Python 3.12 and open a terminal in the project folder.
2. Create the environment and install packages:
   ```
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. Create `.env` in the project root:
   ```
   DHAN_CLIENT_ID=your_client_id
   DHAN_ACCESS_TOKEN=your_fresh_token
   # LIVE_ORDERS=1        add ONLY when you want real orders
   ```
4. Check the connection: `python scripts/test_connection.py`
5. Start the portal: `streamlit run app/streamlit_app.py`
6. In **Market Portal**, refresh the instrument list and fetch India VIX.
7. Run the tests when you change code: `python -m pytest -q`

**You need two terminals on a trading day:** one runs the portal (Streamlit) and one runs the
recorder (`record_live.py`). Both stay open until the market closes. Activate `.venv` in each.

**Every trading day**

| Time (IST) | Step |
|---|---|
| 8:45 | Generate a fresh Dhan access token and update `.env` |
| 9:00 | Terminal 1: `streamlit run app/streamlit_app.py`; refresh the instrument list |
| 9:10 | Terminal 2: `python scripts/record_live.py` |
| 9:16 | Confirm terminal 2 prints `Recording ATM ...` |
| 9:20 | Open Live Chart, click **Load / repair from Dhan**, pick a strategy |
| After close | Review the trade tables. Back up `data/` |

Keep the computer awake. Use only one chart tab. If the status says NOT LIVE, check terminal 2.

## 8a. Scripts

Run these from the project root, with the environment activated. Scripts marked "network"
call Dhan and need a fresh token. None of them places an order.

| Script | Command | When | Network |
|---|---|---|---|
| Streamlit portal | `streamlit run app/streamlit_app.py` | Every day, terminal 1 | yes |
| **Live recorder** | `python scripts/record_live.py` | Every trading day from about 9:10 to 15:31, terminal 2 | yes |
| Check connection | `python scripts/test_connection.py` | First setup, or after a new token | yes |
| Download history | `python scripts/fetch_history.py --interval 5 --days 30` | To fill or extend the cache | yes |
| India VIX history | `python scripts/fetch_vix.py` | Before the VIX strategy or the session report | yes |
| Session report | `python scripts/analyze_sessions.py` | After several recorded days | no |
| | `python scripts/analyze_sessions.py --fetch-vix --lots 1` | Fetch missing VIX first | yes |
| Compare strategies | `python scripts/evaluate_strategies.py --lots 1` | After changing a strategy | no |
| Diagnose a backtest | `python scripts/diagnose_backtest.py` | Compare strategies with random entries | no |
| Support study | `python scripts/study_support_bounce.py` | Does NIFTY reach the next level? | no |
| Handoff zip | `python scripts/create_claude_code_handoff_zip.py` | To share source code with Claude Code | no |
| Tests | `python -m pytest -q` | After any code change | no |

Details:

- **`record_live.py`** stops by itself at 15:31 and saves to `data/live/<date>/`. Start it on a trading
  day only. After the close it exits immediately. It needs the instrument list from the Market Portal,
  and fetches India VIX if it can.
- **`fetch_history.py`** accepts `--symbol`, `--interval` (1, 5, 15, 25, 60 or D) and `--days`.
- **`analyze_sessions.py`** saves `data/reports/session_report_<date>_<time>.md` and prints the path.
- **Handoff zip** includes source code only, never `data/` or `.env`.

## 9. What is saved (`data/`)

| File | Content |
|---|---|
| `<name>_<interval>.csv` | cached candles (NIFTY, options, VIX) |
| `history_index.json` | what history is cached |
| `dhan_security_master.csv`, `india_vix_instrument.json` | instrument data |
| `live/<date>/NIFTY.csv`, `CE_<strike>.csv`, `PE_<strike>.csv`, `VIX.csv` | recorded 1-minute candles |
| `live/<date>/forming.json`, `depth.json` | current candle and latest depth |
| `live/<date>/depth_log.csv` | depth summary every 5 seconds (cannot be fetched later) |
| `live/backfill/*.csv` | candles loaded by the Load / repair button |
| `paper_trades.csv` | every paper trade, with exit, points, charges, net Rs |
| `live_orders.csv` | every real order the portal tried, written **before** it is sent |
| `reports/session_report_*.md` | Phase 1 reports from `analyze_sessions.py` |
| `strategies/backtest-results/` | saved backtest snapshots |

Real orders can also be placed outside the portal; those appear in the live trades table
from Dhan, not in `live_orders.csv`.

## 10. Security checklist

- **Never commit `.env` or `data/`.** Make sure `.gitignore` includes:
  ```
  .env
  data/
  .venv/
  __pycache__/
  ```
- Generate a new token if one was ever pasted into chat, a screenshot or Git.
- The chart server listens on `127.0.0.1` only, checks the Host header, and needs a per-run
  token for orders. Other web pages cannot send orders through it.
- Real orders: whitelisted static IP required; limits are in `core/live_orders.py`
  (`MAX_LOTS`, `MAX_ORDERS_PER_DAY`, `MAX_DAILY_LOSS`, currently 1 lot, 10 orders, Rs 1,500).
- Orders are allowed 9:20 to 15:00 on weekdays, and only with a live price.
- A rejected order (`FAILED`) does not use up the daily limit; an unknown outcome does.
- If a message says `UNKNOWN` or "No reply", **check the Dhan app before trying again**.
- Never put the token in screenshots, Bruno collections you share, or support emails.

## 11. Deploying (Streamlit Cloud)

Not recommended for trading:
- The Live Chart is served from `127.0.0.1`, so a viewer sees their own computer, not the cloud app.
- The app sleeps after a period without visitors, so it cannot start the recorder at 9 AM.
- The file system is not permanent, so recorded data would be lost.
- If you deploy, make the app **private**, leave `LIVE_ORDERS` out of its secrets, and never commit `data/`.

For automatic recording, run `scripts/record_live.py` on your own PC with Windows Task Scheduler
(weekdays, 9:10), or on a small always-on machine with its own whitelisted static IP.

## 12. Testing status

About 104 tests pass with `python -m pytest -q`. They use simulated data.

Tested: indicators, charges, strategies on synthetic candles, the order checks with a fake
Dhan account, the chart screen in a headless browser, the paper trade log.

**Not yet verified with your real account:** a complete real order, trade book and positions parsing,
the instrument list columns on every update, the IP registration, a full live session, Windows
file-lock behaviour under load.

## 13. Known limits

- Rolling ATM history is **not one fixed contract**. Backtests close a trade when the strike changes, so
  treat results as rough. Recorded live data is fixed-strike and better.
- Paper fills are kinder than real ones: they use the live book once per second and ignore queue and delay.
- Dhan converts API market orders to protected limit orders, so the portal only sends limit orders.
- A real stop can fill worse than your stop price in a fast market, especially on expiry day.
- Charges, lot size (65) and exchange hours change. Compare with a contract note and the instrument list.
- Depth history exists only from days the recorder ran.
- Data after 1 August 2026 has been looked at already, so it is not a clean test set.

## 14. Planned work (not built)

- **Speed:** cache parsed data files; recompute indicators and signals only when a candle closes;
  faster RSI; pause updates when the tab is hidden; refresh account data every 10 seconds.
- **Phase 1:** run the session report on real recorded days, by VIX level.
- **Phase 2:** a rule-based strategy using India VIX, tested on days recorded after it was written.
- **Phase 3:** entry, SL changes and exits drawn on the chart, with a decision log.
- **Phase 4:** automated trailing stop management and stricter order limits.
- **Optional:** scheduled 9 AM recording, a Download mode for recorded data, a password for any hosted copy.
- **Monthly review** of paper and live trades from the saved CSV files.

## 15. Troubleshooting

| Symptom | Likely cause |
|---|---|
| Chart empty | Recorder not running, or click **Load / repair from Dhan** |
| NOT LIVE | Recorder stopped or the token expired |
| DH-901 | Wrong or expired token; send only the token in the `access-token` header, without `Bearer` |
| DH-905 Invalid IP | The computer's IP does not match your whitelisted IP; use **Check IP** |
| Real order box says OFF | `LIVE_ORDERS=1` missing in `.env`, or Streamlit not restarted |
| NOT SENT: Price moved | Limit is more than about Rs 3 from the ask; click **Use ask** |
| Page out of date | Press `Ctrl+F5` after restarting Streamlit |
| PermissionError | File being rewritten on Windows, close Excel on `data/*.csv`; it retries automatically |
| Tracking Prevention warnings | Edge blocking storage for the chart library; harmless |
