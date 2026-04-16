"""In-process paper broker. Used by both backtest and (future) live paper loops."""

from __future__ import annotations

from datetime import datetime

from geometric_trader.core.models import (
    Candle,
    Conviction,
    ExitReason,
    Line,
    Trade,
    TradeDirection,
    TradeStatus,
)
from geometric_trader.execution.broker import BrokerConfig, DeathLineHit


class PaperBroker:
    def __init__(self, config: BrokerConfig | None = None) -> None:
        self.config = config or BrokerConfig()
        self.equity: float = self.config.starting_equity
        self.peak_equity: float = self.config.starting_equity
        self.open_trades: dict[str, Trade] = {}
        self.closed_trades: list[Trade] = []
        self._next_id: int = 1
        self._dead: bool = False

    @property
    def death_line(self) -> float:
        return self.peak_equity * self.config.death_line_pct

    @property
    def is_dead(self) -> bool:
        return self._dead

    # ------------------------------------------------------------------
    # Trade lifecycle
    # ------------------------------------------------------------------

    def open_trade(
        self,
        *,
        symbol: str,
        direction: TradeDirection,
        ts: datetime,
        mark_price: float,
        risk_pct: float,
        conviction: Conviction,
        entry_line: Line | None,
        target_line: Line | None,
        reason: str,
    ) -> Trade | None:
        if self._dead:
            return None
        if symbol in self.open_trades:
            return None
        if len(self.open_trades) >= self.config.max_concurrent_positions:
            return None
        if self._total_risk_pct() + risk_pct > self.config.max_total_risk_pct:
            return None

        fill_price = self._apply_slippage(mark_price, direction, entering=True)
        size_shares = self._size_for_risk(fill_price, risk_pct)
        if size_shares <= 0:
            return None

        trade = Trade(
            id=self._next_id,
            symbol=symbol,
            direction=direction,
            opened_at=ts,
            entry_price=fill_price,
            size_shares=size_shares,
            risk_pct=risk_pct,
            conviction=conviction,
            entry_line_snapshot=entry_line,
            target_line_snapshot=target_line,
            reason_in=reason,
        )
        self._next_id += 1
        self.open_trades[symbol] = trade
        return trade

    def close_trade(
        self,
        trade: Trade,
        *,
        ts: datetime,
        mark_price: float,
        reason: ExitReason,
    ) -> Trade:
        fill_price = self._apply_slippage(mark_price, trade.direction, entering=False)
        sign = 1.0 if trade.direction is TradeDirection.LONG else -1.0
        pnl = (fill_price - trade.entry_price) * trade.size_shares * sign

        trade.closed_at = ts
        trade.exit_price = fill_price
        trade.pnl = pnl
        trade.exit_reason = reason
        if pnl > 0:
            trade.status = TradeStatus.CLOSED_WIN
        elif pnl < 0:
            trade.status = TradeStatus.CLOSED_LOSS
        else:
            trade.status = TradeStatus.CLOSED_BREAKEVEN

        self.equity += pnl
        if self.equity > self.peak_equity:
            self.peak_equity = self.equity

        self.open_trades.pop(trade.symbol, None)
        self.closed_trades.append(trade)

        self._check_death_line()
        return trade

    # ------------------------------------------------------------------
    # Bar-by-bar bookkeeping
    # ------------------------------------------------------------------

    def mark_to_market(self, candle: Candle) -> None:
        """Called on each closed bar. Enforces emergency stop and death line."""
        trade = self.open_trades.get(candle.symbol)
        if trade is None:
            return

        # Emergency stop: hard ceiling on loss from entry, regardless of geometry.
        if trade.direction is TradeDirection.LONG:
            loss_pct = (trade.entry_price - candle.close) / trade.entry_price
        else:
            loss_pct = (candle.close - trade.entry_price) / trade.entry_price
        if loss_pct >= self.config.emergency_stop_pct:
            self.close_trade(
                trade,
                ts=candle.ts,
                mark_price=candle.close,
                reason=ExitReason.EMERGENCY_STOP,
            )
            return

        # Track warning candles for the strategy — it decides when to exit.
        entry_line = trade.entry_line_snapshot
        if entry_line is not None:
            entry_price = entry_line.price_at(candle.ts)
            through = (
                candle.close < entry_price
                if trade.direction is TradeDirection.LONG
                else candle.close > entry_price
            )
            trade.warning_candles = trade.warning_candles + 1 if through else 0

    def open_trade_for(self, symbol: str) -> Trade | None:
        return self.open_trades.get(symbol)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _size_for_risk(self, price: float, risk_pct: float) -> float:
        """Risk-based sizing.

        risk_pct is the *intended loss* as a fraction of equity. Shares are
        chosen so that a move equal to the emergency stop distance loses
        exactly that much. We also cap by max_notional_per_trade_pct so a
        small stop distance doesn't blow up leverage.
        """
        if price <= 0 or risk_pct <= 0:
            return 0.0
        dollar_risk = self.equity * risk_pct
        stop_dollars = price * self.config.emergency_stop_pct
        if stop_dollars <= 0:
            return 0.0
        size_by_risk = dollar_risk / stop_dollars
        max_notional = self.equity * self.config.max_notional_per_trade_pct
        size_by_notional = max_notional / price
        return min(size_by_risk, size_by_notional)

    def _apply_slippage(self, price: float, direction: TradeDirection, *, entering: bool) -> float:
        s = self.config.slippage_pct
        if entering:
            return price * (1 + s) if direction is TradeDirection.LONG else price * (1 - s)
        return price * (1 - s) if direction is TradeDirection.LONG else price * (1 + s)

    def _total_risk_pct(self) -> float:
        return sum(t.risk_pct for t in self.open_trades.values())

    def _check_death_line(self) -> None:
        if self.equity <= self.death_line:
            self._dead = True
            raise DeathLineHit(
                f"Equity {self.equity:.2f} <= death line {self.death_line:.2f}"
            )
