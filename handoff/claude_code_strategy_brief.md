# Handoff: param-trader (NIFTY weekly option buying)

Updated: 2026-12-14. Written from the code in the two source ZIPs plus this update.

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
- Session report and charge-aware evaluation (new).

## 3. Mismatch to resolve first

The source ZIPs do not match the earlier description of the live chart:

- The recorder in them does not record India VIX (the optional fix adds it).
- The backfill fetches NIFTY and one strike, with no VIX.
- `core/live_chart.html` was not in them (only Python was packaged), so the chart page,
  paper orders, signal text and browser indicators were not reviewed.

Check whether `param_trader_live_chart_v2.zip` and `param_trader_signal_banner.zip` were
applied. The packaging script now includes `core/*.html`.

## 4. Changed in this update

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
| 3 Chart confirmation | Not started. Needs the current `live_chart.html`. |
| 4 Live orders | Not started. Needs owner approval, static IP, and request protection on the local server. |

## 6. Checks

- 81 tests pass with the overlay; 85 with the recorder fix (pandas 3.0.6 and 3.1.2).
- Evaluation and report scripts ran on random synthetic data only; that proves they run,
  nothing about profit.
- Recorder loop ran against a fake feed (start and one reconnect).
- Not tested: real Dhan connection, real data, Windows, the browser chart.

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
- Charges and lot size change; compare with a contract note and the instrument master.

## 8. Next steps

1. Record full sessions and compare prices with the Dhan app.
2. Run the report with VIX; look only at rows marked `ok`.
3. Fix one VIX-filtered rule in advance, then test it on sessions recorded afterwards.
4. Paper trade before discussing Phase 4.

## 9. Working rules

- Read existing code first. Change backtest behaviour only to fix a stated error.
- Show the feature list before building a new phase. Add tests; say what was not tested.
- No real orders, credentials or local data in archives.
