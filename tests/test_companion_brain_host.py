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
