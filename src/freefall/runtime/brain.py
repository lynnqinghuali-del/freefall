"""Reusable Brain and safety-gate construction for desktop and CLI hosts."""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from ..brain import Brain

from ..config import Config


def build_brain_factory(
    *,
    cfg: Config,
    live: bool,
    provider,
    decider,
    ring,
    executor,
    clock,
    telemetry,
    tasks,
    killswitch,
    printer,
    confirm,
    cursor,
    ax_chain=None,
    front_app=None,
    confirmations: bool = True,
    show_events: bool = True,
    permission_manager=None,
) -> Callable[[], "Brain"]:
    """Return a per-task Brain factory with a fresh safety gate per Brain.

    Host-specific behavior (confirmation UI, printing, cursor and optional
    accessibility/front-app adapters) is injected. The Freefall Brain,
    config mapping and safety policy remain shared.
    """
    from ..brain import Brain, BrainConfig
    from ..safety import SafetyGate

    def new_brain():
        gate = SafetyGate(
            decider,
            threshold=cfg.risk_threshold,
            timeout_s=cfg.risk_timeout_s,
            mode=cfg.risk_check,
            confirm=confirm,
            permission_manager=permission_manager,
            live=live,
            confirmations=confirmations,
            fast_path=cfg.risk_fast_path,
        )
        return Brain(
            provider=provider,
            decider=decider,
            ring=ring,
            executor=executor,
            gate=gate,
            clock=clock,
            telemetry=telemetry,
            tasks=tasks,
            killswitch=killswitch,
            printer=printer,
            cursor=cursor,
            ax_chain=ax_chain,
            front_app=front_app if live else None,
            config=BrainConfig(
                max_turns=cfg.turns_for("drive" if live else "dry-run"),
                max_seconds=cfg.max_seconds,
                max_tokens=cfg.max_tokens,
                frames_per_turn=cfg.frames_per_turn,
                app_response_timeout_s=cfg.app_response_timeout_s,
                coordinate_space=cfg.coordinate_space,
                language=cfg.stt_language,
                dry_run=not live,
                show_events=show_events,
            ),
        )

    return new_brain
