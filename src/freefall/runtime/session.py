"""Session resource ownership and deterministic shutdown for all Freefall hosts."""

from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class RuntimeSession:
    """Own resources created during one agent session.

    Resources are attached as they become available, so a caller can invoke
    close() after any partial startup failure. Shutdown is idempotent and
    best-effort: one cleanup failure never prevents later resources closing.
    """

    executor: Any = None
    capture: Any = None
    monitor: Any = None
    tasks: Any = None
    telemetry: Any = None
    voice_task: asyncio.Task | None = None
    execution_tasks: set[asyncio.Task] = field(default_factory=set)
    close_http: Callable[[], Any] | None = None
    events: Any = None
    approvals: Any = None
    permissions: Any = None
    on_close_error: Callable[[str], None] | None = None
    _closed: bool = field(default=False, init=False, repr=False)

    @property
    def closed(self) -> bool:
        return self._closed

    def track_execution_task(self, task: asyncio.Task) -> None:
        """Register a live desktop command so revoke/close can cancel it."""
        if self._closed:
            task.cancel()
            return
        self.execution_tasks.add(task)
        task.add_done_callback(self.execution_tasks.discard)

    async def stop_execution(self) -> list[str]:
        """Cancel in-flight desktop work and release all held OS input."""
        errors: list[str] = []
        if self.approvals is not None:
            try:
                self.approvals.deny_pending("permission_revoked")
            except Exception as exc:
                errors.append(f"deny pending approvals: {exc}")
        tasks = tuple(self.execution_tasks)
        self.execution_tasks.clear()
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self.executor is not None:
            try:
                result = self.executor.release_all()
                if inspect.isawaitable(result):
                    await result
            except Exception as exc:
                errors.append(f"release input: {exc}")
        return errors

    async def close(self) -> list[str]:
        if self._closed:
            return []
        self._closed = True
        errors: list[str] = []
        if self.events is not None:
            try:
                self.events.publish("session.closing")
            except Exception:
                pass
        execution_tasks = tuple(self.execution_tasks)
        self.execution_tasks.clear()
        for task in execution_tasks:
            if not task.done():
                task.cancel()
        if execution_tasks:
            await asyncio.gather(*execution_tasks, return_exceptions=True)


        async def attempt(label: str, action: Callable[[], Any] | None) -> None:
            if action is None:
                return
            try:
                result = action()
                if inspect.isawaitable(result):
                    await result
            except Exception as exc:  # cleanup must continue after a failed resource
                message = f"{label}: {exc}"
                errors.append(message)
                if self.on_close_error:
                    try:
                        self.on_close_error(message)
                    except Exception:
                        pass

        # Stop producers first; then release held OS input and close shared
        # services/storage. Cancelling the voice task is not enough: await it.
        if self.voice_task is not None:
            task = self.voice_task
            if not task.done():
                task.cancel()
            try:
                await asyncio.gather(task, return_exceptions=True)
            except Exception as exc:
                message = f"voice task: {exc}"
                errors.append(message)
                if self.on_close_error:
                    try:
                        self.on_close_error(message)
                    except Exception:
                        pass
            self.voice_task = None

        if self.permissions is not None:
            await attempt("permission revoke", self.permissions.revoke)
            self.permissions = None
        if self.approvals is not None:
            await attempt("approval broker", self.approvals.close)
            self.approvals = None
        await attempt("input monitor", self.monitor.stop if self.monitor is not None else None)
        self.monitor = None
        await attempt("capture", self.capture.close if self.capture is not None else None)
        self.capture = None
        await attempt("release input", self.executor.release_all if self.executor is not None else None)
        await attempt("HTTP clients", self.close_http)
        await attempt("task store", self.tasks.close if self.tasks is not None else None)
        self.tasks = None
        await attempt("telemetry", self.telemetry.close if self.telemetry is not None else None)
        self.telemetry = None
        if self.events is not None:
            try:
                self.events.publish("session.closed", cleanup_errors=list(errors))
            except Exception:
                pass
        return errors
