"""Core domain models. Pure Pydantic — no I/O, no side effects."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, computed_field


class Timeframe(str, Enum):
    M5 = "M5"
    M10 = "M10"
    M15 = "M15"
    M30 = "M30"
    H1 = "H1"
    H4 = "H4"

    @property
    def minutes(self) -> int:
        return {"M5": 5, "M10": 10, "M15": 15, "M30": 30, "H1": 60, "H4": 240}[self.value]


class PivotKind(str, Enum):
    HIGH = "HIGH"
    LOW = "LOW"
    BODY_TOP = "BODY_TOP"
    BODY_BOTTOM = "BODY_BOTTOM"


class LineKind(str, Enum):
    HORIZONTAL = "HORIZONTAL"
    DIAGONAL = "DIAGONAL"


class LineDirection(str, Enum):
    UP = "UP"
    DOWN = "DOWN"
    FLAT = "FLAT"


class TradeDirection(str, Enum):
    LONG = "LONG"
    SHORT = "SHORT"


class TradeStatus(str, Enum):
    OPEN = "OPEN"
    CLOSED_WIN = "CLOSED_WIN"
    CLOSED_LOSS = "CLOSED_LOSS"
    CLOSED_BREAKEVEN = "CLOSED_BREAKEVEN"


class ExitReason(str, Enum):
    GEOMETRY_BREAK = "GEOMETRY_BREAK"
    TARGET_HIT = "TARGET_HIT"
    EMERGENCY_STOP = "EMERGENCY_STOP"
    FLATTEN = "FLATTEN"


class Conviction(str, Enum):
    LOW = "LOW"
    MODERATE = "MODERATE"
    HIGH = "HIGH"
    ULTRA = "ULTRA"


class DecisionAction(str, Enum):
    HOLD = "HOLD"
    ENTER = "ENTER"
    EXIT = "EXIT"


class Candle(BaseModel):
    model_config = ConfigDict(frozen=True)

    symbol: str
    timeframe: Timeframe
    ts: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_green(self) -> bool:
        return self.close >= self.open

    @computed_field  # type: ignore[prop-decorator]
    @property
    def body_top(self) -> float:
        return max(self.open, self.close)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def body_bottom(self) -> float:
        return min(self.open, self.close)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def body_size(self) -> float:
        return abs(self.close - self.open)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def total_range(self) -> float:
        return self.high - self.low

    @computed_field  # type: ignore[prop-decorator]
    @property
    def upper_wick(self) -> float:
        return self.high - self.body_top

    @computed_field  # type: ignore[prop-decorator]
    @property
    def lower_wick(self) -> float:
        return self.body_bottom - self.low


class Pivot(BaseModel):
    model_config = ConfigDict(frozen=True)

    symbol: str
    timeframe: Timeframe
    ts: datetime
    price: float
    kind: PivotKind
    bar_index: int


class Line(BaseModel):
    symbol: str
    timeframe: Timeframe
    kind: LineKind
    direction: LineDirection
    anchor1_ts: datetime
    anchor1_price: float
    anchor2_ts: datetime
    anchor2_price: float
    slope_per_minute: float
    touch_count: int = 0
    touch_ts: list[datetime] = Field(default_factory=list)
    same_color_bonus: bool = False
    is_gold: bool = False

    def price_at(self, ts: datetime) -> float:
        if self.kind is LineKind.HORIZONTAL:
            return self.anchor1_price
        minutes = (ts - self.anchor1_ts).total_seconds() / 60.0
        return self.anchor1_price + self.slope_per_minute * minutes

    @property
    def quality(self) -> float:
        # Touch count is the primary quality signal; everything else is a tiebreaker.
        bonus = (0.5 if self.same_color_bonus else 0.0) + (1.0 if self.is_gold else 0.0)
        return float(self.touch_count) + bonus


class Touch(BaseModel):
    model_config = ConfigDict(frozen=True)

    ts: datetime
    price: float
    distance_pct: float


class Decision(BaseModel):
    action: DecisionAction
    direction: Optional[TradeDirection] = None
    conviction: Optional[Conviction] = None
    risk_pct: float = 0.0
    entry_line_id: Optional[int] = None
    target_line_id: Optional[int] = None
    exit_reason: Optional[ExitReason] = None
    reason: str = ""


class Trade(BaseModel):
    id: Optional[int] = None
    symbol: str
    direction: TradeDirection
    opened_at: datetime
    entry_price: float
    size_shares: float
    risk_pct: float
    conviction: Conviction
    entry_line_snapshot: Optional[Line] = None
    target_line_snapshot: Optional[Line] = None
    status: TradeStatus = TradeStatus.OPEN
    closed_at: Optional[datetime] = None
    exit_price: Optional[float] = None
    exit_reason: Optional[ExitReason] = None
    pnl: float = 0.0
    warning_candles: int = 0
    reason_in: str = ""
    reason_out: str = ""


class MarketContext(BaseModel):
    symbol: str
    now: datetime
    price: float
    primary_timeframe: Timeframe
    recent_candles: list[Candle]
    lines_by_tf: dict[Timeframe, list[Line]]
    open_trade: Optional[Trade] = None
    memory_summary: str = ""

    def nearby_lines(self, tolerance_pct: float) -> list[tuple[Timeframe, Line]]:
        out: list[tuple[Timeframe, Line]] = []
        for tf, lines in self.lines_by_tf.items():
            for line in lines:
                if self.price <= 0:
                    continue
                line_price = line.price_at(self.now)
                if abs(line_price - self.price) / self.price <= tolerance_pct:
                    out.append((tf, line))
        out.sort(key=lambda tl: abs(tl[1].price_at(self.now) - self.price))
        return out

    def next_line_above(self, min_distance_pct: float = 0.0) -> Optional[Line]:
        min_price = self.price * (1 + min_distance_pct)
        best: Optional[Line] = None
        best_gap = float("inf")
        for lines in self.lines_by_tf.values():
            for line in lines:
                lp = line.price_at(self.now)
                if lp >= min_price:
                    gap = lp - self.price
                    if gap < best_gap:
                        best_gap = gap
                        best = line
        return best

    def next_line_below(self, min_distance_pct: float = 0.0) -> Optional[Line]:
        max_price = self.price * (1 - min_distance_pct)
        best: Optional[Line] = None
        best_gap = float("inf")
        for lines in self.lines_by_tf.values():
            for line in lines:
                lp = line.price_at(self.now)
                if lp <= max_price:
                    gap = self.price - lp
                    if gap < best_gap:
                        best_gap = gap
                        best = line
        return best
