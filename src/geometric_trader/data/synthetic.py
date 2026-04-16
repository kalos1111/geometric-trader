"""Synthetic market generator for tests and demos.

Produces a market with explicit support/resistance levels so the line engine
has something real to find. The generator mixes:
  - a slow uptrend
  - horizontal reaction levels that price bounces off
  - bounded noise

This is the source of truth for the end-to-end backtest test: we know where
the levels are, so we can assert the engine discovered them.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta

from geometric_trader.core.models import Candle, Timeframe


class SyntheticSource:
    def __init__(
        self,
        *,
        base_price: float = 100.0,
        support: float | None = None,
        resistance: float | None = None,
        drift_per_bar: float = 0.01,
        noise: float = 0.20,
        seed: int = 1337,
    ) -> None:
        self.base_price = base_price
        self.support = support if support is not None else base_price - 3.0
        self.resistance = resistance if resistance is not None else base_price + 3.0
        self.drift_per_bar = drift_per_bar
        self.noise = noise
        self.seed = seed

    def fetch(
        self,
        symbol: str,
        timeframe: Timeframe,
        start: datetime,
        end: datetime,
    ) -> list[Candle]:
        rng = random.Random(self.seed + hash((symbol, timeframe.value)) % 10_000)
        step = timedelta(minutes=timeframe.minutes)
        candles: list[Candle] = []
        price = self.base_price
        ts = start
        i = 0
        while ts < end:
            target = self.base_price + self.drift_per_bar * i * 0.1
            pull = (target - price) * 0.05
            bounce = 0.0
            if price <= self.support:
                bounce = (self.support - price) * 0.6 + rng.uniform(0.0, self.noise)
            elif price >= self.resistance:
                bounce = -(price - self.resistance) * 0.6 - rng.uniform(0.0, self.noise)
            shock = rng.gauss(0, self.noise)
            move = pull + bounce + shock
            open_ = price
            close = price + move
            high = max(open_, close) + abs(rng.gauss(0, self.noise * 0.5))
            low = min(open_, close) - abs(rng.gauss(0, self.noise * 0.5))
            # Soft-clamp wicks against the boundaries so the levels stay visible.
            if low < self.support - self.noise:
                low = self.support - self.noise * 0.5
            if high > self.resistance + self.noise:
                high = self.resistance + self.noise * 0.5

            candles.append(
                Candle(
                    symbol=symbol,
                    timeframe=timeframe,
                    ts=ts,
                    open=open_,
                    high=high,
                    low=low,
                    close=close,
                    volume=1000 + rng.uniform(0, 500),
                )
            )
            price = close
            ts += step
            i += 1

        return candles


__all__ = ["SyntheticSource"]
