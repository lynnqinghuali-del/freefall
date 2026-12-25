import asyncio
import threading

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


def test_stop_execution_cancels_registered_commands_and_releases_all_input():
    async def run():
        cancelled = asyncio.Event()
        calls = []

        async def command():
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise

        class Executor:
            async def release_all(self):
                calls.append("release_all")

        task = asyncio.create_task(command())
        await asyncio.sleep(0)
        session = RuntimeSession(executor=Executor())
        session.track_execution_task(task)
        errors = await session.stop_execution()

        assert errors == []
        assert cancelled.is_set()
        assert task.cancelled()
        assert calls == ["release_all"]

    asyncio.run(run())


def test_stop_execution_cancels_tasks_owned_by_another_event_loop():
    async def run():
        loop = asyncio.new_event_loop()
        ready = threading.Event()
        cancelled = threading.Event()
        tracked = {}

        def run_loop():
            asyncio.set_event_loop(loop)

            async def command():
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    cancelled.set()
                    raise

            tracked["task"] = loop.create_task(command())
            loop.call_soon(ready.set)
            loop.run_forever()

        thread = threading.Thread(target=run_loop, daemon=True)
        thread.start()
        assert await asyncio.to_thread(ready.wait, 2.0)

        session = RuntimeSession()
        session.track_execution_task(tracked["task"])
        errors = await session.stop_execution()

        assert errors == []
        assert await asyncio.to_thread(cancelled.wait, 1.0)

        loop.call_soon_threadsafe(loop.stop)
        await asyncio.to_thread(thread.join, 2.0)
        loop.close()

    asyncio.run(run())
