import asyncio
from types import SimpleNamespace

import pytest

from freefall.companion.session_host import CompanionSessionHost


def test_host_requires_start_and_serializes_requests():
    async def scenario():
        created = []
        active = 0
        max_active = 0

        class SerialBrain:
            def __init__(self):
                self.tasks = SimpleNamespace(add=lambda text, activate: SimpleNamespace(id=text, status="active"))

            async def run(self, text, under_lock=None):
                if under_lock:
                    under_lock()
                nonlocal active, max_active
                active += 1
                max_active = max(max_active, active)
                await asyncio.sleep(0.02)
                active -= 1
                return SimpleNamespace(status="done", summary=text)

        host = CompanionSessionHost(lambda: created.append(SerialBrain()) or created[-1])
        with pytest.raises(RuntimeError, match="not_started"):
            await host.submit("hello")
        await host.start()
        first = await host.submit("第一条")
        second = await host.submit("第二条")
        result1, result2 = await asyncio.gather(host.wait(first), host.wait(second))
        assert result1.status == result2.status == "done"
        assert result1.summary == "第一条"
        assert result2.summary == "第二条"
        assert max_active == 1
        assert len(created) == 2
        await host.close()

    asyncio.run(scenario())


def test_host_rejects_empty_and_oversized_tasks():
    async def scenario():
        host = CompanionSessionHost(lambda: None)
        await host.start()
        with pytest.raises(ValueError, match="empty_task"):
            await host.submit("  ")
        with pytest.raises(ValueError, match="task_too_large"):
            await host.submit("x" * 16385)
        await host.close()

    asyncio.run(scenario())


def test_close_stops_active_brain_and_marks_queued_work_cancelled():
    async def scenario():
        started = asyncio.Event()
        stopped = asyncio.Event()
        created = []

        class CooperativeBrain:
            def __init__(self):
                self.killswitch = SimpleNamespace(trigger=lambda reason: stopped.set())
                self.tasks = SimpleNamespace(add=lambda text, activate: SimpleNamespace(id=text, status="active"))

            async def run(self, text, under_lock=None):
                if under_lock:
                    under_lock()
                started.set()
                await stopped.wait()
                return SimpleNamespace(status="stopped", summary="stopped")

        def factory():
            brain = CooperativeBrain()
            created.append(brain)
            return brain

        host = CompanionSessionHost(factory)
        await host.start()
        active_id = await host.submit("当前任务")
        await started.wait()
        queued_id = await host.submit("排队任务")
        await host.close()
        assert (await host.wait(active_id)).status == "stopped"
        assert (await host.wait(queued_id)).status == "cancelled"
        assert len(created) == 1
        assert not host.started
        with pytest.raises(RuntimeError, match="closed"):
            await host.start()

    asyncio.run(scenario())
