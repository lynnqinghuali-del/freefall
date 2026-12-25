from types import SimpleNamespace

from freefall.config import Config
from freefall.runtime.models import build_model_runtime


def test_build_model_runtime_uses_configured_models(monkeypatch):
    import freefall.decide
    import freefall.providers

    calls = []
    provider = object()
    decider = object()
    monkeypatch.setattr(freefall.providers, "get_provider", lambda spec, cfg: calls.append(("provider", spec)) or provider)
    monkeypatch.setattr(freefall.decide, "get_decider", lambda spec, cfg: calls.append(("decider", spec)) or decider)
    cfg = Config(provider="openai:gpt-test", decider="openai:gpt-check")
    notes = []

    result = build_model_runtime(cfg, key_available=lambda spec: True, on_note=notes.append)

    assert result.provider is provider
    assert result.decider is decider
    assert result.decider_spec == "openai:gpt-check"
    assert calls == [("provider", "openai:gpt-test"), ("decider", "openai:gpt-check")]
    assert notes == []


def test_build_model_runtime_falls_back_to_local_decider_with_notice(monkeypatch):
    import freefall.decide
    import freefall.providers

    provider = object()
    local_decider = object()
    monkeypatch.setattr(freefall.providers, "get_provider", lambda spec, cfg: provider)
    seen = []
    monkeypatch.setattr(freefall.decide, "get_decider", lambda spec, cfg: seen.append(spec) or local_decider)
    cfg = Config(provider="openai:gpt-test", decider="anthropic:claude-test")
    notes = []

    result = build_model_runtime(cfg, key_available=lambda spec: False, on_note=notes.append)

    assert result.provider is provider
    assert result.decider is local_decider
    assert result.decider_spec == "local"
    assert seen == ["local"]
    assert notes == ["decider anthropic:claude-test: key missing, using offline 'local' decider"]


def test_build_model_runtime_does_not_require_note_callback(monkeypatch):
    import freefall.decide
    import freefall.providers

    monkeypatch.setattr(freefall.providers, "get_provider", lambda spec, cfg: "planner")
    monkeypatch.setattr(freefall.decide, "get_decider", lambda spec, cfg: "decider")
    result = build_model_runtime(Config(), key_available=lambda spec: True)

    assert result.provider == "planner"
    assert result.decider == "decider"
