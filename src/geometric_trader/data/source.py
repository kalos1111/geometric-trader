"""DataSource protocol. Any source — Polygon, yfinance, parquet cache,
synthetic — implements this one method. Backtest and live both consume it."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from geometric_trader.core.models import Candle, Timeframe


class DataSource(Protocol):
    def fetch(
        self,
        symbol: str,
        timeframe: Timeframe,
        start: datetime,
        end: datetime,
    ) -> list[Candle]: ...
