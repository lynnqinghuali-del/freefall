"""Session resource ownership and deterministic shutdown for all Freefall hosts."""

from __future__ import annotations

import asyncio
import concurrent.futures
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

    async def _cancel_execution_tasks(self) -> list[str]:
        """Cancel tracked tasks safely, including tasks owned by another loop."""
        errors: list[str] = []
        tasks = tuple(self.execution_tasks)
        self.execution_tasks.clear()
        current_loop = asyncio.get_running_loop()
        local_tasks: list[asyncio.Task] = []
        remote_waiters: list[asyncio.Future] = []

        for task in tasks:
            if task.done():
                continue
            owner_loop = task.get_loop()
            if owner_loop is current_loop:
                task.cancel()
                local_tasks.append(task)
                continue
            if not owner_loop.is_running():
                task.cancel()
                continue

            completed: concurrent.futures.Future[None] = concurrent.futures.Future()

            def cancel_on_owner_loop(
                tracked: asyncio.Task = task,
                completion: concurrent.futures.Future[None] = completed,
            ) -> None:
                if tracked.done():
                    if not completion.done():
                        completion.set_result(None)
                    return
                tracked.cancel()
                tracked.add_done_callback(
                    lambda _task: completion.set_result(None)
                    if not completion.done()
                    else None
                )

            try:
                owner_loop.call_soon_threadsafe(cancel_on_owner_loop)
                remote_waiters.append(asyncio.wrap_future(completed))
            except RuntimeError as exc:
                errors.append(f"cancel execution task: {exc}")

        try:
            if local_tasks:
                await asyncio.wait_for(
                    asyncio.gather(*local_tasks, return_exceptions=True),
                    timeout=2.0,
                )
            if remote_waiters:
                await asyncio.wait_for(
                    asyncio.gather(*remote_waiters, return_exceptions=True),
                    timeout=2.0,
                )
        except asyncio.TimeoutError:
            errors.append("execution task cancellation timed out")
        return errors

    async def stop_execution(self) -> list[str]:
        """Cancel in-flight desktop work and release all held OS input."""
        errors: list[str] = []
        if self.approvals is not None:
            try:
                self.approvals.deny_pending("permission_revoked")
            except Exception as exc:
                errors.append(f"deny pending approvals: {exc}")
        errors.extend(await self._cancel_execution_tasks())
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
        errors.extend(await self._cancel_execution_tasks())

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
