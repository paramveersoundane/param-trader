import pandas as pd

from analysis.indicators import supertrend


def test_supertrend_flips_direction():
    close = pd.Series([100 + i for i in range(30)] + [130 - 4 * i for i in range(20)], dtype=float)
    frame = pd.DataFrame({"high": close + 1, "low": close - 1, "close": close})
    out = supertrend(frame)
    assert out.direction.iloc[25] == 1 and out.direction.iloc[-1] == -1
    assert out.supertrend.iloc[:9].isna().all()
