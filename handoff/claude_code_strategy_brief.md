# Claude Code Handoff: NIFTY Strategy Backtest

Prepared: 2026-12-12

## Purpose

Review the NIFTY options strategy backtest and make it reliable using the historical
data already cached in the original `param-trader` workspace. Reuse complete local
sessions and fetch only fields or sessions that are actually missing. Do not solve
missing inputs by re-downloading the whole history.

## What is already built

- Streamlit strategy selection from Python files in `strategies/`.
- A shared `StrategyContext` and backtest result contract.
- NIFTY spot and rolling ATM weekly CE/PE one-minute CSV caches, aggregated to
  three-minute bars for strategy runs.
- Wilder ATR, EMA, VWAP, previous-session pivots, stop/target execution, per-unit
  premium P&L, and configurable fees/slippage.
- A local historical-data index at `data/history_index.json`.
- Per-strategy saved result snapshots and compact LLM summaries.
- A rolling-option cache parser that can retain the returned per-candle `spot` and
  `strike`; a position is closed at the last available mark when its strike changes.

The active strategy is `backtest_orb_vwap_momentum.PY` (Filtered Pivot Reversal).
`backtest_n.py` is the editable EMA/VWAP + support/resistance strategy. Both use the
shared simulator.

## Existing local historical data

The original workspace has a broader local `data/` library. Its index currently lists:

- NIFTY 1-minute: 2025-12-12 through 2026-12-11, 92,394 rows.
- Rolling ATM CE 1-minute: same date span, 92,790 rows across 245 sessions;
  strike metadata is complete.
- Rolling ATM PE 1-minute: same date span, 92,790 rows across 245 sessions;
  strike metadata is complete.
- Additional NIFTY 5/15-minute caches, selected option-contract 5-minute caches,
  a Dhan security master, and India VIX metadata.

The CE/PE CSVs previously contained OHLCV only, which is why the roll-aware backtest
asked for strike metadata. The cache-first backfill has now completed for all 245
indexed sessions on both sides. The local cache reports complete strike metadata for
CE and PE; no further historical fetch is required for this backtest input.

## Local execution check

On 2026-12-12, both discovered strategy scripts ran against the local one-year caches
with no Dhan request, using the default zero-fee/zero-slippage settings:

- `backtest_n`: 30,632 aligned 3-minute bars, 38 trades, -208.31 net premium points/unit.
- `backtest_orb_vwap_momentum`: 30,632 aligned 3-minute bars, 56 trades, -222.06 net
  premium points/unit.

These are simulator outputs, not a claim of profitability. Re-evaluate the strategy
logic and rolling-contract assumptions before drawing conclusions.

The primary ZIP intentionally does not contain `data/`, CSVs, saved backtest results,
or `.env`. The supplemental `claude_code_strategy_remaining_python.zip` contains the
project's remaining Python source and test files not present in the primary ZIP,
including `app/option_panel.py` and `app/option_chart.py`. Share both ZIPs for the
complete Python source handoff. Claude Code should use the local library if operating
in the original workspace. The inventory is `data/history_index.json`.

## Important data limitation

Dhan's expired-options endpoint used here is rolling ATM, not an archive of a single
fixed option security ID/expiry. The returned strike identifies the contract represented
by each candle. The simulator must not use a new strike's OHLC to close an old-strike
position; it closes at the last valid old-strike mark. Do not describe this as continuous
fixed-contract history.

## Slippage

Slippage is an assumed adverse execution cost, in basis points per side. One basis point
is 0.01%; the default is 0. At 10 bps and a premium of 100, a long trade models entry at
100.10 and exit at 99.90. Fees are separate. P&L is premium points per unit, not
lot-adjusted.

## Request for Claude Code

1. Inspect the included strategy, simulator, cache, UI gate, and focused tests.
2. Confirm the strategy consumes the existing local history and identify any missing
   metadata before proposing more fetches.
3. Keep the implementation cache-first and narrowly scoped. Preserve successful cached
   sessions if a later request fails.
4. Add or update focused tests for any behavior changed, then report test results and
   exact remaining data gaps.
5. Do not place orders, expose credentials, include local data in generated archives,
   or make network requests without the workspace owner's explicit approval.

The bundle is a focused source-and-test handoff, not a complete runnable clone of the
application. The original workspace remains the source of truth for other app modules
and local historical data.


Also i want to use this on live feed from dhan api .

