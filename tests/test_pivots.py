from datetime import datetime, timedelta, timezone

from geometric_trader.core.models import Candle, PivotKind, Timeframe
from geometric_trader.engine.pivots import detect_pivots


def _c(i, o, h, l, c):
    return Candle(
        symbol="T",
        timeframe=Timeframe.M30,
        ts=datetime(2025, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=30 * i),
        open=o,
        high=h,
        low=l,
        close=c,
    )


def test_detects_single_pivot_high():
    candles = [
        _c(0, 100, 101, 99, 100.5),
        _c(1, 100.5, 101.5, 99.5, 101),
        _c(2, 101, 102, 100, 101.5),
        _c(3, 101.5, 105, 101, 104),  # pivot high
        _c(4, 104, 104.5, 102, 103),
        _c(5, 103, 103.5, 101, 102),
        _c(6, 102, 102.5, 100, 101),
    ]
    pivots = detect_pivots(candles, lookback=3)
    highs = [p for p in pivots if p.kind is PivotKind.HIGH]
    assert any(p.bar_index == 3 and p.price == 105 for p in highs)


def test_short_input_returns_empty():
    candles = [_c(i, 100, 101, 99, 100) for i in range(3)]
    assert detect_pivots(candles, lookback=5) == []
