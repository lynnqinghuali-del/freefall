"""Session-scoped permission policy for interactive desktop hosts.

The manager never overrides an explicit deny. Continuous mode suppresses
ordinary per-action prompts only; force-confirm verdicts (credentials,
payments, signatures, unread targets and other hard safety rules) still ask.
"""
from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Literal

from ..commands import Command

PermissionMode = Literal["preview", "per_action", "continuous"]


@dataclass(frozen=True)
class PermissionSnapshot:
    mode: PermissionMode
    granted: bool
    scope: str
    generation: int


class PermissionManager:
    """Owns the user's current permission mode for one runtime session."""

    def __init__(
        self,
        *,
        mode: PermissionMode = "preview",
        scope: str = "session",
    ) -> None:
        if mode not in ("preview", "per_action", "continuous"):
            raise ValueError("invalid_permission_mode")
        if scope != "session":
            raise ValueError("unsupported_permission_scope")
        self._mode: PermissionMode = mode
        self._scope = scope
        self._generation = 0
        self._lock = threading.RLock()

    def snapshot(self) -> PermissionSnapshot:
        with self._lock:
            return PermissionSnapshot(
                mode=self._mode,
                granted=self._mode != "preview",
                scope=self._scope,
                generation=self._generation,
            )

    def set_mode(self, mode: PermissionMode) -> PermissionSnapshot:
        if mode not in ("preview", "per_action", "continuous"):
            raise ValueError("invalid_permission_mode")
        with self._lock:
            self._mode = mode
            self._generation += 1
            return self.snapshot()

    def revoke(self) -> PermissionSnapshot:
        """Immediately return the session to read-only preview mode."""
        return self.set_mode("preview")

    async def authorize(
        self,
        command: Command,
        verdict: Any,
        confirm: Callable[[Command, Any], Awaitable[bool]] | None,
    ) -> Any:
        from ..safety.gate import Verdict
        """Apply permission mode after SafetyGate's deny/force rules are known."""
        with self._lock:
            mode = self._mode
            generation = self._generation

        if verdict.action == "deny":
            return verdict
        if mode == "preview":
            return Verdict("deny", "permission mode is preview-only")
        if verdict.action == "allow":
            with self._lock:
                if self._generation != generation or self._mode == "preview":
                    return Verdict("deny", "permission revoked before execution")
            return verdict

        # Continuous mode avoids ordinary repetitive prompts. A forced
        # confirmation is never bypassed, even in continuous mode.
        if mode == "continuous" and not verdict.force:
            with self._lock:
                if self._generation != generation or self._mode == "preview":
                    return Verdict("deny", "permission revoked before execution")
                verdict.action = "allow"
                verdict.reason += " (continuous session permission)"
            return verdict

        approved = False
        if confirm is not None:
            try:
                approved = bool(await confirm(command, verdict))
            except asyncio.CancelledError:
                raise
            except Exception:
                approved = False
        with self._lock:
            if self._generation != generation or self._mode == "preview":
                return Verdict("deny", "permission revoked while awaiting confirmation")
        if approved:
            verdict.action = "allow"
            verdict.reason += " (confirmed by user)"
            verdict.confirmed = True
            return verdict
        verdict.action = "deny"
        verdict.reason += " (not confirmed)"
        return verdict
