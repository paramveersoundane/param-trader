import pytest

from core import live_recorder as rec
from core import paper_trades


def test_open_close_and_keep(tmp_path, monkeypatch):
    monkeypatch.setattr(rec, "LIVE_DIR", tmp_path / "live")
    trade = dict(id=1, name="PE_25900", expiry="2026-12-15", entry=92.3, sl=82.3, target=107.3)
    paper_trades.save(trade)
    with pytest.raises(ValueError):
        paper_trades.save({**trade, "id": 2})
    paper_trades.save({**trade, "closed": "Target", "out": 107.3})
    rows = paper_trades.save({**trade, "closed": "manual", "out": 1})
    assert len(rows) == 1 and rows[0]["reason"] == "Target" and float(rows[0]["points"]) == 15
    assert 0 < float(rows[0]["charges_rs"]) < 100 and float(paper_trades.load()[0]["net_rs"]) > 800
