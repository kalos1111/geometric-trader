"""Pivot-based line discovery.

Algorithm:
  1. Detect pivots (swing highs, lows, body extremes).
  2. For each pair of same-kind pivots with a minimum bar gap, draw a line.
  3. Count touches across all candles; keep lines with >= min_touches.
  4. Deduplicate: cluster near-identical horizontals and diagonals.
  5. Detect "gold" strongholds as horizontals with very high touch counts.

This is O(P^2) where P is the number of pivots — typically a few hundred in
a 4-month window — instead of O(C^2) over all candles.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from geometric_trader.core.models import (
    Candle,
    Line,
    LineDirection,
    LineKind,
    Pivot,
    PivotKind,
    Timeframe,
)
from geometric_trader.engine.pivots import detect_pivots
from geometric_trader.engine.touches import count_touches


@dataclass(frozen=True)
class LineEngineConfig:
    pivot_lookback: int = 5
    touch_tolerance_pct: float = 0.0025
    min_touches: int = 3
    min_pivot_gap_bars: int = 5
    dedup_horizontal_pct: float = 0.0015
    dedup_diagonal_slope_pct: float = 0.10
    dedup_diagonal_price_pct: float = 0.003
    gold_touch_threshold: int = 8


_CONNECTION_KINDS: tuple[PivotKind, ...] = (
    PivotKind.HIGH,
    PivotKind.LOW,
    PivotKind.BODY_TOP,
    PivotKind.BODY_BOTTOM,
)


class LineEngine:
    """Per (symbol, timeframe) line store. Supports full-rescan and incremental updates.

    Designed as pure state over candles — persistence is a caller's concern.
    """

    def __init__(
        self,
        symbol: str,
        timeframe: Timeframe,
        config: LineEngineConfig | None = None,
    ) -> None:
        self.symbol = symbol
        self.timeframe = timeframe
        self.config = config or LineEngineConfig()
        self.lines: list[Line] = []
        self._last_scanned_ts: datetime | None = None

    # --- public API -------------------------------------------------------

    def rebuild(self, candles: list[Candle]) -> list[Line]:
        """Full rescan. Use on initialization."""
        self.lines = []
        self._last_scanned_ts = None
        if not candles:
            return []

        pivots = detect_pivots(candles, lookback=self.config.pivot_lookback)
        candidates = self._candidates_from_pivots(pivots)
        validated = self._validate(candidates, candles)
        deduped = self._dedupe(validated)
        self._mark_gold(deduped)
        self.lines = deduped
        self._last_scanned_ts = candles[-1].ts
        return self.lines

    def update(self, all_candles: list[Candle]) -> list[Line]:
        """Incremental update. Re-counts touches on existing lines against the full
        candle list, then looks for new lines using only recent pivots.
        Keeping this simple beats a cleverer partial update that drifts from a
        full rebuild.
        """
        if self._last_scanned_ts is None or not self.lines:
            return self.rebuild(all_candles)

        # Re-count touches on existing lines; this is cheap and keeps them honest.
        for line in self.lines:
            count, stamps = count_touches(line, all_candles, self.config.touch_tolerance_pct)
            line.touch_count = count
            line.touch_ts = stamps

        # Look for new lines: pair recent pivots with historical pivots only,
        # not all-pairs over all pivots. Cap candidates to keep updates fast.
        tail = [c for c in all_candles if c.ts > self._last_scanned_ts]
        if tail:
            recent_window_start = len(all_candles) - len(tail) - 2 * self.config.pivot_lookback
            recent_window_start = max(0, recent_window_start)
            recent_window = all_candles[recent_window_start:]
            recent_pivots = detect_pivots(recent_window, lookback=self.config.pivot_lookback)
            if recent_pivots:
                all_pivots = detect_pivots(all_candles, lookback=self.config.pivot_lookback)
                recent_ts = {p.ts for p in recent_pivots}
                candidates = self._candidates_recent_only(all_pivots, recent_ts)
                if len(candidates) > 2000:
                    candidates = candidates[:2000]
                validated = self._validate(candidates, all_candles)
                merged = self._dedupe(self.lines + validated)
                self._mark_gold(merged)
                self.lines = merged

        self._last_scanned_ts = all_candles[-1].ts
        return self.lines

    # --- internals --------------------------------------------------------

    def _candidates_recent_only(
        self, pivots: list[Pivot], recent_ts: set
    ) -> list[Line]:
        """Only pairs where at least one pivot is recent — O(R*P) not O(P^2)."""
        by_kind: dict[PivotKind, list[Pivot]] = {k: [] for k in _CONNECTION_KINDS}
        for p in pivots:
            by_kind[p.kind].append(p)

        out: list[Line] = []
        for kind in _CONNECTION_KINDS:
            group = by_kind[kind]
            recent = [p for p in group if p.ts in recent_ts]
            for r in recent:
                for p in group:
                    if p is r:
                        continue
                    a, b = (p, r) if p.bar_index < r.bar_index else (r, p)
                    if b.bar_index - a.bar_index < self.config.min_pivot_gap_bars:
                        continue
                    out.append(self._make_line(a, b))
        return out

    def _candidates_from_pivots(self, pivots: list[Pivot]) -> list[Line]:
        by_kind: dict[PivotKind, list[Pivot]] = {k: [] for k in _CONNECTION_KINDS}
        for p in pivots:
            by_kind[p.kind].append(p)

        out: list[Line] = []
        for kind in _CONNECTION_KINDS:
            group = by_kind[kind]
            for i in range(len(group)):
                for j in range(i + 1, len(group)):
                    a, b = group[i], group[j]
                    if b.bar_index - a.bar_index < self.config.min_pivot_gap_bars:
                        continue
                    out.append(self._make_line(a, b))
        return out

    def _make_line(self, a: Pivot, b: Pivot) -> Line:
        minutes = (b.ts - a.ts).total_seconds() / 60.0
        slope = 0.0 if minutes == 0 else (b.price - a.price) / minutes

        if a.price == 0:
            pct_change = 0.0
        else:
            pct_change = abs(b.price - a.price) / a.price

        kind = LineKind.HORIZONTAL if pct_change < 0.001 else LineKind.DIAGONAL
        if kind is LineKind.HORIZONTAL:
            direction = LineDirection.FLAT
            slope = 0.0
            avg = (a.price + b.price) / 2.0
            a_price, b_price = avg, avg
        else:
            direction = LineDirection.UP if slope > 0 else LineDirection.DOWN
            a_price, b_price = a.price, b.price

        return Line(
            symbol=a.symbol,
            timeframe=a.timeframe,
            kind=kind,
            direction=direction,
            anchor1_ts=a.ts,
            anchor1_price=a_price,
            anchor2_ts=b.ts,
            anchor2_price=b_price,
            slope_per_minute=slope,
        )

    def _validate(self, candidates: list[Line], candles: list[Candle]) -> list[Line]:
        validated: list[Line] = []
        for line in candidates:
            count, stamps = count_touches(line, candles, self.config.touch_tolerance_pct)
            if count >= self.config.min_touches:
                line.touch_count = count
                line.touch_ts = stamps
                validated.append(line)
        return validated

    def _dedupe(self, lines: list[Line]) -> list[Line]:
        lines = sorted(lines, key=lambda lin: lin.quality, reverse=True)
        kept: list[Line] = []
        for cand in lines:
            if not any(self._is_duplicate(cand, k) for k in kept):
                kept.append(cand)
        return kept

    def _is_duplicate(self, a: Line, b: Line) -> bool:
        if a.kind is not b.kind:
            return False
        if a.kind is LineKind.HORIZONTAL:
            if a.anchor1_price <= 0:
                return False
            return abs(a.anchor1_price - b.anchor1_price) / a.anchor1_price <= self.config.dedup_horizontal_pct
        # diagonal: similar slope AND similar start price
        if a.anchor1_price <= 0:
            return False
        slope_denom = abs(a.slope_per_minute) if a.slope_per_minute != 0 else 1e-9
        slope_diff = abs(a.slope_per_minute - b.slope_per_minute) / slope_denom
        price_diff = abs(a.anchor1_price - b.anchor1_price) / a.anchor1_price
        return slope_diff <= self.config.dedup_diagonal_slope_pct and price_diff <= self.config.dedup_diagonal_price_pct

    def _mark_gold(self, lines: list[Line]) -> None:
        for line in lines:
            if line.kind is LineKind.HORIZONTAL and line.touch_count >= self.config.gold_touch_threshold:
                line.is_gold = True
