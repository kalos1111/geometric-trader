# Geometric Trader

A redesign of Cullen's geometric line trading system.

The original concept is preserved: discover support/resistance lines by
connecting pivots across candles, validate them with touches, and trade
from line to line with candle-close confirmation. Multi-timeframe
confluence adds conviction. A memory layer informs but never dictates.

This repo keeps the philosophy and rewrites the engineering.

## Design principles

The 14 principles below are the contract. If a PR violates one, it
doesn't merge.

1. **Backtest / live parity.** The exact same `Strategy` class runs in
   historical backtest and in live paper trading. No "backtest mode"
   branches in strategy code. Different data sources, identical
   decision logic. This is the single most important rule, because
   everything else is worthless if the backtest doesn't predict live.

2. **Pure core, dirty edges.** `core/` and `engine/` are pure functions
   over Pydantic models. No database, no network, no time-of-day
   calls. I/O lives at the edges (`data/`, `execution/`, `db/`). This
   makes the line engine trivially testable and replayable.

3. **Pivot-based line discovery, not all-pairs.** The original spec
   generates ~15,000 line candidates by enumerating candle pairs. That
   is O(n²) in candles and mostly noise. We detect pivots (swing
   highs / lows / body extremes) first, then connect pivot pairs. A
   4-month chart has ~30,000 candles but only a few hundred pivots.
   Faster *and* higher quality — pivots are already meaningful points.

4. **Geometry must stand alone.** The base `GeometricStrategy` uses
   only rules: line proximity, candle-close confirmation, confluence
   count, target-line rejection. Claude-as-feel-brain is an optional
   decorator (`ClaudeFeelStrategy`) that *gates* the base strategy's
   entries — it can veto a marginal setup, but it cannot invent one.
   We do not ship live until the base strategy has edge on its own.
   If geometry alone doesn't work, adding an LLM won't save it.

5. **Strategy sees a `MarketContext`, returns a `Decision`.** One
   function signature. One data object in, one decision object out.
   Easy to unit test, easy to replay, easy to reason about.

6. **Event-driven backtest.** Candles are replayed one at a time. On
   each bar close: update lines, build context, ask strategy, route
   orders through the paper broker, update equity. Same loop runs
   live — the only difference is where candles come from.

7. **Append-only memory.** Memory is an event log, not mutable state.
   Every line test, bounce, trade, lesson is an immutable record with
   a timestamp. To "change" memory you append a correction, never
   overwrite. This gives free auditability, replay, and a real trade
   journal you can query.

8. **Secrets in env, params in YAML.** API keys come from environment
   variables (never committed). Strategy params live in `config/*.yaml`
   so they diff cleanly in git and can be snapshotted per-run.

9. **The optimizer proposes, the human disposes.** The original plan
   has the bot rewriting its own `config.py` nightly based on ~10
   trades of data. That is textbook overfitting and a great way to
   blow up. Our optimizer writes a *proposed config diff* to
   `proposals/YYYY-MM-DD.yaml` and logs its reasoning. A human (or a
   future approval gate) merges it. No silent self-modification.

10. **Death line is sacred.** 75% of peak equity is the hard floor.
    The bot halts, flattens, writes a post-mortem, and waits. This
    is non-negotiable and lives in the paper broker, not the strategy,
    so it cannot be accidentally disabled by a config change.

11. **Candle close is the only truth.** Strategy only evaluates on
    closed bars. Intrabar wick pokes are explicitly ignored. This
    matches the rule and eliminates a whole class of noise.

12. **Fail loud, not silent.** Structured logging (`structlog`) with
    a machine-readable event stream. If the data source returns
    empty, we log `data.empty` and skip — we do not fabricate bars.

13. **Tests before features.** The line engine has unit tests on
    synthetic data where the expected lines are known. The backtest
    has an end-to-end test on a synthetic trending market. A change
    that breaks the line engine tests is a reject at CI.

14. **Incremental by construction.** The line store is keyed by
    `(symbol, timeframe)`. An update receives *new candles only*,
    touches existing lines, and appends new ones. No full rescan
    after init. The data model makes this natural instead of bolted on.

## The 17 trading rules (preserved verbatim)

These are Cullen's rules and they do not change. They describe how the
*market* is read. Engineering — how the bot *executes* — is everything
else.

See `docs/rules.md` (same text as the original spec, reproduced for
reference).

## Layout

```
src/geometric_trader/
  core/         Pydantic models, time utils. Pure, no I/O.
  engine/       Pivot detection, line discovery, touch counting.
  strategy/     Strategy protocol, base geometric strategy, optional
                Claude feel decorator.
  execution/    Broker protocol, paper broker with death line.
  data/         DataSource protocol, synthetic generator for tests,
                polygon/yfinance adapters (stubs).
  memory/       Append-only event log and context builder.
  backtest/     Event-driven backtest runner.
  live/         Live runner (stub — wraps same strategy).
  optimizer/    Proposes config diffs. Never auto-applies.
  api/          FastAPI read-only dashboard (stub).
  db/           SQLAlchemy models + alembic migrations (stub).
  config.py     pydantic-settings loader (env + YAML).
  cli.py        Typer CLI: backtest, live, propose.

tests/          pytest suite.
config/         default.yaml, instruments.yaml.
proposals/      Optimizer output lands here (gitignored).
```

## Running

```
# install (pick one)
pip install -e .
# or
uv sync

# run tests
pytest

# run a backtest on synthetic data (works out of the box)
python -m geometric_trader.cli backtest --symbol SYNTH --days 30

# run a backtest on real data (requires POLYGON_API_KEY)
python -m geometric_trader.cli backtest --symbol NVDA --days 90
```

## What is intentionally not here yet

- The Claude feel strategy — interface exists, implementation is a
  stub. We do not wire it up until the base strategy has a measurable
  edge in backtest.
- Polygon / yfinance adapters — interfaces exist, implementations are
  stubs. Backtest runs against a synthetic data source so the whole
  pipeline works end-to-end in CI without any API keys.
- The dashboard — the original 37KB single-file HTML is replaced with
  a FastAPI read-only JSON API. A web UI comes after the numbers
  justify it.
- The nightly self-optimizer — interface exists, proposer logic is a
  stub. See principle 9.
- A live broker. Paper only. Real money is a decision you make after
  the backtest proves edge, not a box you check.
