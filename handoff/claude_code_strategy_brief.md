# Handoff: param-trader (NIFTY weekly option buying)

Updated: 2026-12-16. Written from the code in the two source ZIPs plus the updates below.

## 1. Purpose

Python/Streamlit portal on DhanHQ: backtest, record live data, analyse it with India VIX,
show signals and, only after owner approval, place orders with a trailing stop-loss.

## 2. What the code has

- Market Portal, Historical Data, Live Signals and Live Chart pages.
- `scripts/record_live.py`: NIFTY and ATM +/-10 CE/PE, 1-minute candles, 5-level depth,
  `depth_log.csv` every 5 seconds.
- Live chart server on 127.0.0.1:8765; NIFTY and option candles, EMA 9/20, VWAP, strategy
  markers, depth, and a REST backfill button.
- Seven strategy files.
- Session report and charge-aware evaluation.
- Live chart redesigned 2026-12-16 (black theme, colour-coded controls, busy lock, optional
  x-axis sync, collapsible side boxes). See section 4.

## 3. Mismatch to resolve first

- `core/live_chart.html` IS in `claude_code_strategy_handoff.zip` (the earlier note said it was
  not). It matches the owner's screenshots: paper orders, REAL and waiting orders, Dhan trade
  tables, signal banner, VIX in the header. So the live chart v2 and signal banner were applied.
- Still true: the recorder in the ZIPs does not record India VIX (the optional fix adds it),
  and the backfill fetches NIFTY and one strike, with no VIX.
- The page was redesigned this update, but only logic was tested (fake chart library in jsdom).
  Nobody has looked at it rendered in a real browser except the owner.

## 4. Changed in this update

### 2026-12-16: live chart UI, token loading, Market Portal

- `core/live_chart.html` rewritten for look and behaviour; element ids and the order and
  paper-trade logic are unchanged. Black theme, green/red for up/down and profit/loss, blue
  selection, amber waiting/expired; legend dots on the indicator toggles.
- Busy lock: while a strike, CE/PE, timeframe or strategy change loads, or a paper trade,
  REAL order, cancel or IP call runs, every button and dropdown is disabled (top progress bar,
  "Loading chart..." pill). A chart switch unlocks when the new data is drawn, or after 15 s.
  This also stops a double-sent REAL order. The Streamlit "Load / repair" button is disabled
  while it runs and the chart stays visible during the load.
- X-axis sync: `LIVECHART_CHARTS=sync` in `.env` links the option, RSI and NIFTY panes by
  time (not bar number, as the option can start later than NIFTY). Any other value leaves
  them independent. Read at startup; restart Streamlit after changing it. The server replaces
  `__CHARTS__` in the page (like `__TOKEN__`).
- Side panel order: Paper order, Depth, REAL order, Is my SL safe?, LLM prompt. Depth, SL and
  LLM prompt are collapsible (state kept in the browser; LLM prompt starts closed).
- `config/settings.py`: `.env` now overrides an old `DHAN_*` variable already set in the
  Windows/terminal environment (`load_dotenv` did not, so an expired token could survive any
  number of restarts and give DH-901). Stray quotes and a pasted `Bearer ` prefix are stripped.
  `scripts/check_env_token.py` shows which token is used (length, last 6 characters, expiry,
  client id) without printing it.
- Market Portal: it reads only the local CSV cache (`data/<name>_<interval>.csv`) and fetches
  nothing by itself; data moves only when **Fetch / update from Dhan** is clicked or
  `scripts/fetch_history.py` runs. It does not read the live recorder files (`data/live/`).
  It now shows a warning when the newest cached candle looks old (`cache_age_note` in
  `core/market_data.py`; it cannot know holidays). A failed fetch with the expired token
  looked like "old data", so check the token first.

### 2026-12-16 (later): Record button in the live chart

- New `core/recorder_control.py`: starts `scripts/record_live.py` as a separate process (so it keeps
  recording if Streamlit reruns), stops it through a `data/live/recorder.stop` file, and reports status
  from a heartbeat file `data/live/recorder_status.json` (fresh within 15 s = running). Output goes to
  `data/live/recorder.log`.
- `scripts/record_live.py`: writes the heartbeat, checks for the stop request every second, saves candles
  before exiting, and ends with `os._exit(0)` so the Dhan feed thread cannot keep it alive.
  If the optional recorder fix is applied locally, port these hooks (`Heartbeat`, `stop_requested`,
  `finish`) into that version.
