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



def build_brain_factory(
    *,
    brain_type,
    brain_config_type,
    provider,
    decider,
    ring,
    executor,
    gate_factory,
    clock,
    telemetry,
    tasks,
    killswitch,
    printer,
    cursor,
    ax_chain,
    front_app_factory,
    cfg,
    live: bool,
    quiet: bool,
):
    """Return the CLI-compatible per-task Brain factory.

    A fresh BrainConfig and SafetyGate are created for every task. Shared
    session resources (provider, capture ring, executor, stores, clock and
    kill switch) are deliberately reused, matching Freefall's task-list
    semantics. This factory does not start or own those resources.
    """

    def new_brain():
        return brain_type(
            provider=provider,
            decider=decider,
            ring=ring,
            executor=executor,
            gate=gate_factory(),
            clock=clock,
            telemetry=telemetry,
            tasks=tasks,
            killswitch=killswitch,
            printer=printer,
            cursor=cursor,
            ax_chain=ax_chain,
            front_app=front_app_factory() if live else None,
            config=brain_config_type(
                max_turns=cfg.turns_for("drive" if live else "dry-run"),
                max_seconds=cfg.max_seconds,
                max_tokens=cfg.max_tokens,
                frames_per_turn=cfg.frames_per_turn,
                app_response_timeout_s=cfg.app_response_timeout_s,
                coordinate_space=cfg.coordinate_space,
                language=cfg.stt_language,
                dry_run=not live,
                show_events=not quiet,
            ),
        )

    return new_brain
