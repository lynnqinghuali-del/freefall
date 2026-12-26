"""Safe-preview Brain session owned by the Companion Runtime Worker.

This host deliberately reuses Freefall's configured model, capture, executor,
TaskStore, SafetyGate and Brain factories. The first integration milestone is
read-only planning: the Executor is always built with live=False.
"""
from __future__ import annotations

import asyncio
import sys
import threading
from pathlib import Path

from ..clock import SessionClock
from .session import RuntimeSession


class CompanionBrainHost:
    """Run one Freefall Brain at a time while keeping the IPC reader responsive."""

    def __init__(
        self,
        host,
        session: RuntimeSession | None = None,
        *,
        input_monitor_factory=None,
    ) -> None:
        self.host = host
        self.session = session or RuntimeSession()
        self.host.attach(self.session)
        # Injectable for deterministic tests; production uses Freefall's
        # existing listen-only OS hook rather than a second input-monitor stack.
        self._input_monitor_factory = input_monitor_factory
        self._lock = threading.RLock()
        self._build_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._closed = False
        self._cancel_requested = False
        self._brain_factory = None
        self._runtime_models: dict[str, str] = {}
        self._active_brain = None
        self._active_loop = None
        self._active_task_id: str | None = None
        self._pending_task_id: str | None = None
        self._pending_utterances: list[str] = []
        self._pending_context: str | None = None
        self._pending_fresh_frame_after_seq: int | None = None
        self._pending_read_only_first_turns = 0

    @property
    def busy(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def submit(
        self,
        task_id: str,
        text: str,
        *,
        initial_context: str | None = None,
        fresh_frame_after_seq: int | None = None,
        read_only_first_turns: int = 0,
    ) -> bool:
        if not isinstance(task_id, str) or not task_id.strip() or len(task_id) > 128:
            return False
        if not isinstance(text, str) or not text.strip() or len(text) > 8000:
            return False
        if fresh_frame_after_seq is not None and (
            type(fresh_frame_after_seq) is not int or fresh_frame_after_seq < 0
        ):
            return False
        if type(read_only_first_turns) is not int or not 0 <= read_only_first_turns <= 3:
            return False
        with self._lock:
            if self._closed or (self._thread is not None and self._thread.is_alive()):
                return False
            self._cancel_requested = False
            self._pending_task_id = task_id
            self._pending_utterances = []
            self._pending_context = (
                initial_context.strip()[:4000]
                if isinstance(initial_context, str) and initial_context.strip()
                else None
            )
            self._pending_fresh_frame_after_seq = fresh_frame_after_seq
            self._pending_read_only_first_turns = read_only_first_turns
            self._thread = threading.Thread(
                target=self._thread_main,
                args=(task_id, text.strip()),
                name="xiaoshen-companion-brain",
                daemon=True,
            )
            self._thread.start()
            return True

    def add_utterance(self, task_id: str, text: str) -> bool:
        """Append an accepted final voice transcript to the active Brain."""
        if not isinstance(text, str) or not text.strip() or len(text) > 8000:
            return False
        queued = False
        with self._lock:
            if self._closed:
                return False
            if self._pending_task_id == task_id and self._active_brain is None:
                self._pending_utterances.append(text.strip())
                queued = True
            elif (
                self._active_task_id == task_id
                and self._active_brain is not None
                and self._active_loop is not None
                and self._active_loop.is_running()
            ):
                try:
                    self._active_loop.call_soon_threadsafe(
                        self._active_brain.add_utterance, text.strip()
                    )
                except RuntimeError:
                    return False
            else:
                return False
        self.host.events.publish(
            "brain.voice_followup",
            task_id=task_id,
            text=text.strip(),
            queued_during_startup=queued,
        )
        return True

    def _note(self, message: str) -> None:
        self.host.events.publish("brain.log", message=message[:1000])

    def _build_brain_factory(self):
        # Serialize lazy startup against shutdown. If close wins, no resources
        # may be created after RuntimeSession has already been closed.
        with self._build_lock:
            with self._lock:
                if self._closed or self.session.closed:
                    raise RuntimeError("runtime_session_closed")
            return self._build_brain_factory_locked()

    def _build_brain_factory_locked(self):
        if self._brain_factory is not None:
            return self._brain_factory

        from ..cli import _vendor_has_key
        from ..config import load_config
        from ..providers._http import aclose_all
        from ..safety import KillSwitch
        from ..tasks import TaskStore
        from ..telemetry import Telemetry
        from .brain import build_brain_factory
        from .capture import build_capture_runtime
        from .execution import build_executor
        from .models import build_model_runtime

        cfg = load_config(None, {})
        clock = SessionClock()
        telemetry = Telemetry(cfg.runs_dir, clock)
        self.session.telemetry = telemetry
        self.session.close_http = aclose_all

        model_runtime = build_model_runtime(
            cfg,
            key_available=lambda spec: _vendor_has_key(cfg, spec),
            on_note=self._note,
        )
        self._runtime_models = {
            "planner": cfg.provider,
            "decider": model_runtime.decider_spec,
        }

        killswitch = KillSwitch()
        executor = build_executor(live=False, clock=clock, killswitch=killswitch)
        self.session.executor = executor

        def capture_lost() -> None:
            killswitch.trigger("screen capture failed")
            try:
                executor.release_all()
            except Exception:
                pass

        capture = build_capture_runtime(
            cfg,
            display_index=cfg.display,
            capture_backend="auto",
            clock=clock,
            on_capture_lost=capture_lost,
        )
        self.session.capture = capture
        capture.start()

        tasks = TaskStore(Path(cfg.data_dir) / "tasks.sqlite", session=telemetry.session_id)
        self.session.tasks = tasks

        from ..capture.displays import cursor_position

        ax_chain = None
        if sys.platform != "win32":
            from ..act.ax import element_chain
            ax_chain = element_chain

        self._brain_factory = build_brain_factory(
            cfg=cfg,
            live=False,
            provider=model_runtime.provider,
            decider=model_runtime.decider,
            ring=capture.ring,
            executor=executor,
            clock=clock,
            telemetry=telemetry,
            tasks=tasks,
            killswitch=killswitch,
            printer=self.host.printer,
            confirm=self.host.approvals.confirm,
            cursor=cursor_position,
            ax_chain=ax_chain,
            front_app=None,
            confirmations=cfg.confirmations,
            show_events=True,
            permission_manager=self.host.permissions,
        )
        self.host.events.publish(
            "brain.models",
            planner=self._runtime_models["planner"],
            decider=self._runtime_models["decider"],
            stt=cfg.stt,
            execution_mode="safe_preview",
        )
        self._note("Freefall Brain 已初始化；当前为安全预览模式，不会注入鼠标或键盘。")
        return self._brain_factory

    def _ensure_input_monitor(self, brain) -> None:
        """Attach Freefall's listen-only user-input monitor to the active Brain.

        The monitor is session-scoped and routes events to whichever Brain is
        active. It never blocks or modifies OS input. Real user interaction
        interrupts the current Brain; Esc twice remains the existing KillSwitch.
        """
        if self.session.monitor is not None:
            brain.user_idle = self.session.monitor.idle_for
            return
        killswitch = getattr(brain, "killswitch", None)
        if killswitch is None or not callable(getattr(brain, "interrupt", None)):
            return
        factory = self._input_monitor_factory

        def on_user_input(kind, keycode=None, at=None):
            with self._lock:
                active_brain = self._active_brain
                active_loop = self._active_loop
            if active_brain is None or active_loop is None or not active_loop.is_running():
                return
            try:
                active_loop.call_soon_threadsafe(
                    active_brain.interrupt,
                    f"user {kind}",
                    keycode,
                    at,
                )
            except RuntimeError:
                # The task loop may be closing while the OS hook is delivering
                # its final callback. The next session snapshot remains valid.
                return

        def on_kill():
            # Wake a Brain blocked in an async wait as well as tripping the
            # shared KillSwitch (which the Executor checks before each action).
            with self._lock:
                active_brain = self._active_brain
                active_loop = self._active_loop
                task_id = self._active_task_id
            if active_brain is not None and active_loop is not None and active_loop.is_running():
                try:
                    active_loop.call_soon_threadsafe(
                        active_brain.interrupt,
                        "kill switch: Esc pressed twice",
                    )
                except RuntimeError:
                    pass
            self.host.events.publish(
                "runtime.kill_switch",
                reason="Esc pressed twice",
                task_id=task_id,
            )

        try:
            if factory is None:
                from ..act.interrupt import UserInputMonitor
                factory = UserInputMonitor
            monitor = factory(
                killswitch,
                on_user_input=on_user_input,
                on_kill=on_kill,
            ).start()
        except Exception as exc:
            # Input monitoring is a safety prerequisite for future live mode,
            # but must not prevent today's read-only preview from working.
            self.host.events.publish(
                "runtime.input_monitor",
                enabled=False,
                error=type(exc).__name__,
            )
            self._note("系统输入监控未能启动；当前仍处于安全预览模式。")
            return
        self.session.monitor = monitor
        brain.user_idle = monitor.idle_for
        self.host.events.publish(
            "runtime.input_monitor",
            enabled=not bool(getattr(monitor, "error", None)),
            error=type(getattr(monitor, "error", None)).__name__
            if getattr(monitor, "error", None)
            else "",
        )
        if getattr(monitor, "error", None):
            self._note("系统输入监控未能启动；当前仍处于安全预览模式。")

    async def _run_task(self, task_id: str, text: str) -> None:
        try:
            current = asyncio.current_task()
            if current is not None:
                self.session.track_execution_task(current)
            with self._lock:
                cancel_requested = self._cancel_requested or self._closed
            if cancel_requested:
                raise asyncio.CancelledError
            factory = self._build_brain_factory()
            with self._lock:
                cancel_requested = self._cancel_requested or self._closed
            if cancel_requested:
                raise asyncio.CancelledError
            brain = factory()
            with self._lock:
                self._active_brain = brain
                self._active_loop = asyncio.get_running_loop()
                self._active_task_id = task_id
                pending_utterances = list(self._pending_utterances)
                self._pending_utterances.clear()
                pending_context = self._pending_context
                self._pending_context = None
                fresh_frame_after_seq = self._pending_fresh_frame_after_seq
                read_only_first_turns = self._pending_read_only_first_turns
            self._ensure_input_monitor(brain)
            for utterance in pending_utterances:
                brain.add_utterance(utterance)
            if pending_context:
                brain.feedback.append(pending_context)
            if read_only_first_turns:
                brain_config = getattr(brain, "cfg", None)
                if brain_config is None:
                    raise RuntimeError("resume_read_only_gate_unavailable")
                brain_config.read_only_first_turns = read_only_first_turns
            if fresh_frame_after_seq is not None:
                capture = self.session.capture
                ring = getattr(capture, "ring", None)
                if ring is None:
                    raise RuntimeError("resume_screen_capture_unavailable")
                fresh_frame = await ring.wait_for(
                    lambda frame: frame.seq > fresh_frame_after_seq,
                    timeout=5.0,
                )
                if fresh_frame is None:
                    raise RuntimeError("resume_fresh_screen_timeout")
                self.host.events.publish(
                    "task.resume_screen_ready",
                    task_id=task_id,
                    frame_seq=fresh_frame.seq,
                )
            with self._lock:
                cancel_requested = self._cancel_requested or self._closed
            if cancel_requested:
                raise asyncio.CancelledError
            self.host.events.publish(
                "task.state",
                task={"task_id": task_id, "title": text, "state": "planning",
                      "execution_mode": "safe_preview"},
                recent_count=0,
            )
            result = await brain.run(text)
            status = getattr(result, "status", "unknown")
            summary = getattr(result, "summary", "") or ""
            self.host.events.publish(
                "task.state",
                task={"task_id": task_id, "title": text, "state": status,
                      "summary": summary[:1000], "execution_mode": "safe_preview"},
                recent_count=0,
            )
            self.host.events.publish(
                "brain.completed",
                task_id=task_id,
                status=status,
                turns=int(getattr(result, "turns", 0) or 0),
                commands=int(getattr(result, "commands", 0) or 0),
                summary=summary[:1000],
            )
        except asyncio.CancelledError:
            self.host.events.publish(
                "task.state",
                task={"task_id": task_id, "title": text, "state": "interrupted"},
                recent_count=0,
            )
            raise
        except Exception as exc:
            self.host.events.publish(
                "task.state",
                task={"task_id": task_id, "title": text, "state": "error"},
                recent_count=0,
            )
            self.host.events.publish(
                "runtime.error",
                error="brain_start_or_run_failed",
                detail=type(exc).__name__,
                task_id=task_id,
            )
        finally:
            with self._lock:
                if self._active_task_id == task_id:
                    self._active_brain = None
                    self._active_loop = None
                    self._active_task_id = None
                if self._pending_task_id == task_id:
                    self._pending_task_id = None
                    self._pending_utterances.clear()
                    self._pending_context = None
                    self._pending_fresh_frame_after_seq = None
                    self._pending_read_only_first_turns = 0

    def _thread_main(self, task_id: str, text: str) -> None:
        try:
            asyncio.run(self._run_task(task_id, text))
        except asyncio.CancelledError:
            pass
        finally:
            with self._lock:
                self._thread = None
                if not self._closed:
                    self._cancel_requested = False

    def cancel(self) -> None:
        """Cancel the active Brain task and release any held input."""
        with self._lock:
            active = self._thread is not None and self._thread.is_alive()
            if active:
                self._cancel_requested = True
        if active:
            try:
                asyncio.run(self.session.stop_execution())
            except Exception:
                self.host.events.publish("runtime.error", error="brain_cancel_failed")

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._cancel_requested = True
            thread = self._thread
        # Wait for any in-progress synchronous model/capture construction to
        # finish attaching resources before RuntimeSession closes them.
        with self._build_lock:
            pass
        try:
            asyncio.run(self.session.close())
        except Exception:
            self.host.events.publish("runtime.error", error="brain_session_close_failed")
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=3.0)
