"""Strategy protocol.

The contract: one function in, one decision out. The same Strategy instance
runs in backtest and live — the runner is the only thing that differs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from geometric_trader.core.models import Conviction, Decision, MarketContext


@dataclass(frozen=True)
class StrategyConfig:
    min_confluence: int = 2
    entry_proximity_pct: float = 0.010
    min_target_distance_pct: float = 0.015
    target_rejection_wick_pct: float = 0.40
    exit_confirmation_candles: int = 3
    emergency_stop_pct: float = 0.15
    slippage_pct: float = 0.0005
    min_conviction: Conviction = Conviction.LOW
    conviction_risk: dict[Conviction, float] = field(
        default_factory=lambda: {
            Conviction.LOW: 0.008,
            Conviction.MODERATE: 0.020,
            Conviction.HIGH: 0.040,
            Conviction.ULTRA: 0.075,
        }
    )


class Strategy(Protocol):
    """Pure decision function. No I/O, no global state beyond self."""

    config: StrategyConfig

    def decide(self, ctx: MarketContext) -> Decision: ...
