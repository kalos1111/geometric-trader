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


ALL_SYMBOLS = [
    "NVDA", "AMD", "MSFT", "PLTR",
    "LMT", "RTX", "NOC", "GD", "LHX",
    "MP", "LAC", "ALB", "FCX", "SCCO", "RIO", "BHP", "CCJ", "FSLR",
]


@app.command()
def scan(
    days: int = typer.Option(55, help="Days of history"),
    timeframes: str = typer.Option("M30", help="Comma-separated timeframes"),
    confluence: int = typer.Option(1, help="Minimum confluence"),
    equity: float = typer.Option(10_000.0, help="Per-stock equity"),
    symbols: str = typer.Option("", help="Comma-separated symbols (empty = all 18)"),
) -> None:
    """Batch backtest all stocks and print a portfolio summary."""
    from geometric_trader.data.yfinance_source import YFinanceSource

    syms = [s.strip() for s in symbols.split(",") if s.strip()] if symbols else ALL_SYMBOLS
    tfs = _parse_timeframes(timeframes)
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=days)
    source = YFinanceSource()

    rows: list[tuple[str, float, float, int, float]] = []
    total_pnl = 0.0
    total_trades = 0
    total_wins = 0

    for sym in syms:
        strategy = GeometricStrategy(StrategyConfig(min_confluence=confluence))
        broker = PaperBroker(BrokerConfig(starting_equity=equity))
        runner = BacktestRunner(
            data_source=source, strategy=strategy, broker=broker,
            timeframes=tfs, warmup_bars=200,
        )
        result = runner.run(sym, start, end)
        pnl = result.final_equity - result.starting_equity
        pf = result.profit_factor
        total_pnl += pnl
        total_trades += len(result.trades)
        total_wins += sum(1 for t in result.trades if t.pnl > 0)
        rows.append((sym, result.total_return_pct * 100, pf, len(result.trades), pnl))
        status = "+" if pnl > 0 else " "
        typer.echo(
            f"  {status} {sym:<6} {result.total_return_pct * 100:+7.2f}%  "
            f"PF {pf:5.2f}  trades={len(result.trades):3d}  "
            f"P&L ${pnl:+,.2f}"
        )

    typer.echo(f"\n{'='*60}")
    overall_return = total_pnl / (equity * len(syms)) * 100 if syms else 0
    overall_wr = total_wins / total_trades * 100 if total_trades else 0
    typer.echo(f"  Portfolio:  {overall_return:+.2f}% return")
    typer.echo(f"  Total P&L:  ${total_pnl:+,.2f}")
    typer.echo(f"  Trades:     {total_trades}")
    typer.echo(f"  Win rate:   {overall_wr:.1f}%")
    profitable = sum(1 for _, ret, *_ in rows if ret > 0)
    typer.echo(f"  Stocks +/-: {profitable} / {len(rows) - profitable}")


PROFITABLE_SYMBOLS = ["NVDA", "AMD", "LMT", "RTX", "NOC", "SCCO"]


@app.command()
def live(
    symbols: str = typer.Option(
        ",".join(PROFITABLE_SYMBOLS),
        help="Comma-separated symbols to trade",
    ),
    timeframes: str = typer.Option("M30", help="Comma-separated timeframes"),
    confluence: int = typer.Option(1, help="Minimum confluence"),
    equity: float = typer.Option(10_000.0, help="Starting equity"),
    cycle: int = typer.Option(30, help="Seconds between cycles"),
    history_days: int = typer.Option(60, help="Days of history for init"),
    state_file: str = typer.Option("live_state.json", help="State persistence file"),
) -> None:
    """Run the live paper trading loop."""
    from pathlib import Path

    from geometric_trader.data.yfinance_source import YFinanceSource
    from geometric_trader.execution.broker import BrokerConfig
    from geometric_trader.execution.paper import PaperBroker
    from geometric_trader.live.runner import LiveRunner
    from geometric_trader.strategy.base import StrategyConfig
    from geometric_trader.strategy.geometric import GeometricStrategy

    syms = [s.strip() for s in symbols.split(",") if s.strip()]
    tfs = _parse_timeframes(timeframes)

    source = YFinanceSource()
    strategy = GeometricStrategy(StrategyConfig(min_confluence=confluence))
    broker = PaperBroker(BrokerConfig(starting_equity=equity))

    runner = LiveRunner(
        symbols=syms,
        timeframes=tfs,
        data_source=source,
        strategy=strategy,
        broker=broker,
        cycle_seconds=cycle,
        history_days=history_days,
        state_path=Path(state_file),
    )
    runner.run_loop()


@app.command()
def dashboard(
    symbols: str = typer.Option(
        ",".join(PROFITABLE_SYMBOLS), help="Symbols to trade"
    ),
    timeframes: str = typer.Option("M30", help="Timeframes"),
    confluence: int = typer.Option(1, help="Minimum confluence"),
    equity: float = typer.Option(10_000.0, help="Starting equity"),
    cycle: int = typer.Option(30, help="Cycle seconds"),
    port: int = typer.Option(8787, help="Dashboard port"),
) -> None:
    """Start live trading + dashboard server together."""
    import threading

    import uvicorn

    from geometric_trader.dashboard import DashboardState, create_app
    from geometric_trader.data.yfinance_source import YFinanceSource
    from geometric_trader.live.runner import LiveRunner

    syms = [s.strip() for s in symbols.split(",") if s.strip()]
    tfs = _parse_timeframes(timeframes)

    state = DashboardState(starting_equity=equity)
    source = YFinanceSource()
    strategy = GeometricStrategy(StrategyConfig(min_confluence=confluence))
    broker = PaperBroker(BrokerConfig(starting_equity=equity))

    runner = LiveRunner(
        symbols=syms,
        timeframes=tfs,
        data_source=source,
        strategy=strategy,
        broker=broker,
        cycle_seconds=cycle,
        dashboard_state=state,
    )

    fastapi_app = create_app(state)

    typer.echo(f"Initializing engines for {len(syms)} symbols...")
    runner.initialize()

    bot_thread = threading.Thread(target=runner.run_loop, daemon=True)
    bot_thread.start()
    typer.echo(f"Bot started. Dashboard at http://localhost:{port}")
    uvicorn.run(fastapi_app, host="0.0.0.0", port=port, log_level="warning")


@app.command()
def serve(
    port: int = typer.Option(8787, help="Dashboard port"),
) -> None:
    """Start the dashboard server only (no trading). Useful for viewing state."""
    import uvicorn

    from geometric_trader.dashboard import DashboardState, create_app

    state = DashboardState()
    fastapi_app = create_app(state)
    typer.echo(f"Dashboard at http://localhost:{port}")
    uvicorn.run(fastapi_app, host="0.0.0.0", port=port, log_level="warning")


@app.command()
def version() -> None:
    from geometric_trader import __version__

    typer.echo(__version__)


if __name__ == "__main__":
    app()
