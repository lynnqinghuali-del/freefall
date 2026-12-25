"""Reusable model-role construction shared by CLI and Companion sessions.

This module deliberately does not start capture, audio, or input devices. Those
resources belong to the owning session and must be created only after its
lifecycle and safety policy are established.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class ModelStack:
    """Resolved Freefall model roles for one session."""

    provider: Any
    decider: Any
    decider_spec: str
    decider_fallback: bool


def build_model_stack(
    cfg: Any,
    *,
    provider_factory: Callable[[str, Any], Any],
    decider_factory: Callable[[str, Any], Any],
    has_decider_key: Callable[[str], bool],
) -> ModelStack:
    """Build planner and intent/risk models using the normal Freefall config.

    A missing remote Decider key preserves the CLI's established local
    fallback behavior, but the fallback is explicit in the returned value so
    Companion can display it instead of claiming a hosted model is active.
    Provider construction is never silently substituted.
    """
    provider = provider_factory(cfg.provider, cfg)
    requested_decider = cfg.decider
    fallback = not has_decider_key(requested_decider)
    effective_decider = "local" if fallback else requested_decider
    decider = decider_factory(effective_decider, cfg)
    return ModelStack(
        provider=provider,
        decider=decider,
        decider_spec=effective_decider,
        decider_fallback=fallback,
    )
