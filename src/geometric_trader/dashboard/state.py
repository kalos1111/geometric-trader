"""Shared state container — live runner writes, dashboard reads.

Thread-safe via CPython GIL: attribute replacement is atomic. Dashboard
reads are best-effort snapshots, never stale by more than one cycle.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from geometric_trader.core.models import Candle, Trade
from geometric_trader.memory.events import MemoryEvent


@dataclass
class StockSnapshot:
    symbol: str
    price: float = 0.0
    line_count: int = 0
    open_trade: Trade | None = None
    pnl: float = 0.0


@dataclass
class DashboardState:
    equity: float = 10_000.0
    peak_equity: float = 10_000.0
    starting_equity: float = 10_000.0
    is_dead: bool = False

    open_trades: list[Trade] = field(default_factory=list)
    closed_trades: list[Trade] = field(default_factory=list)
    stocks: list[StockSnapshot] = field(default_factory=list)
    lines_by_key: dict[str, list[dict]] = field(default_factory=dict)
    candle_cache: dict[str, list[Candle]] = field(default_factory=dict)
    equity_history: list[dict] = field(default_factory=list)
    memory_events: list[MemoryEvent] = field(default_factory=list)

    last_updated: str = ""

    def snapshot_from_runner(
        self,
        *,
        broker,
        engines: dict,
        candle_cache: dict,
        memory,
        symbols: list[str],
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self.equity = broker.equity
        self.peak_equity = broker.peak_equity
        self.is_dead = broker.is_dead

        self.open_trades = list(broker.open_trades.values())
        self.closed_trades = list(broker.closed_trades)

        stocks = []
        for sym in symbols:
            total_lines = sum(
                len(eng.lines) for key, eng in engines.items() if key[0] == sym
            )
            ot = broker.open_trade_for(sym)
            closed_pnl = sum(t.pnl for t in broker.closed_trades if t.symbol == sym)
            price = 0.0
            for key, candles in candle_cache.items():
                if key[0] == sym and candles:
                    price = candles[-1].close
                    break
            snap = StockSnapshot(
                symbol=sym, price=price, line_count=total_lines,
                open_trade=ot, pnl=closed_pnl,
            )
            stocks.append(snap)
        self.stocks = stocks

        lines_out: dict[str, list[dict]] = {}
        for (sym, tf), eng in engines.items():
            key = f"{sym}_{tf.value}"
            lines_out[key] = [
                {
                    "kind": line.kind.value,
                    "direction": line.direction.value,
                    "anchor1_price": line.anchor1_price,
                    "anchor2_price": line.anchor2_price,
                    "anchor1_ts": int(line.anchor1_ts.timestamp()),
                    "anchor2_ts": int(line.anchor2_ts.timestamp()),
                    "slope": line.slope_per_minute,
                    "touch_count": line.touch_count,
                    "quality": line.quality,
                    "is_gold": line.is_gold,
                }
                for line in sorted(eng.lines, key=lambda l: l.quality, reverse=True)[:50]
            ]
        self.lines_by_key = lines_out

        candles_out: dict[str, list[Candle]] = {}
        for (sym, tf), candles in candle_cache.items():
            key = f"{sym}_{tf.value}"
            candles_out[key] = candles[-500:]
        self.candle_cache = candles_out

        self.equity_history.append({"ts": now, "equity": round(broker.equity, 2)})
        if len(self.equity_history) > 5000:
            self.equity_history = self.equity_history[-5000:]

        self.memory_events = memory.all()[-100:]
        self.last_updated = now
