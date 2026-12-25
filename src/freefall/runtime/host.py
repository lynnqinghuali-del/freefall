"""Small host-neutral event adapters for desktop UI integrations."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..clock import SessionClock
from ..typed_text import scrub as scrub_typed


@dataclass(frozen=True)
class RuntimeEvent:
    sequence: int
    type: str
    t: float
    data: dict[str, Any]


class RuntimeEventBus:
    """In-process event fan-out. Subscribers receive immutable event envelopes."""

    def __init__(self, clock: SessionClock):
        self.clock = clock
        self._lock = threading.RLock()
        self._subscribers: dict[int, Callable[[RuntimeEvent], None]] = {}
        self._next_token = 1
        self._sequence = 0

    def subscribe(self, callback: Callable[[RuntimeEvent], None]) -> Callable[[], None]:
        with self._lock:
            token = self._next_token
            self._next_token += 1
            self._subscribers[token] = callback

        def unsubscribe() -> None:
            with self._lock:
                self._subscribers.pop(token, None)

        return unsubscribe

    def publish(self, type_: str, **data: Any) -> RuntimeEvent:
        # Never let one UI listener block delivery to other listeners.
        with self._lock:
            self._sequence += 1
            event = RuntimeEvent(
                sequence=self._sequence,
                type=type_,
                t=round(self.clock.now(), 4),
                data=data,
            )
            listeners = tuple(self._subscribers.values())
        for listener in listeners:
            try:
                listener(event)
            except Exception:
                continue
        return event


class HostPrinter:
    """Brain printer adapter that emits redacted structured log events."""

    def __init__(self, events: RuntimeEventBus, fallback: Callable[[str], None] | None = None):
        self.events = events
        self.fallback = fallback

    def __call__(self, message: str) -> None:
        safe = scrub_typed(message)
        self.events.publish("brain.log", message=safe)
        if self.fallback:
            self.fallback(message)

    def raw(self, message: str) -> None:
        self(message)
