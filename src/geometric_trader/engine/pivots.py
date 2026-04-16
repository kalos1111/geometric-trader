"""Pivot detection. Pure function over candles."""

from __future__ import annotations

from geometric_trader.core.models import Candle, Pivot, PivotKind


def detect_pivots(candles: list[Candle], lookback: int = 5) -> list[Pivot]:
    """Fractal-style pivots: a bar is a pivot if it is the extreme over ±lookback.

    Returns pivots of all four kinds (HIGH, LOW, BODY_TOP, BODY_BOTTOM). A bar
    can contribute multiple pivots (e.g. both HIGH and BODY_TOP).
    """
    if len(candles) < 2 * lookback + 1:
        return []

    pivots: list[Pivot] = []
    for i in range(lookback, len(candles) - lookback):
        c = candles[i]
        window = candles[i - lookback : i + lookback + 1]

        if c.high == max(w.high for w in window):
            pivots.append(_mk(c, PivotKind.HIGH, c.high, i))
        if c.low == min(w.low for w in window):
            pivots.append(_mk(c, PivotKind.LOW, c.low, i))
        if c.body_top == max(w.body_top for w in window):
            pivots.append(_mk(c, PivotKind.BODY_TOP, c.body_top, i))
        if c.body_bottom == min(w.body_bottom for w in window):
            pivots.append(_mk(c, PivotKind.BODY_BOTTOM, c.body_bottom, i))

    return pivots


def _mk(c: Candle, kind: PivotKind, price: float, idx: int) -> Pivot:
    return Pivot(
        symbol=c.symbol,
        timeframe=c.timeframe,
        ts=c.ts,
        price=price,
        kind=kind,
        bar_index=idx,
    )
