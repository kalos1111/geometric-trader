"""Event-driven, multi-timeframe backtest runner.

Replays candles on a primary timeframe. On each primary bar close it:
  1. Advances a "visibility pointer" for every non-primary timeframe so
     only bars that have already closed (ts <= primary bar ts) are
     considered "knowable".
  2. Periodically updates a LineEngine per timeframe against its visible
     candles.
  3. Builds a MarketContext carrying lines_by_tf for every timeframe.
  4. Routes the strategy's decision through the paper broker.

The same loop runs in live — only the data source and the "now" clock
differ. That is why strategy/engine/broker are all pure over inputs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from geometric_trader.core.models import (
    Candle,
    DecisionAction,
    ExitReason,
    MarketContext,
    Timeframe,
    Trade,
    TradeDirection,
)
from geometric_trader.data.source import DataSource
from geometric_trader.engine.lines import LineEngine, LineEngineConfig
from geometric_trader.execution.broker import DeathLineHit
from geometric_trader.execution.paper import PaperBroker
from geometric_trader.memory.events import MemoryLog
from geometric_trader.strategy.base import Strategy


@dataclass
class BacktestResult:
    symbol: str
    starting_equity: float
    final_equity: float
    peak_equity: float
    trades: list[Trade] = field(default_factory=list)
    died: bool = False

    @property
    def total_return_pct(self) -> float:
        if self.starting_equity == 0:
            return 0.0
        return (self.final_equity - self.starting_equity) / self.starting_equity

    @property
    def win_rate(self) -> float:
        if not self.trades:
            return 0.0
        wins = sum(1 for t in self.trades if t.pnl > 0)
        return wins / len(self.trades)

    @property
    def profit_factor(self) -> float:
        gains = sum(t.pnl for t in self.trades if t.pnl > 0)
        losses = -sum(t.pnl for t in self.trades if t.pnl < 0)
        if losses == 0:
            return float("inf") if gains > 0 else 0.0
        return gains / losses


class BacktestRunner:
    def __init__(
        self,
        *,
        data_source: DataSource,
        strategy: Strategy,
        broker: PaperBroker,
        timeframes: list[Timeframe] | None = None,
        timeframe: Timeframe = Timeframe.M30,
        engine_config: LineEngineConfig | None = None,
        warmup_bars: int = 200,
        rebuild_every: int = 20,
    ) -> None:
        self.data_source = data_source
        self.strategy = strategy
        self.broker = broker
        self.timeframes: list[Timeframe] = timeframes or [timeframe]
        self.primary: Timeframe = self.timeframes[0]
        self.engine_config = engine_config or LineEngineConfig()
        self.warmup_bars = warmup_bars
        self.rebuild_every = rebuild_every
        self.memory = MemoryLog()

    def run(self, symbol: str, start: datetime, end: datetime) -> BacktestResult:
        candles_by_tf: dict[Timeframe, list[Candle]] = {}
        for tf in self.timeframes:
            candles_by_tf[tf] = self.data_source.fetch(symbol, tf, start, end)

        primary_candles = candles_by_tf[self.primary]
        if not primary_candles:
            return BacktestResult(
                symbol=symbol,
                starting_equity=self.broker.config.starting_equity,
                final_equity=self.broker.equity,
                peak_equity=self.broker.peak_equity,
            )

        engines: dict[Timeframe, LineEngine] = {
            tf: LineEngine(symbol, tf, config=self.engine_config) for tf in self.timeframes
        }

        warmup_idx = min(self.warmup_bars, len(primary_candles) - 1)
        warmup_end_ts = primary_candles[warmup_idx].ts
        pointers: dict[Timeframe, int] = {}
        for tf in self.timeframes:
            cs = candles_by_tf[tf]
            p = 0
            while p < len(cs) and cs[p].ts <= warmup_end_ts:
                p += 1
            pointers[tf] = p
            engines[tf].rebuild(cs[:p])

        died = False
        for i in range(self.warmup_bars, len(primary_candles)):
            candle = primary_candles[i]

            # advance visibility pointers for all TFs up to "now"
            for tf in self.timeframes:
                cs = candles_by_tf[tf]
                p = pointers[tf]
                while p < len(cs) and cs[p].ts <= candle.ts:
                    p += 1
                pointers[tf] = p

            # periodic incremental rebuilds
            if (i - self.warmup_bars) % self.rebuild_every == 0:
                for tf in self.timeframes:
                    engines[tf].update(candles_by_tf[tf][: pointers[tf]])

            try:
                self.broker.mark_to_market(candle)
            except DeathLineHit:
                died = True
                break

            ctx = self._build_context(
                symbol, candle, primary_candles[: i + 1], engines
            )
            decision = self.strategy.decide(ctx)

            if decision.action is DecisionAction.ENTER and decision.direction is not None:
                min_dist = self.strategy.config.min_target_distance_pct
                target = (
                    ctx.next_line_above(min_distance_pct=min_dist)
                    if decision.direction is TradeDirection.LONG
                    else ctx.next_line_below(min_distance_pct=min_dist)
                )
                nearby = ctx.nearby_lines(self.strategy.config.entry_proximity_pct)
                entry_snapshot = nearby[0][1] if nearby else None
                try:
                    self.broker.open_trade(
                        symbol=symbol,
                        direction=decision.direction,
                        ts=candle.ts,
                        mark_price=candle.close,
                        risk_pct=decision.risk_pct,
                        conviction=decision.conviction,  # type: ignore[arg-type]
                        entry_line=entry_snapshot,
                        target_line=target,
                        reason=decision.reason,
                    )
                except DeathLineHit:
                    died = True
                    break
            elif decision.action is DecisionAction.EXIT and ctx.open_trade is not None:
                reason = decision.exit_reason or ExitReason.GEOMETRY_BREAK
                try:
                    self.broker.close_trade(
                        ctx.open_trade,
                        ts=candle.ts,
                        mark_price=candle.close,
                        reason=reason,
                    )
                except DeathLineHit:
                    died = True
                    break

        return BacktestResult(
            symbol=symbol,
            starting_equity=self.broker.config.starting_equity,
            final_equity=self.broker.equity,
            peak_equity=self.broker.peak_equity,
            trades=list(self.broker.closed_trades),
            died=died,
        )

    def _build_context(
        self,
        symbol: str,
        now_candle: Candle,
        primary_history: list[Candle],
        engines: dict[Timeframe, LineEngine],
    ) -> MarketContext:
        lines_by_tf = {tf: engines[tf].lines for tf in self.timeframes}
        return MarketContext(
            symbol=symbol,
            now=now_candle.ts,
            price=now_candle.close,
            primary_timeframe=self.primary,
            recent_candles=primary_history[-20:],
            lines_by_tf=lines_by_tf,
            open_trade=self.broker.open_trade_for(symbol),
            memory_summary=self.memory.summary_for(symbol, limit=5),
        )
