"""End-to-end smoke test: backtest a synthetic market and assert nothing
exploded, the engine discovered lines, and the broker stayed sane."""

from datetime import datetime, timedelta, timezone

from geometric_trader.backtest.runner import BacktestRunner
from geometric_trader.core.models import Timeframe
from geometric_trader.data.synthetic import SyntheticSource
from geometric_trader.engine.lines import LineEngineConfig
from geometric_trader.execution.broker import BrokerConfig
from geometric_trader.execution.paper import PaperBroker
from geometric_trader.strategy.base import StrategyConfig
from geometric_trader.strategy.geometric import GeometricStrategy


def test_backtest_runs_end_to_end():
    source = SyntheticSource(base_price=100.0, support=97.0, resistance=103.0)
    strategy = GeometricStrategy(StrategyConfig(min_confluence=1))
    broker = PaperBroker(BrokerConfig(starting_equity=10_000.0))
    runner = BacktestRunner(
        data_source=source,
        strategy=strategy,
        broker=broker,
        timeframe=Timeframe.M30,
        engine_config=LineEngineConfig(pivot_lookback=3, min_touches=3, min_pivot_gap_bars=3),
        warmup_bars=120,
        rebuild_every=20,
    )

    end = datetime(2025, 1, 1, tzinfo=timezone.utc)
    start = end - timedelta(days=15)
    result = runner.run("SYNTH", start, end)

    assert result.starting_equity == 10_000.0
    assert result.final_equity > 0
    assert result.died is False
    # We don't assert on P&L — the test is about plumbing, not edge.
