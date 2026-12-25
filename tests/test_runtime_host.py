from freefall.clock import SessionClock
from freefall.runtime.host import HostPrinter, RuntimeEventBus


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



def test_build_host_runtime_attaches_owned_adapters_to_session():
    from freefall.runtime.host import build_host_runtime
    from freefall.runtime.session import RuntimeSession

    host = build_host_runtime(SessionClock(), approval_timeout_s=2)
    session = RuntimeSession()
    host.attach(session)

    assert session.events is host.events
    assert session.approvals is host.approvals
    assert host.printer.events is host.events

    import asyncio
    asyncio.run(session.close())
    assert host.approvals._closed is True
