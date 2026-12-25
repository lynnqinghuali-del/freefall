from types import SimpleNamespace

from freefall.config import Config
from freefall.clock import SessionClock
from freefall.runtime import capture, execution


def test_build_capture_runtime_wires_config_and_does_not_start(monkeypatch):
    display = SimpleNamespace(display_id=1, width_pt=1920, height_pt=1080, scale=1.0)
    backend = SimpleNamespace(name="fake-capture")
    ring = object()
    calls = {}
    lost = lambda: None

    class FakeCapturer:
        def __init__(self, got_backend, got_display, got_clock, got_ring, **kwargs):
            calls["args"] = (got_backend, got_display, got_clock, got_ring)
            calls["kwargs"] = kwargs
            self.started = False
            self.stopped = False

        def start(self):
            self.started = True

        def stop(self):
            self.stopped = True

    def pick(index):
        calls["display_index"] = index
        return display

    monkeypatch.setattr(capture, "pick_display", pick)
    monkeypatch.setattr(capture, "make_backend", lambda name, excluded: backend)
    monkeypatch.setattr(capture, "FrameRing", lambda size: ring)
    monkeypatch.setattr(capture, "Capturer", FakeCapturer)
    monkeypatch.setattr(capture, "ChangeGate", lambda threshold, heartbeat: (threshold, heartbeat))

    cfg = Config()
    clock = SessionClock()
    runtime = capture.build_capture_runtime(
        cfg, display_index=2, capture_backend="mss", clock=clock, on_capture_lost=lost
    )

    assert calls["display_index"] == 2
    assert calls["args"] == (backend, display, clock, ring)
    assert calls["kwargs"]["fps"] == cfg.fps
    assert calls["kwargs"]["max_edge"] == cfg.max_edge
    assert calls["kwargs"]["jpeg_quality"] == cfg.jpeg_quality
    assert calls["kwargs"]["on_capture_lost"] is lost
    assert runtime.capturer.started is False

    runtime.start()
    runtime.close()
    assert runtime.capturer.started is True
    assert runtime.capturer.stopped is True


def test_build_executor_uses_live_mode_and_shared_killswitch(monkeypatch):
    backend = object()
    clock = SessionClock()
    killswitch = object()
    seen = {}
    class FakeExecutor:
        def __init__(self, got_backend, got_clock, got_killswitch, live=False):
            seen["args"] = (got_backend, got_clock, got_killswitch, live)

    def make_backend(live):
        seen["live"] = live
        return backend

    monkeypatch.setattr(execution, "make_input_backend", make_backend)
    monkeypatch.setattr(execution, "Executor", FakeExecutor)

    result = execution.build_executor(live=True, clock=clock, killswitch=killswitch)

    assert isinstance(result, FakeExecutor)
    assert seen["live"] is True
    assert seen["args"] == (backend, clock, killswitch, True)
