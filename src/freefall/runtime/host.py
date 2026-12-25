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



class ApprovalBroker:
    """Bridge SafetyGate confirmation requests to an interactive desktop host.

    A request is allowed only after the host resolves its request id with
    approved=True. Missing listeners, timeouts, cancellation and shutdown all
    fail closed (deny).
    """

    def __init__(self, events: RuntimeEventBus, timeout_s: float = 90.0):
        self.events = events
        self.timeout_s = max(0.1, timeout_s)
        self._pending: dict[str, Any] = {}
        self._lock = threading.RLock()
        self._closed = False

    async def confirm(self, command, verdict) -> bool:
        import asyncio
        import uuid

        loop = asyncio.get_running_loop()
        future = loop.create_future()
        request_id = uuid.uuid4().hex
        with self._lock:
            if self._closed:
                return False
            self._pending[request_id] = (loop, future)

        from ..typed_text import scrub_obj

        self.events.publish(
            "approval.request",
            request_id=request_id,
            verb=getattr(command, "verb", "unknown"),
            summary="Desktop action requires confirmation",
            command={
                "verb": getattr(command, "verb", "unknown"),
                "args": scrub_obj(getattr(command, "args", {})),
            },
            reason=scrub_typed(getattr(verdict, "reason", "This action needs confirmation.")),
            expires_in_s=self.timeout_s,
        )
        try:
            return bool(await asyncio.wait_for(future, timeout=self.timeout_s))
        except asyncio.TimeoutError:
            self.events.publish("approval.expired", request_id=request_id)
            return False
        except asyncio.CancelledError:
            raise
        finally:
            with self._lock:
                self._pending.pop(request_id, None)

    def resolve(self, request_id: str, approved: bool) -> bool:
        """Resolve one pending request. Returns False for unknown/stale ids."""
        with self._lock:
            pending = self._pending.pop(request_id, None)
        if pending is None:
            return False
        loop, future = pending

        def finish() -> None:
            if not future.done():
                future.set_result(bool(approved))

        try:
            loop.call_soon_threadsafe(finish)
            return True
        except RuntimeError:
            return False

    def deny_pending(self, reason: str = "permission_revoked") -> int:
        """Deny pending prompts without closing the broker for future tasks."""
        with self._lock:
            pending = tuple(self._pending.items())
            self._pending.clear()
        for request_id, (loop, future) in pending:
            try:
                loop.call_soon_threadsafe(lambda f=future: None if f.done() else f.set_result(False))
            except RuntimeError:
                pass
            self.events.publish("approval.expired", request_id=request_id, reason=reason)
        return len(pending)

    def close(self) -> None:
        """Deny every pending approval and reject future requests."""
        with self._lock:
            self._closed = True
            pending = tuple(self._pending.values())
        for loop, future in pending:
            try:
                loop.call_soon_threadsafe(lambda f=future: None if f.done() else f.set_result(False))
            except RuntimeError:
                continue



@dataclass
class HostRuntime:
    """Bundle the host-facing event, log and approval adapters."""

    events: RuntimeEventBus
    printer: HostPrinter
    approvals: ApprovalBroker
    permissions: Any

    def attach(self, session) -> None:
        """Transfer lifecycle ownership to a RuntimeSession."""
        session.events = self.events
        session.approvals = self.approvals
        session.permissions = self.permissions

    def build_brain_factory(self, **dependencies):
        """Build per-task Brains with this host's session permission manager."""
        from .brain import build_brain_factory

        if dependencies.get("permission_manager") is None:
            dependencies["permission_manager"] = self.permissions
        if dependencies.get("confirm") is None:
            dependencies["confirm"] = self.approvals.confirm
        return build_brain_factory(**dependencies)


def build_host_runtime(
    clock: SessionClock,
    *,
    fallback: Callable[[str], None] | None = None,
    approval_timeout_s: float = 90.0,
    permission_mode: str = "preview",
) -> HostRuntime:
    from .permissions import PermissionManager

    events = RuntimeEventBus(clock)
    return HostRuntime(
        events=events,
        printer=HostPrinter(events, fallback),
        approvals=ApprovalBroker(events, approval_timeout_s),
        permissions=PermissionManager(mode=permission_mode),
    )
