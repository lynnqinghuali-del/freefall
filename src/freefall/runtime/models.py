"""Reusable model-role construction for Freefall runtime hosts.

The planner Provider, intent/risk Decider and speech-to-text backend have
separate responsibilities. This factory deliberately constructs only the
first two; voice/STT lifecycle remains owned by the session host.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from ..config import Config


@dataclass(frozen=True)
class ModelRuntime:
    """Configured model clients shared by one Freefall runtime session."""

    provider: object
    decider: object
    decider_spec: str


def build_model_runtime(
    cfg: Config,
    *,
    key_available: Callable[[str], bool],
    on_note: Callable[[str], None] | None = None,
) -> ModelRuntime:
    """Build the planner and decider using the user's effective config.

    A missing configured Decider key follows the established CLI behavior:
    visibly report the fallback and use the offline local Decider. The
    planner Provider is never silently replaced.
    """
    from ..decide import get_decider
    from ..providers import get_provider

    provider = get_provider(cfg.provider, cfg)
    decider_spec = cfg.decider
    if not key_available(decider_spec):
        if on_note is not None:
            on_note(f"decider {decider_spec}: key missing, using offline 'local' decider")
        decider_spec = "local"
    decider = get_decider(decider_spec, cfg)
    return ModelRuntime(provider=provider, decider=decider, decider_spec=decider_spec)
