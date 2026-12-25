
import asyncio
from types import SimpleNamespace

from freefall.clock import SessionClock
from freefall.runtime.host import ApprovalBroker, RuntimeEventBus


def test_approval_broker_emits_request_and_accepts_explicit_approval():
    async def run():
        events = RuntimeEventBus(SessionClock())
        received = []
        events.subscribe(received.append)
        broker = ApprovalBroker(events, timeout_s=1.0)
        command = SimpleNamespace(verb="press", args={"keys": ["enter"]})
        verdict = SimpleNamespace(reason="submit a form")

        pending = asyncio.create_task(broker.confirm(command, verdict))
        await asyncio.sleep(0)

        request = next(event for event in received if event.type == "approval.request")
        assert request.data["command"]["verb"] == "press"
        assert request.data["verb"] == "press"
        assert request.data["summary"]
        assert request.data["reason"] == "submit a form"
        assert broker.resolve(request.data["request_id"], True) is True
        assert await pending is True
        assert broker.resolve(request.data["request_id"], True) is False

    asyncio.run(run())


def test_approval_broker_fails_closed_on_timeout_and_shutdown():
    async def run():
        events = RuntimeEventBus(SessionClock())
        broker = ApprovalBroker(events, timeout_s=0.02)
        command = SimpleNamespace(verb="click", args={})
        verdict = SimpleNamespace(reason="confirm")
        assert await broker.confirm(command, verdict) is False

        broker.close()
        assert await broker.confirm(command, verdict) is False

    asyncio.run(run())


def test_approval_broker_close_denies_pending_request():
    async def run():
        events = RuntimeEventBus(SessionClock())
        broker = ApprovalBroker(events, timeout_s=5)
        command = SimpleNamespace(verb="delete", args={})
        verdict = SimpleNamespace(reason="irreversible")
        pending = asyncio.create_task(broker.confirm(command, verdict))
        await asyncio.sleep(0)
        broker.close()
        assert await pending is False

    asyncio.run(run())


def test_approval_broker_deny_pending_cancels_prompt_but_remains_usable():
    async def run():
        events = RuntimeEventBus(SessionClock())
        received = []
        events.subscribe(received.append)
        broker = ApprovalBroker(events, timeout_s=2)
        command = SimpleNamespace(verb="click", args={})
        verdict = SimpleNamespace(reason="ordinary action")

        pending = asyncio.create_task(broker.confirm(command, verdict))
        await asyncio.sleep(0)
        request = next(event for event in received if event.type == "approval.request")

        assert broker.deny_pending("permission_revoked") == 1
        assert await pending is False
        expired = next(event for event in received if event.type == "approval.expired")
        assert expired.data["request_id"] == request.data["request_id"]
        assert expired.data["reason"] == "permission_revoked"

        # Broker stays open and can handle a later request in the same session.
        next_pending = asyncio.create_task(broker.confirm(command, verdict))
        await asyncio.sleep(0)
        next_request = [event for event in received if event.type == "approval.request"][-1]
        assert broker.resolve(next_request.data["request_id"], True)
        assert await next_pending is True

    asyncio.run(run())
