from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace

from freefall.clock import SessionClock
from freefall.runtime.companion_brain import CompanionBrainHost
from freefall.runtime.host import build_host_runtime


def _host_with_fake_brain(run):
    host = build_host_runtime(SessionClock(), permission_mode="preview")
    runner = CompanionBrainHost(host)
    runner._brain_factory = lambda: SimpleNamespace(run=run)
    return host, runner


def test_companion_brain_host_runs_one_task_and_emits_result():
    events = []
    completed = threading.Event()
    host, runner = _host_with_fake_brain(
        lambda text: _fake_result(text, completed)
    )
    host.events.subscribe(lambda event: events.append(event))

    assert runner.submit("task-1", "检查当前屏幕")
    assert not runner.submit("task-2", "第二个任务")
    assert completed.wait(2.0)
    deadline = time.monotonic() + 2.0
    while runner.busy and time.monotonic() < deadline:
        time.sleep(0.01)

    assert not runner.busy
    assert any(e.type == "brain.completed" and e.data["task_id"] == "task-1" for e in events)
    runner.close()


async def _fake_result(text, completed):
    completed.set()
    await asyncio.sleep(0.1)
    return SimpleNamespace(status="done", summary=f"预览完成：{text}", turns=1, commands=0)


def test_resume_waits_for_post_request_frame_and_sets_read_only_turn():
    from types import SimpleNamespace

    completed = threading.Event()
    observed = {}

    class FakeRing:
        async def wait_for(self, predicate, timeout):
            observed["timeout"] = timeout
            frame = SimpleNamespace(seq=12)
            assert predicate(frame)
            observed["fresh_frame_seq"] = frame.seq
            return frame

    host = build_host_runtime(SessionClock(), permission_mode="preview")
    runner = CompanionBrainHost(host)
    runner.session.capture = SimpleNamespace(ring=FakeRing(), close=lambda: None)

    class FakeBrain:
        cfg = SimpleNamespace(read_only_first_turns=0)
        feedback = []

        async def run(self, text):
            observed["read_only_first_turns"] = self.cfg.read_only_first_turns
            observed["task_text"] = text
            completed.set()
            return SimpleNamespace(status="done", summary="reconciled", turns=1, commands=0)

    brain = FakeBrain()
    runner._brain_factory = lambda: brain

    assert runner.submit(
        "resume-task",
        "恢复任务",
        fresh_frame_after_seq=11,
        read_only_first_turns=1,
    )
    assert completed.wait(2.0)
    deadline = time.monotonic() + 2.0
    while runner.busy and time.monotonic() < deadline:
        time.sleep(0.01)

    assert observed == {
        "timeout": 5.0,
        "fresh_frame_seq": 12,
        "read_only_first_turns": 1,
        "task_text": "恢复任务",
    }
    runner.close()


def test_companion_brain_host_cancel_releases_tracked_task():
    started = threading.Event()
    events = []
    host = build_host_runtime(SessionClock(), permission_mode="preview")
    runner = CompanionBrainHost(host)

    async def blocked(_text):
        started.set()
        await asyncio.Event().wait()
        return SimpleNamespace(status="done", summary="", turns=0, commands=0)

    runner._brain_factory = lambda: SimpleNamespace(run=blocked)
    host.events.subscribe(lambda event: events.append(event))

    assert runner.submit("task-cancel", "等待并取消")
    assert started.wait(2.0)
    runner.cancel()

    deadline = time.monotonic() + 3.0
    while runner.busy and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not runner.busy
    assert any(
        e.type == "task.state" and e.data.get("task", {}).get("state") == "interrupted"
        for e in events
    )
    runner.close()



