"""Reusable local input-execution runtime construction."""

from __future__ import annotations

from ..act.backend import make_input_backend
from ..act.executor import Executor
from ..clock import SessionClock
from ..safety.killswitch import KillSwitch


def build_executor(*, live: bool, clock: SessionClock, killswitch: KillSwitch) -> Executor:
    """Create the same platform input backend and Executor used by the CLI."""
    return Executor(make_input_backend(live), clock, killswitch, live=live)
