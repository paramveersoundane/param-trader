# param-trader update, 2026-12-14

This is an overlay, not a whole project.

1. Back up your project folder.
2. Unzip over it.
3. Run `pip install -r requirements.txt`, then `python -m pytest -q`.
4. Delete `strategies/backtest_orb_vwap_momentum.PY` if it is still listed next to the
   `.py` file. On Windows, rename it to `.py` if the old capital extension remains.
5. Recorder fix (optional): `python optional_recorder_fix/apply.py`. It changes nothing
   if your live files differ from the ones I was given.

New commands (need your cached data):

    python scripts/analyze_sessions.py --fetch-vix
    python scripts/evaluate_strategies.py --lots 1

Details, limits and what was not tested: `handoff/claude_code_strategy_brief.md`.