def test_companion_brain_host_queues_voice_followup_during_startup():
    build_started = threading.Event()
    release_build = threading.Event()
    run_started = threading.Event()
    followup_received = threading.Event()
    host = build_host_runtime(SessionClock(), permission_mode="preview")
    runner = CompanionBrainHost(host)

    class FakeBrain:
        def add_utterance(self, text):
            assert text == "再补充一项要求"
            followup_received.set()

        async def run(self, _text):
            run_started.set()
            await asyncio.Event().wait()

    brain = FakeBrain()

    def build_factory():
        build_started.set()
        release_build.wait(2.0)
        return lambda: brain

    runner._build_brain_factory = build_factory
    assert runner.submit("voice-task", "帮我查看当前屏幕")
    assert build_started.wait(2.0)
    assert runner.add_utterance("voice-task", "再补充一项要求")
    release_build.set()
    assert run_started.wait(2.0)
    assert followup_received.wait(2.0)
    runner.cancel()
    runner.close()

def test_companion_brain_host_rejects_invalid_or_oversized_task():
    host, runner = _host_with_fake_brain(lambda _text: _fake_result(_text, threading.Event()))
    assert not runner.submit("", "task")
    assert not runner.submit("task", " ")
    assert not runner.submit("task", "x" * 8001)
    runner.close()


def test_companion_brain_host_delivers_voice_followup_on_brain_event_loop():
    started = threading.Event()
    received = threading.Event()
    host = build_host_runtime(SessionClock(), permission_mode="preview")
    runner = CompanionBrainHost(host)

    class FakeBrain:
        def add_utterance(self, text):
            assert text == "继续检查"
            received.set()

        async def run(self, _text):
            started.set()
            await asyncio.Event().wait()

    brain = FakeBrain()
    runner._brain_factory = lambda: brain

    assert runner.submit("active-voice-task", "检查屏幕")
    assert started.wait(2.0)
    assert runner.add_utterance("active-voice-task", "继续检查")
    assert received.wait(2.0)
    runner.cancel()
    runner.close()


def test_companion_brain_factory_is_forced_into_safe_preview(monkeypatch, tmp_path):
    from types import SimpleNamespace

    import freefall.cli as cli
    import freefall.config as config
    import freefall.providers._http as http
    import freefall.safety as safety
    import freefall.tasks as tasks
    import freefall.telemetry as telemetry
    import freefall.capture.displays as displays
    import freefall.runtime.brain as brain_runtime
    import freefall.runtime.capture as capture_runtime
    import freefall.runtime.companion_brain as companion_brain
    import freefall.runtime.execution as execution_runtime
    import freefall.runtime.models as model_runtime_module

    cfg = SimpleNamespace(
        provider="configured-planner",
        decider="configured-decider",
        stt="configured-stt",
        runs_dir=tmp_path,
        data_dir=tmp_path,
        display=0,
        confirmations=True,
    )
    monkeypatch.setattr(config, "load_config", lambda *_args, **_kwargs: cfg)
    monkeypatch.setattr(cli, "_vendor_has_key", lambda *_args: True)
    monkeypatch.setattr(http, "aclose_all", lambda: None)
    monkeypatch.setattr(companion_brain.sys, "platform", "win32")
    monkeypatch.setattr(displays, "cursor_position", lambda: (0, 0))

    class FakeTelemetry:
        session_id = "test-session"

        def __init__(self, *_args):
            pass

        def close(self):
            pass

    class FakeTasks:
        def __init__(self, *_args, **_kwargs):
            pass

        def close(self):
            pass

    class FakeExecutor:
        def release_all(self):
            pass

    class FakeCapture:
        ring = object()

        def start(self):
            return self

        def close(self):
            pass

    class FakeKillSwitch:
        def trigger(self, _reason):
            pass

    observed = {}
    monkeypatch.setattr(telemetry, "Telemetry", FakeTelemetry)
    monkeypatch.setattr(tasks, "TaskStore", FakeTasks)
    monkeypatch.setattr(safety, "KillSwitch", FakeKillSwitch)
    monkeypatch.setattr(
        model_runtime_module,
        "build_model_runtime",
        lambda *_args, **_kwargs: SimpleNamespace(
            provider=object(), decider=object(), decider_spec="local"
        ),
    )

    def build_executor(*, live, **_kwargs):
        observed["executor_live"] = live
        return FakeExecutor()

    def build_capture(*_args, **_kwargs):
        return FakeCapture()

    def build_brain_factory(**kwargs):
        observed["brain_live"] = kwargs["live"]
        observed["permission_manager"] = kwargs["permission_manager"]
        return lambda: object()

    monkeypatch.setattr(execution_runtime, "build_executor", build_executor)
    monkeypatch.setattr(capture_runtime, "build_capture_runtime", build_capture)
    monkeypatch.setattr(brain_runtime, "build_brain_factory", build_brain_factory)

    host = build_host_runtime(SessionClock(), permission_mode="continuous")
    runner = CompanionBrainHost(host)
    runner._build_brain_factory()

    assert observed["executor_live"] is False
    assert observed["brain_live"] is False
    assert observed["permission_manager"] is host.permissions
    runner.close()


