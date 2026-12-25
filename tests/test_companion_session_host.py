import asyncio
from types import SimpleNamespace

import pytest

from freefall.companion.session_host import CompanionSessionHost


class FakeBrain:
    def __init__(self, *, gate=None, delay=0):
        self.gate = gate
        self.delay = delay
        self.calls = []
        self.killswitch = SimpleNamespace(trigger=lambda reason: self.calls.append(("stop", reason)))

    async def run(self, text):
        self.calls.append(("run", text))
        if self.delay:
            await asyncio.sleep(self.delay)
        return SimpleNamespace(status="done", summary="完成")


@pytest.mark.asyncio
async def test_host_requires_start_and_serializes_requests():
    created = []
    active = 0
    max_active = 0

    class SerialBrain(FakeBrain):
        async def run(self, text):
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
    assert await host.close() is None


@pytest.mark.asyncio
async def test_host_rejects_empty_and_oversized_tasks():
    host = CompanionSessionHost(FakeBrain)
    await host.start()
    with pytest.raises(ValueError, match="empty_task"):
        await host.submit("  ")
    with pytest.raises(ValueError, match="task_too_large"):
        await host.submit("x" * 16385)
    await host.close()


@pytest.mark.asyncio
async def test_close_cancels_queued_tasks_and_triggers_active_killswitch():
    started = asyncio.Event()
    brains = []

    class WaitingBrain(FakeBrain):
        async def run(self, text):
            started.set()
            await asyncio.Event().wait()

    def factory():
        brain = WaitingBrain()
        brains.append(brain)
        return brain

    host = CompanionSessionHost(factory)
    await host.start()
    active_id = await host.submit("执行中的任务")
    await started.wait()
    queued_id = await host.submit("排队中的任务")
    closing = asyncio.create_task(host.close())
    await asyncio.sleep(0)
    # A real Brain observes its KillSwitch and returns; this fake simulates
    # that cooperative cancellation by waiting for the host worker to stop.
    await asyncio.sleep(0.01)
    assert brains[0].calls[-1] == ("stop", "companion_shutdown")
    # Avoid leaking the intentionally blocked fake task in this test.
    host._worker.cancel()
    await asyncio.gather(host._worker, return_exceptions=True)
    closing.cancel()
    await asyncio.gather(closing, return_exceptions=True)
    assert (await host.wait(queued_id)).status == "cancelled"
