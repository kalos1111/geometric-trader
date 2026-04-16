"""Broker protocol + config. The death line lives here — it cannot be
disabled by a strategy config change."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from geometric_trader.core.models import Candle, Line, Trade, TradeDirection


class DeathLineHit(Exception):
    """Raised when account equity falls below the death line."""


@dataclass(frozen=True)
class BrokerConfig:
    starting_equity: float = 10_000.0
    death_line_pct: float = 0.75
    max_concurrent_positions: int = 10
    max_total_risk_pct: float = 0.30
    slippage_pct: float = 0.0005
    emergency_stop_pct: float = 0.15
    max_notional_per_trade_pct: float = 0.50


class Broker(Protocol):
    config: BrokerConfig
    equity: float
    peak_equity: float

    def open_trade(
        self,
        *,
        symbol: str,
        direction: TradeDirection,
        ts: datetime,
        mark_price: float,
        risk_pct: float,
        conviction,
        entry_line: Line | None,
        target_line: Line | None,
        reason: str,
    ) -> Trade | None: ...

    def close_trade(
        self,
        trade: Trade,
        *,
        ts: datetime,
        mark_price: float,
        reason,
    ) -> Trade: ...

    def mark_to_market(self, candle: Candle) -> None: ...

    def open_trade_for(self, symbol: str) -> Trade | None: ...