def test_companion_brain_host_shutdown_waits_for_resource_startup():
    build_started = threading.Event()
    release_build = threading.Event()
    close_started = threading.Event()
    close_finished = threading.Event()
    host = build_host_runtime(SessionClock(), permission_mode="preview")
    runner = CompanionBrainHost(host)

    def blocked_build():
        build_started.set()
        release_build.wait(2.0)
        return lambda: SimpleNamespace(
            run=lambda _text: _fake_result(_text, threading.Event())
        )

    runner._build_brain_factory_locked = blocked_build
    assert runner.submit("close-race", "启动后关闭")
    assert build_started.wait(2.0)

    def close_runner():
        close_started.set()
        runner.close()
        close_finished.set()

    closer = threading.Thread(target=close_runner, daemon=True)
    closer.start()
    assert close_started.wait(1.0)
    assert not close_finished.wait(0.05)
    release_build.set()
    assert close_finished.wait(3.0)
    closer.join(timeout=1.0)

    assert runner.session.closed
    assert not runner.busy



def test_companion_brain_host_seeds_resume_context_without_changing_voice_grounding():
    started = threading.Event()
    host = build_host_runtime(SessionClock(), permission_mode="preview")
    runner = CompanionBrainHost(host)

    class FakeBrain:
        def __init__(self):
            self.feedback = []
            self.transcript = []

        async def run(self, text):
            assert text == "核对当前工作窗口"
            started.set()
            return SimpleNamespace(status="done", summary="已重新检查", turns=1, commands=0)

    brain = FakeBrain()
    runner._brain_factory = lambda: brain
    checkpoint = "Resume checkpoint: inspect the current screen before continuing."

    assert runner.submit("resume-1", "核对当前工作窗口", initial_context=checkpoint)
    assert started.wait(2.0)
    deadline = time.monotonic() + 2.0
    while runner.busy and time.monotonic() < deadline:
        time.sleep(0.01)

    assert checkpoint in brain.feedback
    assert brain.transcript == []
    runner.close()


def test_companion_brain_host_routes_real_user_input_to_active_brain_and_closes_monitor():
    started = threading.Event()
    interrupted = threading.Event()
    observed = {}
    host = build_host_runtime(SessionClock(), permission_mode="preview")

    class FakeKillSwitch:
        pass

    class FakeMonitor:
        def __init__(self, killswitch, *, on_user_input, on_kill):
            observed["killswitch"] = killswitch
            self.on_user_input = on_user_input
            self.on_kill = on_kill
            self.error = None
            self.stopped = False

        def start(self):
            observed["started"] = True
            return self

        def idle_for(self):
            return 0.25

        def stop(self):
            self.stopped = True

    class FakeBrain:
        def __init__(self):
            self.killswitch = FakeKillSwitch()
            self.user_idle = None

        def interrupt(self, reason, keycode=None, at=None):
            observed["interrupt"] = (reason, keycode, at)
            interrupted.set()

        async def run(self, _text):
            started.set()
            await asyncio.Event().wait()

    brain = FakeBrain()
    runner = CompanionBrainHost(host, input_monitor_factory=FakeMonitor)
    runner._brain_factory = lambda: brain

    assert runner.submit("takeover-task", "检查当前屏幕")
    assert started.wait(2.0)
    monitor = runner.session.monitor
    assert monitor is not None and observed["started"]
    assert observed["killswitch"] is brain.killswitch
    assert brain.user_idle() == 0.25

    monitor.on_user_input("key_down", 65, 123.5)
    assert interrupted.wait(2.0)
    assert observed["interrupt"] == ("user key_down", 65, 123.5)

    runner.cancel()
    runner.close()
    assert monitor.stopped