- `core/live_server.py`: `GET /recorder` (status) and `POST /recorder` `{"action": "start"|"stop"}`
  (needs the page token, like the order endpoints).
- `core/live_chart.html`: Recorder box at the top of the side panel. Start refuses without credentials,
  without the instrument list, or after 15:31.
- 125 tests pass (12 new). Page logic run in jsdom with a fake server. Not tested: a real Dhan feed,
  Windows process start, a real browser.

### 2026-12-14

- `vwap_squeeze`, `vwap_squeeze_tuned`, `vwap_trailing` used NIFTY VWAP. Index volume is
  documented as 0, which makes that VWAP empty, so they could not signal. They now fall
  back to the running average price (not a true VWAP).
- `vwap_trailing`: exited a rolled strike at the new strike's price, and filled entries at
  the signal candle's close. It now exits at the held strike's last close and fills at the
  next open. Its earlier results are not comparable.
- `backtest_orb_vwap_momentum` renamed to `.py`.
- Charges added (`analysis/costs.py`): Rs 20 per order, STT 0.15% on sell, exchange
  0.03553% per side, SEBI, stamp 0.003% on buy, GST 18%. Lot size 65.
- Phase 1 report: `scripts/analyze_sessions.py`.
- Fixed the timestamp test that failed on some pandas versions (seen on 3.0.6).
- Optional recorder fix: records until 15:40 (F&O close since 2026-08-03), adds India VIX,
  restarts a stopped feed, adds strikes as NIFTY moves, marks the first candle after a
  gap partial, stops logging stale depth, and looks up contracts without rescanning the
  whole instrument list.

## 5. Status of the phases

| Phase | State |
|---|---|
| 1 Data analysis | Report built; not yet run on real data. OI and depth not in it. |
| 2 Strategy | Charges done. No new VIX strategy: choose it from real report results. |
| 3 Chart confirmation | Not started. `live_chart.html` is now available (and redesigned). |
| 4 Live orders | Not started. Needs owner approval, static IP, and request protection on the local server. |

## 6. Checks

- 81 tests pass with the overlay; 85 with the recorder fix (pandas 3.0.6 and 3.1.2).
- 113 tests pass after the 2026-12-16 changes (pandas, Python 3.12, Linux).
- Live page logic run in jsdom with a fake chart library: busy lock, strike switch, time-based
  sync. Streamlit "Load / repair" flow run with Streamlit AppTest and a fake backfill.
- Evaluation and report scripts ran on random synthetic data only; that proves they run,
  nothing about profit.
- Recorder loop ran against a fake feed (start and one reconnect).
- Not tested: Record button against a real feed, real Dhan connection, real data, Windows, the real chart library in a browser
  (layout, colours, scroll and zoom feel), the Market Portal warning on screen.

## 7. Limitations

- Rolling ATM history is not one contract. Trades are cut when the strike changes, and a
  3-minute candle with a change is only recognised after it closes. Treat backtests as rough.
  Fixed-strike data from the recorder is better.
- Earlier reported zero-cost losses: `backtest_n` -208.31, `orb_vwap_momentum` -222.06
  premium points. No strategy here has been shown to be profitable.
- Data after 2026-08-01 has been looked at already, so it is not an unseen test set.
- Cache completeness checks still assume a 15:30 close. Check what Dhan history returns
  for 15:30-15:39.
- Depth history exists only from what the recorder saves.
- Sync mode assumes the same candle size in all three panes (it uses the chart timeframe).
- `LIVECHART_CHARTS` and `LIVE_ORDERS` are read at startup only.
- Charges and lot size change; compare with a contract note and the instrument master.

## 8. Next steps

0. Run `python scripts/check_env_token.py`, then check the live chart and Market Portal
   in a browser (sync on and off).
1. Record full sessions and compare prices with the Dhan app.
2. Run the report with VIX; look only at rows marked `ok`.
3. Fix one VIX-filtered rule in advance, then test it on sessions recorded afterwards.
4. Paper trade before discussing Phase 4.

## 9. Working rules

- Read existing code first. Change backtest behaviour only to fix a stated error.
- Show the feature list before building a new phase. Add tests; say what was not tested.
- No real orders, credentials or local data in archives.
