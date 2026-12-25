'''Long-lived Companion task host built on Freefall Brain sessions.

The host owns task serialization and cancellation, not device construction.
Callers inject the native Brain factory and remain responsible for creating
and closing the session resources supplied to that factory.
'''
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class SessionTask:
    task_id: str
    text: str


@dataclass(frozen=True)
class SessionTaskResult:
    task_id: str
    status: str
    summary: str = ""


class CompanionSessionHost:
    '''Serialize text/voice requests into one long-lived Companion session.

    A single worker consumes a bounded queue. Every task gets a fresh Brain
    from brain_factory (and therefore a fresh SafetyGate), while the factory
    may reuse session-scoped Provider, Executor, TaskStore and KillSwitch
    resources. The host defaults to accepting no work until start.
    '''

    def __init__(self, brain_factory: Callable[[], Any], *, queue_size: int = 8, on_result=None):
        if queue_size < 1:
            raise ValueError("queue_size_must_be_positive")
        self._brain_factory = brain_factory
        self._queue: asyncio.Queue[SessionTask | None] = asyncio.Queue(maxsize=queue_size)
        self._on_result = on_result
        self._worker: asyncio.Task | None = None
        self._active_brain: Any | None = None
        self._closed = False
        self._started = False
        self._sequence = 0
        self._results: dict[str, asyncio.Future] = {}

    @property
    def started(self) -> bool:
        return self._started and not self._closed

    @property
    def busy(self) -> bool:
        return self._active_brain is not None

    async def start(self) -> None:
        if self._closed:
            raise RuntimeError("session_host_closed")
        if self._started:
            return
        self._started = True
        self._worker = asyncio.create_task(self._run(), name="xiaoshen-companion-session")

    async def submit(self, text: str) -> str:
        if not self.started:
            raise RuntimeError("session_host_not_started")
        clean = text.strip()
        if not clean:
            raise ValueError("empty_task")
        if len(clean) > 16384:
            raise ValueError("task_too_large")
        self._sequence += 1
        task_id = f"companion-{self._sequence}"
        future = asyncio.get_running_loop().create_future()
        self._results[task_id] = future
        try:
            self._queue.put_nowait(SessionTask(task_id, clean))
        except asyncio.QueueFull:
            self._results.pop(task_id, None)
            raise RuntimeError("task_queue_full") from None
        return task_id

    async def wait(self, task_id: str) -> SessionTaskResult:
        future = self._results.get(task_id)
        if future is None:
            raise KeyError("unknown_task_id")
        return await future

    async def _run(self) -> None:
        while True:
            item = await self._queue.get()
            try:
                if item is None:
                    return
                brain = self._brain_factory()
                self._active_brain = brain
                try:
                    request = None

                    def register_task() -> None:
                        nonlocal request
                        store = getattr(brain, "tasks", None)
                        add = getattr(store, "add", None)
                        if not callable(add):
                            raise RuntimeError("brain_task_store_unavailable")
                        request = add(item.text, activate=True)
                        brain.note_task_id = request.id

                    result = await brain.run(item.text, under_lock=register_task)
                    outcome = SessionTaskResult(
                        item.task_id,
                        str(getattr(result, "status", "unknown")),
                        str(getattr(result, "summary", ""))[:4096],
                    )
                    if request is None:
                        raise RuntimeError("brain_did_not_register_task")
                    if outcome.status == "done":
                        store = getattr(brain, "tasks", None)
                        get_record = getattr(store, "get", None)
                        mark_done = getattr(store, "done", None)
                        record = get_record(request.id) if callable(get_record) else None
                        if record is not None and getattr(record, "status", None) != "done" and callable(mark_done):
                            mark_done(request.id)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    outcome = SessionTaskResult(item.task_id, "error", type(exc).__name__)
                future = self._results.get(item.task_id)
                if future is not None and not future.done():
                    future.set_result(outcome)
                if self._on_result is not None:
                    emitted = self._on_result(outcome)
                    if asyncio.iscoroutine(emitted):
                        await emitted
            finally:
                self._active_brain = None
                self._queue.task_done()

    async def stop_active(self, reason: str = "user_stop") -> None:
        brain = self._active_brain
        killswitch = getattr(brain, "killswitch", None)
        trigger = getattr(killswitch, "trigger", None)
        if callable(trigger):
            trigger(reason)
        cancel = getattr(brain, "cancel", None)
        if callable(cancel):
            value = cancel()
            if asyncio.iscoroutine(value):
                await value

    async def close(self, *, cancel_active: bool = True) -> None:
        if self._closed:
            return
        self._closed = True
        if not self._started or self._worker is None:
            return
        if cancel_active:
            await self.stop_active("companion_shutdown")
        while True:
            try:
                item = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if item is not None:
                future = self._results.get(item.task_id)
                if future is not None and not future.done():
                    future.set_result(SessionTaskResult(item.task_id, "cancelled", "session_closed"))
            self._queue.task_done()
        self._queue.put_nowait(None)
        try:
            await asyncio.wait_for(self._worker, timeout=10)
        except asyncio.TimeoutError:
            self._worker.cancel()
            await asyncio.gather(self._worker, return_exceptions=True)
