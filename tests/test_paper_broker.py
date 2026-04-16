from datetime import datetime, timezone

import pytest

from geometric_trader.core.models import (
    Candle,
    Conviction,
    ExitReason,
    Timeframe,
    TradeDirection,
)
from geometric_trader.execution.broker import BrokerConfig, DeathLineHit
from geometric_trader.execution.paper import PaperBroker


def _candle(price: float, ts=datetime(2025, 1, 1, tzinfo=timezone.utc)):
    return Candle(
        symbol="T",
        timeframe=Timeframe.M30,
        ts=ts,
        open=price,
        high=price,
        low=price,
        close=price,
    )


def test_paper_broker_open_and_close_pnl():
    # equity=10_000, risk_pct=0.01 → dollar_risk=$100
    # emergency_stop_pct=0.15, price=100 → stop_dollars=$15 → size_by_risk=6.666...
    # max_notional=50% of equity = $5_000 → size_by_notional=50 shares → risk sizing wins
    b = PaperBroker(BrokerConfig(starting_equity=10_000.0, slippage_pct=0.0))
    trade = b.open_trade(
        symbol="T",
        direction=TradeDirection.LONG,
        ts=datetime(2025, 1, 1, tzinfo=timezone.utc),
        mark_price=100.0,
        risk_pct=0.01,
        conviction=Conviction.LOW,
        entry_line=None,
        target_line=None,
        reason="test",
    )
    assert trade is not None
    assert trade.size_shares == pytest.approx(100 / 15, rel=1e-6)

    closed = b.close_trade(
        trade,
        ts=datetime(2025, 1, 2, tzinfo=timezone.utc),
        mark_price=110.0,
        reason=ExitReason.TARGET_HIT,
    )
    assert closed.pnl == pytest.approx((110 - 100) * (100 / 15), rel=1e-6)


def test_notional_cap_binds_for_wide_stops():
    # With a huge risk_pct the notional cap should clamp position size.
    b = PaperBroker(
        BrokerConfig(
            starting_equity=10_000.0,
            slippage_pct=0.0,
            max_total_risk_pct=1.0,
            max_notional_per_trade_pct=0.5,
        )
    )
    trade = b.open_trade(
        symbol="T",
        direction=TradeDirection.LONG,
        ts=datetime(2025, 1, 1, tzinfo=timezone.utc),
        mark_price=100.0,
        risk_pct=1.0,  # would imply $10_000 risk / $15 stop = 666 shares ($66k notional)
        conviction=Conviction.ULTRA,
        entry_line=None,
        target_line=None,
        reason="test",
    )
    assert trade is not None
    # notional cap: 50% of $10k = $5k / $100 = 50 shares
    assert trade.size_shares == pytest.approx(50.0, rel=1e-6)


def test_death_line_raises_and_halts():
    # Force a massive notional via a wide cap, then take a crushing loss.
    b = PaperBroker(
        BrokerConfig(
            starting_equity=1000.0,
            death_line_pct=0.75,
            slippage_pct=0.0,
            max_total_risk_pct=1.0,
            max_notional_per_trade_pct=10.0,
        )
    )
    t = b.open_trade(
        symbol="T",
        direction=TradeDirection.LONG,
        ts=datetime(2025, 1, 1, tzinfo=timezone.utc),
        mark_price=100.0,
        risk_pct=1.0,
        conviction=Conviction.ULTRA,
        entry_line=None,
        target_line=None,
        reason="test",
    )
    assert t is not None
    with pytest.raises(DeathLineHit):
        b.close_trade(
            t,
            ts=datetime(2025, 1, 2, tzinfo=timezone.utc),
            mark_price=60.0,
            reason=ExitReason.EMERGENCY_STOP,
        )
    assert b.is_dead is True
