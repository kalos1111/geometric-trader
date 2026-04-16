"""Typer CLI entrypoint.

Examples:
    gt backtest                                     # synthetic demo
    gt backtest --symbol NVDA --source yfinance --days 60 \
                --timeframes M30,H1 --confluence 2
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import typer

from geometric_trader.backtest.runner import BacktestRunner
from geometric_trader.core.models import Timeframe
from geometric_trader.data.source import DataSource
from geometric_trader.data.synthetic import SyntheticSource
from geometric_trader.execution.broker import BrokerConfig
from geometric_trader.execution.paper import PaperBroker
from geometric_trader.strategy.base import StrategyConfig
from geometric_trader.strategy.geometric import GeometricStrategy

app = typer.Typer(help="Geometric Trader CLI", no_args_is_help=True)


def _parse_timeframes(raw: str) -> list[Timeframe]:
    return [Timeframe(t.strip()) for t in raw.split(",") if t.strip()]


def _build_source(name: str) -> DataSource:
    if name == "synthetic":
        return SyntheticSource()
    if name == "yfinance":
        from geometric_trader.data.yfinance_source import YFinanceSource

        return YFinanceSource()
    raise typer.BadParameter(f"unknown source: {name}")


@app.command()
def backtest(
    symbol: str = typer.Option("SYNTH", help="Instrument symbol"),
    days: int = typer.Option(30, help="Days of history to simulate"),
    timeframes: str = typer.Option(
        "M30", help="Comma-separated timeframes, first is primary (e.g. M30,H1,H4)"
    ),
    source: str = typer.Option("synthetic", help="Data source: synthetic | yfinance"),
    equity: float = typer.Option(10_000.0, help="Starting equity"),
    confluence: int = typer.Option(1, help="Minimum timeframe confluence to enter"),
    warmup: int = typer.Option(200, help="Warmup bars before trading begins"),
) -> None:
    tfs = _parse_timeframes(timeframes)
    end = datetime.now(timezone.utc) if source != "synthetic" else datetime(
        2025, 1, 1, tzinfo=timezone.utc
    )
    start = end - timedelta(days=days)

    data_source = _build_source(source)
    strategy = GeometricStrategy(StrategyConfig(min_confluence=confluence))
    broker = PaperBroker(BrokerConfig(starting_equity=equity))

    runner = BacktestRunner(
        data_source=data_source,
        strategy=strategy,
        broker=broker,
        timeframes=tfs,
        warmup_bars=warmup,
    )
    result = runner.run(symbol, start, end)

    typer.echo(f"symbol:         {result.symbol}")
    typer.echo(f"source:         {source}")
    typer.echo(f"timeframes:     {','.join(tf.value for tf in tfs)}")
    typer.echo(f"confluence min: {confluence}")
    typer.echo(f"starting:       ${result.starting_equity:,.2f}")
    typer.echo(f"final equity:   ${result.final_equity:,.2f}")
    typer.echo(f"peak equity:    ${result.peak_equity:,.2f}")
    typer.echo(f"total return:   {result.total_return_pct * 100:+.2f}%")
    typer.echo(f"trades:         {len(result.trades)}")
    typer.echo(f"win rate:       {result.win_rate * 100:.1f}%")
    typer.echo(f"profit factor:  {result.profit_factor:.2f}")
    typer.echo(f"died:           {result.died}")

    if result.trades:
        from geometric_trader.core.models import ExitReason

        wins = [t for t in result.trades if t.pnl > 0]
        losses = [t for t in result.trades if t.pnl <= 0]
        avg_win = sum(t.pnl for t in wins) / len(wins) if wins else 0
        avg_loss = sum(t.pnl for t in losses) / len(losses) if losses else 0
        by_reason = {}
        for t in result.trades:
            r = t.exit_reason.value if t.exit_reason else "UNKNOWN"
            by_reason[r] = by_reason.get(r, 0) + 1
        typer.echo(f"avg win:        ${avg_win:+.2f}")
        typer.echo(f"avg loss:       ${avg_loss:+.2f}")
        typer.echo(f"exit reasons:   {by_reason}")


@app.command()
def version() -> None:
    from geometric_trader import __version__

    typer.echo(__version__)


if __name__ == "__main__":
    app()
