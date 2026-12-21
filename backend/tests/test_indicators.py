import pytest

from app.services import indicators as ind

# Classic Wilder RSI example closes (as used in the StockCharts ChartSchool table).
# Exact Wilder arithmetic (verified by hand): avg gain 0.238571, avg loss 0.100000
# -> RSI 70.464; next value 66.250. The published table rounds intermediate values.
RSI_CLOSES = [
    44.34,
    44.09,
    44.15,
    43.61,
    44.33,
    44.83,
    45.10,
    45.42,
    45.84,
    46.08,
    45.89,
    46.03,
    45.61,
    46.28,
    46.28,
    46.00,
]


def test_rsi_matches_reference():
    r = ind.rsi(RSI_CLOSES, 14)
    assert r[13] is None
    assert r[14] == pytest.approx(70.464, abs=0.001)
    assert r[15] == pytest.approx(66.250, abs=0.001)


def test_rsi_extremes():
    assert ind.rsi(list(range(1, 30)), 14)[-1] == 100.0
    assert ind.rsi([5.0] * 30, 14)[-1] == 50.0


def test_sma_and_ema():
    assert ind.sma([1, 2, 3, 4, 5], 3) == [None, None, 2, 3, 4]
    e = ind.ema([1, 2, 3, 4, 5], 3)
    assert e[:2] == [None, None]
    assert e[2] == 2  # seeded with SMA
    assert e[3] == pytest.approx(3.0)  # 4*0.5 + 2*0.5
    assert e[4] == pytest.approx(4.0)


def test_macd_on_constant_series_is_zero():
    line, sig, hist = ind.macd([10.0] * 60)
    assert line[-1] == pytest.approx(0) and sig[-1] == pytest.approx(0) and hist[-1] == pytest.approx(0)
    assert line[24] is None and line[25] is not None
    assert sig[25 + 7] is None and sig[25 + 8] is not None


def test_macd_positive_in_uptrend():
    _, _, hist = ind.macd([float(i) for i in range(1, 80)])
    line, _, _ = ind.macd([float(i) for i in range(1, 80)])
    assert line[-1] > 0
    assert hist[-1] == pytest.approx(0, abs=1e-6)  # linear trend: MACD constant, hist -> 0


def test_bollinger_constant_has_zero_width():
    lo, mid, up = ind.bollinger([3.0] * 25)
    assert lo[-1] == mid[-1] == up[-1] == 3.0
    assert lo[18] is None


def test_atr_constant_range():
    n = 30
    highs, lows, closes = [11.0] * n, [9.0] * n, [10.0] * n
    assert ind.atr(highs, lows, closes)[-1] == pytest.approx(2.0)


def test_max_drawdown():
    assert ind.max_drawdown_pct([100, 120, 60, 130, 117]) == pytest.approx(50.0)
    assert ind.max_drawdown_pct([1, 2, 3]) == 0


def test_volatility_zero_for_constant_growth():
    assert ind.volatility_pct([100 * 1.01**i for i in range(50)]) == pytest.approx(0, abs=1e-9)
    assert ind.volatility_pct([1.0]) is None


def test_swing_levels_find_repeated_support():
    lows = [10, 9, 8, 9, 10, 11, 10, 9, 8.05, 9, 10, 11, 12]
    highs = [x + 1 for x in lows]
    levels = ind.swing_levels(highs, lows, window=2)
    assert any(abs(lv - 8.025) < 0.01 for lv in levels)


def test_pct_change():
    assert ind.pct_change([100, 110], 1) == pytest.approx(10)
    assert ind.pct_change([100], 5) is None
