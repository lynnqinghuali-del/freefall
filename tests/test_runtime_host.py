from freefall.clock import SessionClock
from freefall.runtime.host import HostPrinter, RuntimeEventBus, build_host_runtime
from freefall.runtime.session import RuntimeSession


def test_event_bus_sequences_events_and_unsubscribe():
    bus = RuntimeEventBus(SessionClock())
    received = []
    unsubscribe = bus.subscribe(received.append)

    first = bus.publish("brain.status", status="starting")
    second = bus.publish("brain.status", status="ready")
    unsubscribe()
    third = bus.publish("brain.status", status="stopped")

    assert [event.sequence for event in received] == [1, 2]
    assert first.sequence == 1
    assert second.sequence == 2
    assert third.sequence == 3
    assert first.type == "brain.status"
    assert first.t <= second.t


def test_event_bus_isolates_listener_failures():
    bus = RuntimeEventBus(SessionClock())
    received = []
    bus.subscribe(lambda event: (_ for _ in ()).throw(RuntimeError("listener failed")))
    bus.subscribe(received.append)

    event = bus.publish("brain.log", message="hello")

    assert received == [event]


def test_host_printer_emits_structured_redacted_log_and_fallback():
    bus = RuntimeEventBus(SessionClock())
    received = []
    fallback = []
    bus.subscribe(received.append)
    printer = HostPrinter(bus, fallback.append)

    printer("agent says hello")

    assert received[0].type == "brain.log"
    assert received[0].data["message"] == "agent says hello"
    assert fallback == ["agent says hello"]


def test_host_build_brain_factory_always_injects_owned_permission_manager(monkeypatch):
    from freefall.runtime import brain as brain_runtime

    clock = SessionClock()
    host = build_host_runtime(clock)
    seen = {}

    def fake_factory(**kwargs):
        seen.update(kwargs)
        return "factory"

    monkeypatch.setattr(brain_runtime, "build_brain_factory", fake_factory)
    result = host.build_brain_factory(cfg=object(), live=True)

    assert result == "factory"
    assert seen["permission_manager"] is host.permissions
    assert seen["confirm"] == host.approvals.confirm


def test_host_attaches_session_permission_manager_and_shutdown_revokes_it():
    import asyncio

    host = build_host_runtime(SessionClock(), permission_mode="continuous")
    session = RuntimeSession()
    host.attach(session)

    assert session.permissions is host.permissions
    assert session.approvals is host.approvals
    assert host.permissions.snapshot().mode == "continuous"

    asyncio.run(session.close())

    assert host.permissions.snapshot().mode == "preview"
