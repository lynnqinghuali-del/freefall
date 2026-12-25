import asyncio

from freefall.runtime.session import RuntimeSession
from freefall.runtime.host import RuntimeEventBus
from freefall.clock import SessionClock


def test_runtime_session_closes_resources_in_order_and_is_idempotent():
    async def run():
        calls = []

        class Resource:
            def __init__(self, name):
                self.name = name

            def close(self):
                calls.append(self.name)

            def stop(self):
                calls.append(self.name)

            def release_all(self):
                calls.append(self.name)

        async def close_http():
            calls.append("http")

        session = RuntimeSession(
            executor=Resource("input-release"),
            capture=Resource("capture"),
            monitor=Resource("monitor"),
            tasks=Resource("tasks"),
            telemetry=Resource("telemetry"),
            close_http=close_http,
        )

        errors = await session.close()
        again = await session.close()

        assert errors == []
        assert again == []
        assert session.closed
        assert calls == ["monitor", "capture", "input-release", "http", "tasks", "telemetry"]

    asyncio.run(run())


def test_runtime_session_partial_startup_cleanup_continues_after_failure():
    async def run():
        calls = []
        warnings = []

        class Broken:
            def close(self):
                calls.append("broken")
                raise RuntimeError("disk busy")

        class Good:
            def close(self):
                calls.append("good")

        session = RuntimeSession(
            tasks=Broken(),
            telemetry=Good(),
            on_close_error=warnings.append,
        )

        errors = await session.close()

        assert errors == ["task store: disk busy"]
        assert calls == ["broken", "good"]
        assert warnings == errors
        assert session.closed

    asyncio.run(run())


def test_runtime_session_cancels_and_awaits_voice_task():
    async def run():
        cancelled = asyncio.Event()

        async def worker():
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise

        task = asyncio.create_task(worker())
        await asyncio.sleep(0)
        session = RuntimeSession(voice_task=task)

        await session.close()

        assert cancelled.is_set()
        assert task.done()
        assert task.cancelled()

    asyncio.run(run())



def test_runtime_session_publishes_lifecycle_events():
    async def run():
        events = RuntimeEventBus(SessionClock())
        received = []
        events.subscribe(received.append)
        session = RuntimeSession(events=events)

        await session.close()

        assert [event.type for event in received] == ["session.closing", "session.closed"]
        assert received[-1].data["cleanup_errors"] == []

    asyncio.run(run())



def test_runtime_session_closes_approval_broker_before_other_host_resources():
    async def run():
        calls = []

        class Broker:
            def close(self):
                calls.append("approval")

        class Monitor:
            def stop(self):
                calls.append("monitor")

        session = RuntimeSession(approvals=Broker(), monitor=Monitor())
        await session.close()

        assert calls == ["approval", "monitor"]
        assert session.approvals is None

    asyncio.run(run())
