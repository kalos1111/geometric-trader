from geometric_trader.core.models import LineKind, Timeframe
from geometric_trader.engine.lines import LineEngine, LineEngineConfig


def test_horizontal_support_is_discovered(flat_with_pokes):
    engine = LineEngine(
        "TEST",
        Timeframe.M30,
        config=LineEngineConfig(pivot_lookback=2, min_touches=3, min_pivot_gap_bars=2),
    )
    lines = engine.rebuild(flat_with_pokes)
    assert lines, "engine should find at least one validated line"

    horizontals = [line for line in lines if line.kind is LineKind.HORIZONTAL]
    assert horizontals, "engine should find the horizontal support"
    near_100 = [line for line in horizontals if abs(line.anchor1_price - 100.0) < 0.2]
    assert near_100, f"expected a horizontal near 100, got {[line.anchor1_price for line in horizontals]}"
    assert max(line.touch_count for line in near_100) >= 3


def test_incremental_update_idempotent(flat_with_pokes):
    engine = LineEngine("TEST", Timeframe.M30, config=LineEngineConfig(pivot_lookback=2, min_pivot_gap_bars=2))
    full = engine.rebuild(flat_with_pokes)
    incremental = engine.update(flat_with_pokes)
    assert len(incremental) == len(full)
