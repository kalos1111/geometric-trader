"""Touch counting. A touch is when a candle's OHLC/body comes close to a line."""

from __future__ import annotations

from geometric_trader.core.models import Candle, Line


def is_touch(candle: Candle, line: Line, tolerance_pct: float) -> bool:
    line_price = line.price_at(candle.ts)
    if line_price <= 0:
        return False
    tol = line_price * tolerance_pct
    points = (candle.high, candle.low, candle.body_top, candle.body_bottom)
    return any(abs(p - line_price) <= tol for p in points)


def count_touches(
    line: Line, candles: list[Candle], tolerance_pct: float
) -> tuple[int, list]:
    count = 0
    stamps = []
    for c in candles:
        if is_touch(c, line, tolerance_pct):
            count += 1
            stamps.append(c.ts)
    return count, stamps
