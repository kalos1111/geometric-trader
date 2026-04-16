"""FastAPI dashboard — read-only JSON API + SSE stream + single-page frontend.

The DashboardState singleton is populated by the live runner; this server
only reads it. SSE pushes lightweight pings so the frontend re-fetches
only what changed.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastapi import FastAPI, Query
from fastapi.responses import HTMLResponse
from starlette.responses import StreamingResponse

from geometric_trader.dashboard.state import DashboardState

_FRONTEND_PATH = Path(__file__).parent / "frontend.html"


def create_app(state: DashboardState | None = None) -> FastAPI:
    if state is None:
        state = DashboardState()

    app = FastAPI(title="Geometric Trader", docs_url=None, redoc_url=None)

    # -- Frontend ----------------------------------------------------------

    @app.get("/", response_class=HTMLResponse)
    async def index():
        if _FRONTEND_PATH.exists():
            return _FRONTEND_PATH.read_text(encoding="utf-8")
        return "<h1>frontend.html not found</h1>"

    # -- SSE stream --------------------------------------------------------

    @app.get("/api/events")
    async def events():
        async def stream():
            last_updated = ""
            while True:
                if state.last_updated != last_updated:
                    last_updated = state.last_updated
                    payload = {
                        "equity": round(state.equity, 2),
                        "open_count": len(state.open_trades),
                        "trade_count": len(state.closed_trades),
                        "ts": last_updated,
                    }
                    yield f"data: {json.dumps(payload)}\n\n"
                await asyncio.sleep(2)

        return StreamingResponse(stream(), media_type="text/event-stream")

    # -- Account -----------------------------------------------------------

    @app.get("/api/account")
    async def account():
        death_line = state.peak_equity * 0.75
        total_pnl = state.equity - state.starting_equity
        wins = [t for t in state.closed_trades if t.pnl > 0]
        losses = [t for t in state.closed_trades if t.pnl <= 0]
        total = len(state.closed_trades)
        return {
            "equity": round(state.equity, 2),
            "peak_equity": round(state.peak_equity, 2),
            "starting_equity": round(state.starting_equity, 2),
            "death_line": round(death_line, 2),
            "total_pnl": round(total_pnl, 2),
            "total_pnl_pct": round(total_pnl / max(state.starting_equity, 1) * 100, 2),
            "total_trades": total,
            "wins": len(wins),
            "losses": len(losses),
            "win_rate": round(len(wins) / max(total, 1) * 100, 1),
            "profit_factor": round(
                sum(t.pnl for t in wins) / max(-sum(t.pnl for t in losses), 0.01), 2
            ),
            "open_positions": len(state.open_trades),
            "is_dead": state.is_dead,
            "last_updated": state.last_updated,
        }

    # -- Trades ------------------------------------------------------------

    @app.get("/api/trades")
    async def trades(limit: int = Query(50, le=200)):
        out = []
        for t in reversed(state.closed_trades[-limit:]):
            out.append({
                "id": t.id,
                "symbol": t.symbol,
                "direction": t.direction.value,
                "opened_at": t.opened_at.isoformat(),
                "closed_at": t.closed_at.isoformat() if t.closed_at else None,
                "entry_price": round(t.entry_price, 2),
                "exit_price": round(t.exit_price, 2) if t.exit_price else None,
                "conviction": t.conviction.value,
                "pnl": round(t.pnl, 2),
                "status": t.status.value,
                "exit_reason": t.exit_reason.value if t.exit_reason else None,
                "reason_in": t.reason_in,
            })
        return out

    @app.get("/api/open")
    async def open_trades():
        return [
            {
                "symbol": t.symbol,
                "direction": t.direction.value,
                "opened_at": t.opened_at.isoformat(),
                "entry_price": round(t.entry_price, 2),
                "conviction": t.conviction.value,
                "risk_pct": round(t.risk_pct * 100, 2),
                "warning_candles": t.warning_candles,
                "reason": t.reason_in,
            }
            for t in state.open_trades
        ]

    # -- Stocks ------------------------------------------------------------

    @app.get("/api/stocks")
    async def stocks():
        return [
            {
                "symbol": s.symbol,
                "price": round(s.price, 2),
                "line_count": s.line_count,
                "pnl": round(s.pnl, 2),
                "has_open_trade": s.open_trade is not None,
                "direction": s.open_trade.direction.value if s.open_trade else None,
                "conviction": s.open_trade.conviction.value if s.open_trade else None,
            }
            for s in state.stocks
        ]

    # -- Lines / Geometry --------------------------------------------------

    @app.get("/api/lines")
    async def lines(symbol: str = "", timeframe: str = ""):
        if symbol and timeframe:
            key = f"{symbol}_{timeframe}"
            return state.lines_by_key.get(key, [])
        return {k: len(v) for k, v in state.lines_by_key.items()}

    @app.get("/api/lines/summary")
    async def lines_summary():
        summary: dict = {}
        for key, lns in state.lines_by_key.items():
            sym, tf = key.rsplit("_", 1)
            if sym not in summary:
                summary[sym] = {}
            summary[sym][tf] = {
                "total": len(lns),
                "horizontal": sum(1 for x in lns if x["kind"] == "HORIZONTAL"),
                "diagonal": sum(1 for x in lns if x["kind"] == "DIAGONAL"),
                "gold": sum(1 for x in lns if x["is_gold"]),
            }
        return summary

    # -- Candle data for chart ---------------------------------------------

    @app.get("/api/candles")
    async def candles(symbol: str = "NVDA", timeframe: str = "M30", limit: int = 200):
        key = f"{symbol}_{timeframe}"
        raw = state.candle_cache.get(key, [])
        out = []
        for c in raw[-limit:]:
            out.append({
                "time": int(c.ts.timestamp()),
                "open": c.open,
                "high": c.high,
                "low": c.low,
                "close": c.close,
                "volume": c.volume,
            })
        return out

    # -- Equity curve ------------------------------------------------------

    @app.get("/api/equity")
    async def equity_curve():
        return [
            {"ts": e["ts"], "equity": e["equity"]}
            for e in state.equity_history[-500:]
        ]

    # -- Memory ------------------------------------------------------------

    @app.get("/api/memory")
    async def memory():
        return [
            {
                "ts": e.ts.isoformat(),
                "symbol": e.symbol,
                "kind": e.kind.value,
                "text": e.text,
            }
            for e in state.memory_events[-50:]
        ]

    return app
