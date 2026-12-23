##  File structure

```
param-trader/
  .env                      your secrets (never commit)
  requirements.txt
  config/
    settings.py             reads .env, paths, speed switches (LIVECHART_*, RECORDER_*)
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
    auth.py                 new access token from client id, PIN (.env) and a TOTP code typed at runtime; saves expiry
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
    token_gate.py           screen that asks for the TOTP code when the token has ended
    chart.py, interactive_chart.py, option_chart.py, option_panel.py
  scripts/
    test_connection.py      checks your token (hides secrets)
    check_env_token.py      shows which token is used and when it expires
    generate_token.py       asks for a TOTP code and saves a new access token in .env (only if the token has ended)
    fetch_history.py        download history
    fetch_vix.py            download India VIX candles
    record_live.py          live recorder (run during market hours)
    analyze_sessions.py     Phase 1 report
    evaluate_strategies.py  compare strategies, older vs recent data
    diagnose_backtest.py, study_support_bounce.py
    create_claude_code_handoff_zip.py
    bench_live_chart.py     times one live chart refresh under the .env speed switches
  tests/                    pytest suite
  data/                     everything that is saved (see section 9)
  handoff/                  brief for Claude Code
```
