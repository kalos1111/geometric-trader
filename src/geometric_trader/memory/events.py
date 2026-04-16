"""Append-only memory event log.

Everything the bot "learns" lands here as an immutable event. The context
builder produces a short text summary from the tail of the log that the
strategy (or an optional Claude decorator) can read. Because the log is
append-only, a run can be fully replayed from it.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict


class MemoryEventKind(str, Enum):
    LINE_TEST = "LINE_TEST"
    LINE_BREAK = "LINE_BREAK"
    LINE_BOUNCE = "LINE_BOUNCE"
    TRADE_OPEN = "TRADE_OPEN"
    TRADE_CLOSE = "TRADE_CLOSE"
    LESSON = "LESSON"
    NOTE = "NOTE"


class MemoryEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    ts: datetime
    symbol: str
    kind: MemoryEventKind
    text: str


class MemoryLog:
    def __init__(self) -> None:
        self._events: list[MemoryEvent] = []

    def append(self, event: MemoryEvent) -> None:
        self._events.append(event)

    def note(self, ts: datetime, symbol: str, text: str) -> None:
        self.append(MemoryEvent(ts=ts, symbol=symbol, kind=MemoryEventKind.NOTE, text=text))

    def events_for(self, symbol: str, limit: int = 20) -> list[MemoryEvent]:
        matches = [e for e in self._events if e.symbol == symbol]
        return matches[-limit:]

    def summary_for(self, symbol: str, limit: int = 10) -> str:
        recent = self.events_for(symbol, limit=limit)
        if not recent:
            return ""
        lines = [f"- {e.ts:%Y-%m-%d %H:%M} {e.kind.value}: {e.text}" for e in recent]
        return "\n".join(lines)

    def __len__(self) -> int:
        return len(self._events)

    def all(self) -> list[MemoryEvent]:
        return list(self._events)
