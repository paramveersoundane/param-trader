"""Fetch one year of 1-minute India VIX candles into the local cache."""
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.instrument_master import restore_india_vix
from core.market_data import fetch_intraday, save_cached

vix = restore_india_vix()
if vix is None:
    sys.exit("Fetch the instrument list in the Market Portal first.")
frame = fetch_intraday(vix, 1, date.today() - timedelta(days=365), date.today())
if frame.empty:
    sys.exit("Dhan returned no VIX candles.")
save_cached(vix, 1, frame)
print(f"Saved {len(frame)} rows, {frame.index[0]:%d %b %Y} to {frame.index[-1]:%d %b %Y}")
