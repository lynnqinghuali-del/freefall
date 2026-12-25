from freefall.config import Config
from freefall.runtime import brain as brain_runtime


def test_brain_factory_builds_fresh_gate_and_injects_host_adapters(monkeypatch):
    import freefall.brain
    import freefall.safety

    gates = []
    brains = []

    class FakeGate:
        def __init__(self, decider, **kwargs):
            self.decider = decider
            self.kwargs = kwargs
            gates.append(self)

    class FakeBrain:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            brains.append(self)

    monkeypatch.setattr(freefall.safety, "SafetyGate", FakeGate)
    monkeypatch.setattr(freefall.brain, "Brain", FakeBrain)

    cfg = Config()
    deps = {
        "provider": object(),
        "decider": object(),
        "ring": object(),
        "executor": object(),
        "clock": object(),
        "telemetry": object(),
        "tasks": object(),
        "killswitch": object(),
        "printer": object(),
        "confirm": lambda *_: True,
        "cursor": lambda: (0, 0),
        "ax_chain": None,
        "front_app": None,
    }
    make_brain = brain_runtime.build_brain_factory(
        cfg=cfg, live=False, **deps, confirmations=True, show_events=False
    )

    first = make_brain()
    second = make_brain()

    assert first is brains[0]
    assert second is brains[1]
    assert len(gates) == 2
    assert gates[0] is not gates[1]
    assert first.kwargs["gate"] is gates[0]
    assert first.kwargs["provider"] is deps["provider"]
    assert first.kwargs["executor"] is deps["executor"]
    assert first.kwargs["front_app"] is None
    assert first.kwargs["config"].show_events is False
    assert first.kwargs["config"].dry_run is True
    assert gates[0].kwargs["confirm"] is deps["confirm"]


def test_brain_factory_injects_session_permission_manager_into_gate(monkeypatch):
    import freefall.brain
    import freefall.safety
    from freefall.runtime.permissions import PermissionManager

    seen = {}

    class FakeGate:
        def __init__(self, decider, **kwargs):
            seen.update(kwargs)

    class FakeBrain:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    monkeypatch.setattr(freefall.safety, "SafetyGate", FakeGate)
    monkeypatch.setattr(freefall.brain, "Brain", FakeBrain)

    manager = PermissionManager(mode="continuous")
    cfg = Config()
    deps = {
        "provider": object(), "decider": object(), "ring": object(),
        "executor": object(), "clock": object(), "telemetry": object(),
        "tasks": object(), "killswitch": object(), "printer": object(),
        "confirm": None, "cursor": None,
    }
    factory = brain_runtime.build_brain_factory(
        cfg=cfg, live=True, **deps, permission_manager=manager
    )
    factory()

    assert seen["permission_manager"] is manager
