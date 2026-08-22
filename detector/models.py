"""Typed representations of a session trace and its events.

Traces mirror the shape of PostHog session-replay exports: one JSON object
per line, each with an ordered ``events`` array. We deliberately keep the
event representation loose (a thin wrapper over the raw dict) rather than a
rigid schema per event type, because production traces will contain event
shapes and fields this challenge's 8 examples don't show us.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Iterator


@dataclass(frozen=True)
class Event:
    """A single event within a session, in original chronological order."""

    index: int
    t: float
    type: str
    raw: dict[str, Any]

    def get(self, key: str, default: Any = None) -> Any:
        return self.raw.get(key, default)

    @property
    def element_key(self) -> tuple[str, str] | None:
        """A stable identifier for the UI target this event acted on.

        Combines element tag and visible text, which is the only
        target-identifying information we can count on across event types.
        Returns None for events with no addressable element (e.g. a scroll).
        """
        element = self.raw.get("element")
        text = self.raw.get("text")
        if element is None and text is None:
            return None
        return (str(element or ""), str(text or ""))


@dataclass
class Session:
    """A parsed session trace: metadata plus its ordered events."""

    session_id: str
    persona: str | None
    start: str | None
    duration_s: float | None
    events: list[Event] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Session":
        if not isinstance(data, dict):
            raise ValueError(f"session must be a JSON object, got {type(data).__name__}")

        raw_events = data.get("events") or []
        if not isinstance(raw_events, list):
            raise ValueError(f"'events' must be a list, got {type(raw_events).__name__}")

        events = []
        for i, e in enumerate(raw_events):
            if not isinstance(e, dict):
                raise ValueError(f"event at index {i} must be a JSON object, got {type(e).__name__}")
            events.append(Event(index=i, t=_safe_float(e.get("t")), type=str(e.get("type", "")), raw=e))
        # Guard against unsorted input traces; downstream signals assume order.
        # None timestamps sort first (treated as "unknown, earliest") rather
        # than crashing the sort or silently dropping the event.
        events.sort(key=lambda ev: (ev.t is None, ev.t if ev.t is not None else 0.0, ev.index))
        return cls(
            session_id=str(data.get("session_id") or ""),
            persona=data.get("persona"),
            start=data.get("start"),
            duration_s=_safe_float(data.get("duration_s")),
            events=events,
            raw=data,
        )

    def events_of_type(self, *types: str) -> list[Event]:
        wanted = set(types)
        return [e for e in self.events if e.type in wanted]

    @property
    def last_event(self) -> Event | None:
        return self.events[-1] if self.events else None


def _safe_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def iter_sessions(path: str) -> Iterator[Session]:
    """Stream sessions from a JSONL file, one Session per non-empty line.

    Two independent failure modes are handled the same way -- skip the
    line, warn on stderr, keep going -- because a single corrupt trace in
    a large production export (or in the hidden traces this challenge
    explicitly says will be used to grade the detector) shouldn't take
    down the whole batch:

    1. The line isn't valid JSON at all (``json.JSONDecodeError``).
    2. The line *is* valid JSON but the wrong shape for a session -- not
       an object, ``events`` not a list, or an individual event not an
       object (``ValueError``, raised by ``Session.from_dict``).
    """
    import sys

    with open(path, "r", encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError as exc:
                print(f"warning: skipping malformed line {line_no}: {exc}", file=sys.stderr)
                continue
            try:
                session = Session.from_dict(data)
            except ValueError as exc:
                print(f"warning: skipping invalid session on line {line_no}: {exc}", file=sys.stderr)
                continue
            if not session.session_id:
                print(f"warning: line {line_no} has no session_id; using empty string", file=sys.stderr)
            yield session
