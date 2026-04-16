"""yfinance DataSource adapter.

yfinance caps intraday history: ~60 days for 5m, ~730 days for 1h, etc.
This adapter clamps requested windows and maps our Timeframe enum to yfinance
intervals. It returns Candles in the exact same shape as SyntheticSource so
the backtest runner doesn't care which source it's reading from.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from geometric_trader.core.models import Candle, Timeframe

_INTERVAL_MAP: dict[Timeframe, str] = {
    Timeframe.M5: "5m",
    Timeframe.M10: "15m",  # yfinance has no 10m; fall back to 15m
    Timeframe.M15: "15m",
    Timeframe.M30: "30m",
    Timeframe.H1: "60m",
    Timeframe.H4: "1h",  # no native 4h; 1h is the closest intraday choice
}

# yfinance enforced history limits per interval. yfinance enforces *strictly
# less than* — at the boundary it returns empty. We back off by 2 days for
# safety. Without this, init fails silently and the bot thinks the market
# has only ~30 candles of history.
_MAX_DAYS: dict[str, int] = {
    "5m": 58,
    "15m": 58,
    "30m": 58,
    "60m": 728,
    "1h": 728,
    "1d": 36500,
}


class YFinanceSource:
    def __init__(self, *, auto_adjust: bool = True) -> None:
        self.auto_adjust = auto_adjust

    def fetch(
        self,
        symbol: str,
        timeframe: Timeframe,
        start: datetime,
        end: datetime,
    ) -> list[Candle]:
        try:
            import yfinance as yf
        except ImportError as exc:
            raise RuntimeError(
                "yfinance is not installed. Run: pip install 'geometric-trader[data]'"
            ) from exc

        interval = _INTERVAL_MAP[timeframe]
        max_days = _MAX_DAYS.get(interval, 60)
        span = end - start
        if span > timedelta(days=max_days):
            start = end - timedelta(days=max_days)

        df = yf.download(
            symbol,
            start=start,
            end=end,
            interval=interval,
            auto_adjust=self.auto_adjust,
            progress=False,
            threads=False,
        )
        if df is None or df.empty:
            return []

        candles: list[Candle] = []
        for ts, row in df.iterrows():
            o = float(_scalar(row, "Open"))
            h = float(_scalar(row, "High"))
            l = float(_scalar(row, "Low"))
            c = float(_scalar(row, "Close"))
            v = float(_scalar(row, "Volume") or 0.0)
            dt = ts.to_pydatetime() if hasattr(ts, "to_pydatetime") else ts
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            candles.append(
                Candle(
                    symbol=symbol,
                    timeframe=timeframe,
                    ts=dt,
                    open=o,
                    high=h,
                    low=l,
                    close=c,
                    volume=v,
                )
            )
        return candles


def _scalar(row, key: str):
    """yfinance returns multiindex columns for some calls — be permissive."""
    try:
        val = row[key]
    except (KeyError, TypeError):
        return 0.0
    if hasattr(val, "item"):
        try:
            return val.item()
        except (ValueError, AttributeError):
            return float(val)
    return val
