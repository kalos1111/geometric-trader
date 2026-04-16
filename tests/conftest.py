from datetime import datetime, timedelta, timezone

import pytest

from geometric_trader.core.models import Candle, Timeframe


def _make(
    i: int,
    open_: float,
    high: float,
    low: float,
    close: float,
    *,
    symbol: str = "TEST",
    tf: Timeframe = Timeframe.M30,
    start: datetime = datetime(2025, 1, 1, tzinfo=timezone.utc),
) -> Candle:
    return Candle(
        symbol=symbol,
        timeframe=tf,
        ts=start + timedelta(minutes=tf.minutes * i),
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=1000.0,
    )


@pytest.fixture
def flat_with_pokes() -> list[Candle]:
    """A market with four clean pivot-low touches at exactly 100.0, each
    separated by higher bars so fractal pivot detection finds them cleanly."""
    rows = []
    plan = [
        (102.0, 103.0, 101.5, 102.5),
        (102.5, 103.5, 102.0, 103.0),
        (103.0, 103.5, 100.0, 102.5),  # pivot low #1
        (102.5, 103.2, 102.0, 102.8),
        (102.8, 104.0, 102.5, 103.5),
        (103.5, 104.0, 103.0, 103.5),
        (103.5, 104.0, 100.0, 102.5),  # pivot low #2
        (102.5, 103.0, 102.0, 102.8),
        (102.8, 103.5, 102.5, 103.0),
        (103.0, 104.0, 102.8, 103.5),
        (103.5, 104.2, 100.0, 102.5),  # pivot low #3
        (102.5, 103.0, 102.0, 102.8),
        (102.8, 103.5, 102.5, 103.0),
        (103.0, 104.0, 102.8, 103.5),
        (103.5, 104.2, 100.0, 102.5),  # pivot low #4
        (102.5, 103.0, 102.0, 102.8),
        (102.8, 103.5, 102.5, 103.0),
    ]
    for i, (o, h, low, c) in enumerate(plan):
        rows.append(_make(i, o, h, low, c))
    return rows
