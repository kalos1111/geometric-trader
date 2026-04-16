"""Rule-based geometric strategy.

Entry:
  - No open trade
  - Price is within entry_proximity_pct of a validated line
  - That line has >= min_confluence timeframes confirming near this price
  - The latest closed candle shows a bounce pattern off that line
  - Conviction is derived from confluence count and line quality

Exit (when holding):
  - Target reached AND latest candle shows rejection → TAKE PROFIT
  - N consecutive candles closed through the entry line → GEOMETRY_BREAK
  - Otherwise HOLD

The runner/broker handles emergency stops and death line. The strategy only
speaks in terms of geometric conditions.
"""

from __future__ import annotations

from geometric_trader.core.models import (
    Candle,
    Conviction,
    Decision,
    DecisionAction,
    ExitReason,
    Line,
    MarketContext,
    Timeframe,
    TradeDirection,
)
from geometric_trader.strategy.base import StrategyConfig


class GeometricStrategy:
    def __init__(self, config: StrategyConfig | None = None) -> None:
        self.config = config or StrategyConfig()

    def decide(self, ctx: MarketContext) -> Decision:
        if ctx.open_trade is not None:
            return self._decide_exit(ctx)
        return self._decide_entry(ctx)

    # ------------------------------------------------------------------
    # Entry
    # ------------------------------------------------------------------

    def _decide_entry(self, ctx: MarketContext) -> Decision:
        if len(ctx.recent_candles) < 3:
            return _hold("insufficient-candles")

        nearby = ctx.nearby_lines(self.config.entry_proximity_pct)
        if not nearby:
            return _hold("no-nearby-lines")

        confluence_by_price = _group_by_price(nearby, ctx.price, self.config.entry_proximity_pct)
        best_price_cluster = max(confluence_by_price.values(), key=lambda ls: len(ls))
        confluence = _unique_timeframes(best_price_cluster)

        if confluence < self.config.min_confluence:
            return _hold(f"confluence={confluence}<{self.config.min_confluence}")

        anchor_line = max(best_price_cluster, key=lambda tl: tl[1].quality)[1]
        if anchor_line.touch_count < 4:
            return _hold(f"line-quality-low touches={anchor_line.touch_count}")

        latest = ctx.recent_candles[-1]
        prev = ctx.recent_candles[-2]

        direction = _direction_from_line(anchor_line, ctx.price)
        if not _is_bounce_pattern(direction, anchor_line.price_at(ctx.now), prev, latest):
            return _hold("no-bounce-pattern")

        min_dist = self.config.min_target_distance_pct
        target = (
            ctx.next_line_above(min_distance_pct=min_dist)
            if direction is TradeDirection.LONG
            else ctx.next_line_below(min_distance_pct=min_dist)
        )
        if target is None:
            return _hold("no-target-line")

        conviction = _score_conviction(confluence, anchor_line)
        if _cmp_conviction(conviction, self.config.min_conviction) < 0:
            return _hold(f"conviction={conviction.value}<min")

        return Decision(
            action=DecisionAction.ENTER,
            direction=direction,
            conviction=conviction,
            risk_pct=self.config.conviction_risk[conviction],
            reason=f"bounce@{anchor_line.price_at(ctx.now):.2f} conf={confluence} q={anchor_line.quality:.1f}",
        )

    # ------------------------------------------------------------------
    # Exit
    # ------------------------------------------------------------------

    def _decide_exit(self, ctx: MarketContext) -> Decision:
        trade = ctx.open_trade
        assert trade is not None

        latest = ctx.recent_candles[-1]
        entry_line = trade.entry_line_snapshot
        target_line = trade.target_line_snapshot

        # Target hit with rejection?
        if target_line is not None:
            target_price = target_line.price_at(ctx.now)
            if _reached_target(trade.direction, latest, target_price) and _is_rejection(
                trade.direction, latest, self.config.target_rejection_wick_pct
            ):
                return Decision(
                    action=DecisionAction.EXIT,
                    exit_reason=ExitReason.TARGET_HIT,
                    reason="target-rejection",
                )

        # Geometry break?
        if entry_line is not None:
            entry_line_price = entry_line.price_at(ctx.now)
            if _candle_closed_through(trade.direction, latest, entry_line_price):
                if trade.warning_candles + 1 >= self.config.exit_confirmation_candles:
                    return Decision(
                        action=DecisionAction.EXIT,
                        exit_reason=ExitReason.GEOMETRY_BREAK,
                        reason="geometry-break",
                    )

        return _hold("holding")


# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------


def _hold(reason: str) -> Decision:
    return Decision(action=DecisionAction.HOLD, reason=reason)


def _group_by_price(
    nearby: list[tuple[Timeframe, Line]],
    price: float,
    tolerance_pct: float,
) -> dict[int, list[tuple[Timeframe, Line]]]:
    """Group touching lines by price bucket so multi-TF confluence counts cleanly."""
    bucket_size = max(price * tolerance_pct, 1e-9)
    buckets: dict[int, list[tuple[Timeframe, Line]]] = {}
    for tf, line in nearby:
        key = round(line.anchor1_price / bucket_size)
        buckets.setdefault(key, []).append((tf, line))
    return buckets


def _unique_timeframes(cluster: list[tuple[Timeframe, Line]]) -> int:
    return len({tf for tf, _ in cluster})


def _direction_from_line(line: Line, price: float) -> TradeDirection:
    return TradeDirection.LONG if line.anchor1_price <= price else TradeDirection.SHORT


def _is_bounce_pattern(
    direction: TradeDirection, line_price: float, prev: Candle, latest: Candle
) -> bool:
    if latest.total_range <= 0:
        return False
    body_ratio = latest.body_size / latest.total_range
    if body_ratio < 0.25:
        return False

    if direction is TradeDirection.LONG:
        wick_touched = latest.low <= line_price * 1.003
        body_above = latest.body_bottom >= line_price * 0.997
        return wick_touched and body_above and latest.is_green
    wick_touched = latest.high >= line_price * 0.997
    body_below = latest.body_top <= line_price * 1.003
    return wick_touched and body_below and not latest.is_green


def _reached_target(direction: TradeDirection, latest: Candle, target_price: float) -> bool:
    if direction is TradeDirection.LONG:
        return latest.high >= target_price
    return latest.low <= target_price


def _is_rejection(direction: TradeDirection, candle: Candle, wick_pct: float) -> bool:
    rng = candle.total_range
    if rng <= 0:
        return False
    if direction is TradeDirection.LONG:
        return (candle.upper_wick / rng) >= wick_pct
    return (candle.lower_wick / rng) >= wick_pct


def _candle_closed_through(
    direction: TradeDirection, candle: Candle, line_price: float
) -> bool:
    if direction is TradeDirection.LONG:
        return candle.close < line_price
    return candle.close > line_price


_CONVICTION_ORDER = {
    Conviction.LOW: 0,
    Conviction.MODERATE: 1,
    Conviction.HIGH: 2,
    Conviction.ULTRA: 3,
}


def _cmp_conviction(a: Conviction, b: Conviction) -> int:
    return _CONVICTION_ORDER[a] - _CONVICTION_ORDER[b]


def _score_conviction(confluence: int, line: Line) -> Conviction:
    score = confluence + (1 if line.is_gold else 0) + (line.touch_count // 5)
    if score >= 6:
        return Conviction.ULTRA
    if score >= 4:
        return Conviction.HIGH
    if score >= 3:
        return Conviction.MODERATE
    return Conviction.LOW
