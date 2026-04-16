"""Live paper trading runner.

Same strategy, broker, and engine as the backtest — the only difference is
where candles come from (live polling vs historical replay) and that the loop
sleeps between cycles instead of iterating instantly.

The runner:
  1. On init: fetches history and rebuilds line engines for each symbol/TF.
  2. Each cycle: fetches latest candles, updates engines, checks open trades,
     evaluates new setups, sleeps.
  3. Persists state to a JSON file so it can be restarted without losing
     open trades or equity.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import structlog

from geometric_trader.core.models import (
    DecisionAction,
    ExitReason,
    MarketContext,
    Timeframe,
    TradeDirection,
)
from geometric_trader.data.source import DataSource
from geometric_trader.engine.lines import LineEngine, LineEngineConfig
from geometric_trader.execution.broker import BrokerConfig, DeathLineHit
from geometric_trader.execution.paper import PaperBroker
from geometric_trader.memory.events import MemoryEventKind, MemoryEvent, MemoryLog
from geometric_trader.strategy.base import Strategy

log = structlog.get_logger()


class LiveRunner:
    def __init__(
        self,
        *,
        symbols: list[str],
        timeframes: list[Timeframe],
        data_source: DataSource,
        strategy: Strategy,
        broker: PaperBroker,
        engine_config: LineEngineConfig | None = None,
        cycle_seconds: int = 30,
        history_days: int = 60,
        state_path: Path | None = None,
        dashboard_state=None,
    ) -> None:
        self.symbols = symbols
        self.timeframes = timeframes
        self.primary = timeframes[0]
        self.data_source = data_source
        self.strategy = strategy
        self.broker = broker
        self.engine_config = engine_config or LineEngineConfig()
        self.cycle_seconds = cycle_seconds
        self.history_days = history_days
        self.state_path = state_path or Path("live_state.json")
        self.memory = MemoryLog()
        self.dashboard_state = dashboard_state

        self.engines: dict[tuple[str, Timeframe], LineEngine] = {}
        self.candle_cache: dict[tuple[str, Timeframe], list] = {}
        self._initialized = False

    def initialize(self) -> None:
        """Fetch history and rebuild all engines. Called once at startup."""
        end = datetime.now(timezone.utc)
        start = end - timedelta(days=self.history_days)

        for sym in self.symbols:
            for tf in self.timeframes:
                key = (sym, tf)
                log.info("init.fetch", symbol=sym, timeframe=tf.value)
                candles = self.data_source.fetch(sym, tf, start, end)
                if len(candles) < 100:
                    log.error(
                        "init.insufficient_data",
                        symbol=sym,
                        timeframe=tf.value,
                        candles=len(candles),
                    )
                self.candle_cache[key] = candles
                engine = LineEngine(sym, tf, config=self.engine_config)
                engine.rebuild(candles)
                self.engines[key] = engine
                log.info(
                    "init.lines",
                    symbol=sym,
                    timeframe=tf.value,
                    lines=len(engine.lines),
                    candles=len(candles),
                )

        self._try_restore_state()
        self._initialized = True
        log.info(
            "init.complete",
            symbols=len(self.symbols),
            total_lines=sum(len(e.lines) for e in self.engines.values()),
            equity=f"${self.broker.equity:,.2f}",
        )

    def run_loop(self) -> None:
        """Main polling loop. Runs until interrupted or death."""
        if not self._initialized:
            self.initialize()

        log.info("live.start", cycle=self.cycle_seconds)
        try:
            while True:
                try:
                    self._cycle()
                except DeathLineHit as e:
                    log.error("live.death", msg=str(e), equity=self.broker.equity)
                    self._save_state()
                    break
                except Exception:
                    log.exception("live.cycle_error")

                self._save_state()
                time.sleep(self.cycle_seconds)
        except KeyboardInterrupt:
            log.info("live.shutdown")
            self._save_state()

    def _cycle(self) -> None:
        now = datetime.now(timezone.utc)
        start = now - timedelta(days=2)

        for sym in self.symbols:
            for tf in self.timeframes:
                key = (sym, tf)
                new_candles = self.data_source.fetch(sym, tf, start, now)
                if not new_candles:
                    continue
                existing_ts = {c.ts for c in self.candle_cache[key][-500:]}
                fresh = [c for c in new_candles if c.ts not in existing_ts]
                if fresh:
                    self.candle_cache[key].extend(fresh)
                    self.engines[key].update(self.candle_cache[key][-2000:])

        for sym in self.symbols:
            primary_candles = self.candle_cache.get((sym, self.primary), [])
            if len(primary_candles) < 20:
                continue

            latest = primary_candles[-1]

            self.broker.mark_to_market(latest)

            lines_by_tf = {
                tf: self.engines[(sym, tf)].lines
                for tf in self.timeframes
                if (sym, tf) in self.engines
            }

            ctx = MarketContext(
                symbol=sym,
                now=latest.ts,
                price=latest.close,
                primary_timeframe=self.primary,
                recent_candles=primary_candles[-20:],
                lines_by_tf=lines_by_tf,
                open_trade=self.broker.open_trade_for(sym),
                memory_summary=self.memory.summary_for(sym, limit=5),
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

                trade = self.broker.open_trade(
                    symbol=sym,
                    direction=decision.direction,
                    ts=latest.ts,
                    mark_price=latest.close,
                    risk_pct=decision.risk_pct,
                    conviction=decision.conviction,
                    entry_line=entry_snapshot,
                    target_line=target,
                    reason=decision.reason,
                )
                if trade is not None:
                    log.info(
                        "trade.open",
                        symbol=sym,
                        direction=trade.direction.value,
                        price=f"${trade.entry_price:.2f}",
                        conviction=trade.conviction.value,
                        reason=decision.reason,
                    )
                    self.memory.append(MemoryEvent(
                        ts=latest.ts,
                        symbol=sym,
                        kind=MemoryEventKind.TRADE_OPEN,
                        text=f"{trade.direction.value} @ ${trade.entry_price:.2f} ({trade.conviction.value})",
                    ))

            elif decision.action is DecisionAction.EXIT and ctx.open_trade is not None:
                reason = decision.exit_reason or ExitReason.GEOMETRY_BREAK
                closed = self.broker.close_trade(
                    ctx.open_trade, ts=latest.ts, mark_price=latest.close, reason=reason,
                )
                log.info(
                    "trade.close",
                    symbol=sym,
                    pnl=f"${closed.pnl:+.2f}",
                    reason=reason.value,
                    equity=f"${self.broker.equity:,.2f}",
                )
                self.memory.append(MemoryEvent(
                    ts=latest.ts,
                    symbol=sym,
                    kind=MemoryEventKind.TRADE_CLOSE,
                    text=f"P&L ${closed.pnl:+.2f} ({reason.value}) equity=${self.broker.equity:,.2f}",
                ))

        self._push_dashboard()
        log.info(
            "cycle.done",
            equity=f"${self.broker.equity:,.2f}",
            open_positions=len(self.broker.open_trades),
        )

    # ------------------------------------------------------------------
    # State persistence
    # ------------------------------------------------------------------

    def _save_state(self) -> None:
        state = {
            "equity": self.broker.equity,
            "peak_equity": self.broker.peak_equity,
            "open_trades": {
                sym: {
                    "symbol": t.symbol,
                    "direction": t.direction.value,
                    "opened_at": t.opened_at.isoformat(),
                    "entry_price": t.entry_price,
                    "size_shares": t.size_shares,
                    "risk_pct": t.risk_pct,
                    "conviction": t.conviction.value,
                    "warning_candles": t.warning_candles,
                }
                for sym, t in self.broker.open_trades.items()
            },
            "closed_count": len(self.broker.closed_trades),
            "saved_at": datetime.now(timezone.utc).isoformat(),
        }
        self.state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

    def _try_restore_state(self) -> None:
        if not self.state_path.exists():
            return
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            self.broker.equity = data.get("equity", self.broker.equity)
            self.broker.peak_equity = data.get("peak_equity", self.broker.peak_equity)
            log.info(
                "state.restored",
                equity=f"${self.broker.equity:,.2f}",
                saved_at=data.get("saved_at", "unknown"),
            )
        except Exception:
            log.exception("state.restore_failed")

    def _push_dashboard(self) -> None:
        if self.dashboard_state is None:
            return
        self.dashboard_state.snapshot_from_runner(
            broker=self.broker,
            engines=self.engines,
            candle_cache=self.candle_cache,
            memory=self.memory,
            symbols=self.symbols,
        )
