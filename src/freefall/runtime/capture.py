"""Reusable screen-capture runtime construction for CLI and desktop hosts."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Any, Callable

from ..clock import SessionClock
from ..config import Config
from ..types import DisplayGeometry
from ..capture.backends import make_backend
from ..capture.capturer import Capturer
from ..capture.displays import pick_display
from ..capture.gate import ChangeGate
from ..capture.ring import FrameRing


@dataclass
class CaptureRuntime:
    """One session's display, capture backend, frame ring and capture loop."""

    display: DisplayGeometry
    backend: Any
    ring: FrameRing
    capturer: Capturer

    def start(self) -> "CaptureRuntime":
        self.capturer.start()
        return self

    def close(self) -> None:
        self.capturer.stop()

    @property
    def description(self) -> str:
        unit = "px" if sys.platform == "win32" else "pt"
        return (
            f"capture: {self.backend.name} display {self.display.display_id} "
            f"{self.display.width_pt:.0f}x{self.display.height_pt:.0f} {unit} "
            f"@{self.display.scale:g}x, change-gated"
        )


def build_capture_runtime(
    cfg: Config,
    *,
    display_index: int = 0,
    capture_backend: str = "auto",
    clock: SessionClock,
    on_capture_lost: Callable[[], None] | None = None,
) -> CaptureRuntime:
    """Construct (but do not start) a capture runtime.

    Keeping construction separate from start lets a host finish wiring its
    kill switch and input-release callback before the capture thread begins.
    """
    display = pick_display(display_index)
    backend = make_backend(capture_backend, cfg.exclude_bundle_ids)
    ring = FrameRing(cfg.ring_size)
    capturer = Capturer(
        backend,
        display,
        clock,
        ring,
        fps=cfg.fps,
        max_edge=cfg.max_edge,
        jpeg_quality=cfg.jpeg_quality,
        gate=ChangeGate(cfg.change_threshold, cfg.heartbeat_s),
        on_capture_lost=on_capture_lost,
    )
    return CaptureRuntime(display, backend, ring, capturer)