def test_companion_brain_host_emits_kill_switch_event_and_interrupts_brain():
    started = threading.Event()
    interrupted = threading.Event()
    observed = {}
    events = []
    host = build_host_runtime(SessionClock(), permission_mode="preview")

    class FakeMonitor:
        def __init__(self, _killswitch, *, on_user_input, on_kill):
            self.on_kill = on_kill
            self.error = None

        def start(self):
            return self

        def idle_for(self):
            return float("inf")

        def stop(self):
            pass

    class FakeBrain:
        killswitch = object()

        def interrupt(self, reason, *_args):
            observed["reason"] = reason
            interrupted.set()

        async def run(self, _text):
            started.set()
            await asyncio.Event().wait()

    host.events.subscribe(events.append)
    runner = CompanionBrainHost(host, input_monitor_factory=FakeMonitor)
    runner._brain_factory = lambda: FakeBrain()
    assert runner.submit("kill-switch-task", "检查屏幕")
    assert started.wait(2.0)
    runner.session.monitor.on_kill()
    assert interrupted.wait(2.0)
    assert observed["reason"] == "kill switch: Esc pressed twice"
    assert any(
        event.type == "runtime.kill_switch"
        and event.data.get("reason") == "Esc pressed twice"
        for event in events
    )
    runner.cancel()
    runner.close()



def test_input_monitor_start_failure_does_not_break_safe_preview():
    completed = threading.Event()
    events = []
    host = build_host_runtime(SessionClock(), permission_mode="preview")

    class BrokenMonitorFactory:
        def __init__(self, *_args, **_kwargs):
            raise OSError("hook unavailable")

    class FakeBrain:
        killswitch = object()
        user_idle = None

        def interrupt(self, *_args):
            pass

        async def run(self, _text):
            completed.set()
            return SimpleNamespace(status="done", summary="只读预览完成", turns=1, commands=0)

    brain = FakeBrain()
    host.events.subscribe(events.append)
    runner = CompanionBrainHost(host, input_monitor_factory=BrokenMonitorFactory)
    runner._brain_factory = lambda: brain

    assert runner.submit("monitor-fallback", "描述当前屏幕")
    assert completed.wait(2.0)
    deadline = time.monotonic() + 2.0
    while runner.busy and time.monotonic() < deadline:
        time.sleep(0.01)

    status = next(event for event in events if event.type == "runtime.input_monitor")
    assert status.data == {"enabled": False, "error": "OSError"}
    assert any(
        event.type == "task.state" and event.data.get("task", {}).get("state") == "done"
        for event in events
    )
    runner.close()


def test_input_monitor_is_reused_for_successive_brain_tasks():
    completed = threading.Event()
    factory_calls = []
    host = build_host_runtime(SessionClock(), permission_mode="preview")

    class FakeMonitor:
        def __init__(self, killswitch, *, on_user_input, on_kill):
            self.on_user_input = on_user_input
            self.error = None

        def start(self):
            return self

        def idle_for(self):
            return 1.0

        def stop(self):
            pass

    def monitor_factory(*args, **kwargs):
        factory_calls.append(1)
        return FakeMonitor(*args, **kwargs)

    brains = []

    class FakeBrain:
        killswitch = object()

        def __init__(self):
            self.user_idle = None

        def interrupt(self, *_args):
            pass

        async def run(self, _text):
            completed.set()
            return SimpleNamespace(status="done", summary="", turns=1, commands=0)

    runner = CompanionBrainHost(host, input_monitor_factory=monitor_factory)

    def wait_idle():
        deadline = time.monotonic() + 2.0
        while runner.busy and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not runner.busy

    for task_id in ("first", "second"):
        completed.clear()
        brain = FakeBrain()
        brains.append(brain)
        runner._brain_factory = lambda brain=brain: brain
        assert runner.submit(task_id, "检查屏幕")
        assert completed.wait(2.0)
        wait_idle()
        assert brain.user_idle() == 1.0

    assert len(factory_calls) == 1
    runner.close()
