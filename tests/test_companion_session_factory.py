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
