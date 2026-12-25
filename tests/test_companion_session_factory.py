from types import SimpleNamespace

import pytest

from freefall.companion.session_factory import build_model_stack


def test_builds_configured_planner_and_decider():
    cfg = SimpleNamespace(provider="openai:gpt-test", decider="gemini:flash")
    calls = []

    def provider_factory(spec, received_cfg):
        calls.append(("provider", spec, received_cfg))
        return object()

    def decider_factory(spec, received_cfg):
        calls.append(("decider", spec, received_cfg))
        return object()

    stack = build_model_stack(
        cfg,
        provider_factory=provider_factory,
        decider_factory=decider_factory,
        has_decider_key=lambda spec: spec == "gemini:flash",
    )

    assert stack.decider_spec == "gemini:flash"
    assert stack.decider_fallback is False
    assert [call[:2] for call in calls] == [
        ("provider", "openai:gpt-test"),
        ("decider", "gemini:flash"),
    ]
    assert all(call[2] is cfg for call in calls)


def test_missing_remote_decider_key_is_explicit_local_fallback():
    cfg = SimpleNamespace(provider="ollama:qwen", decider="openai:gpt-test")
    decider_specs = []

    stack = build_model_stack(
        cfg,
        provider_factory=lambda spec, _: ("planner", spec),
        decider_factory=lambda spec, _: decider_specs.append(spec) or ("decider", spec),
        has_decider_key=lambda _: False,
    )

    assert stack.provider == ("planner", "ollama:qwen")
    assert stack.decider == ("decider", "local")
    assert stack.decider_spec == "local"
    assert stack.decider_fallback is True
    assert decider_specs == ["local"]


def test_provider_initialization_error_is_not_hidden():
    cfg = SimpleNamespace(provider="broken:model", decider="local")

    def fail_provider(spec, _):
        raise RuntimeError("provider unavailable")

    with pytest.raises(RuntimeError, match="provider unavailable"):
        build_model_stack(
            cfg,
            provider_factory=fail_provider,
            decider_factory=lambda *_: object(),
            has_decider_key=lambda _: True,
        )


def test_brain_factory_reuses_session_resources_but_creates_fresh_gate_per_task():
    from freefall.companion.session_factory import build_brain_factory

    gates = []
    front_apps = []
    created = []

    class FakeBrain:
        def __init__(self, **kwargs):
            created.append(kwargs)
            self.kwargs = kwargs

    class FakeBrainConfig:
        def __init__(self, **kwargs):
            self.values = kwargs

    cfg = SimpleNamespace(
        turns_for=lambda mode: 7 if mode == "dry-run" else 3,
        max_seconds=20,
        max_tokens=400,
        frames_per_turn=2,
        app_response_timeout_s=5,
        coordinate_space="screen",
        stt_language="zh",
    )
    shared = {name: object() for name in (
        "provider", "decider", "ring", "executor", "clock", "telemetry",
        "tasks", "killswitch", "printer", "cursor", "ax_chain",
    )}

    def gate_factory():
        gate = object()
        gates.append(gate)
        return gate

    def front_app_factory():
        app = object()
        front_apps.append(app)
        return app

    factory = build_brain_factory(
        brain_type=FakeBrain,
        brain_config_type=FakeBrainConfig,
        **shared,
        gate_factory=gate_factory,
        front_app_factory=front_app_factory,
        cfg=cfg,
        live=False,
        quiet=False,
    )

    first = factory()
    second = factory()

    assert first.kwargs["gate"] is not second.kwargs["gate"]
    assert first.kwargs["gate"] is gates[0]
    assert second.kwargs["gate"] is gates[1]
    for name, value in shared.items():
        assert first.kwargs[name] is value
        assert second.kwargs[name] is value
    assert first.kwargs["config"].values["dry_run"] is True
    assert first.kwargs["config"].values["max_turns"] == 7
    assert first.kwargs["config"].values["show_events"] is True
    assert front_apps == []
    assert first.kwargs["front_app"] is None


def test_live_brain_factory_creates_front_app_and_hides_events_when_quiet():
    from freefall.companion.session_factory import build_brain_factory

    class FakeBrain:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class FakeConfig:
        def __init__(self, **kwargs):
            self.values = kwargs

    cfg = SimpleNamespace(
        turns_for=lambda mode: 3,
        max_seconds=20,
        max_tokens=400,
        frames_per_turn=2,
        app_response_timeout_s=5,
        coordinate_space="screen",
        stt_language="zh",
    )
    app = object()
    factory = build_brain_factory(
        brain_type=FakeBrain,
        brain_config_type=FakeConfig,
        provider=object(),
        decider=object(),
        ring=object(),
        executor=object(),
        gate_factory=object,
        clock=object(),
        telemetry=object(),
        tasks=object(),
        killswitch=object(),
        printer=object(),
        cursor=object(),
        ax_chain=None,
        front_app_factory=lambda: app,
        cfg=cfg,
        live=True,
        quiet=True,
    )
    brain = factory()
    assert brain.kwargs["front_app"] is app
    assert brain.kwargs["config"].values["dry_run"] is False
    assert brain.kwargs["config"].values["max_turns"] == 3
    assert brain.kwargs["config"].values["show_events"] is False
