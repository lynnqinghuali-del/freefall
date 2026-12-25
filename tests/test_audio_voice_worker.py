import asyncio
import io
import json
import queue
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from freefall.audio.voice_worker import _configure_utf8_stdio, _startup_error, run_worker


class _FakeSTT:
    name = "fake:test"
    key_missing = False

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        return ""


class VoiceWorkerTests(unittest.IsolatedAsyncioTestCase):

    def test_startup_errors_have_stable_non_sensitive_categories(self):
        self.assertEqual(
            _startup_error(RuntimeError("speech_to_text_key_missing"))[0],
            "stt_key_missing",
        )
        self.assertEqual(
            _startup_error(ModuleNotFoundError("sounddevice"))[0],
            "voice_dependency_missing",
        )
        self.assertEqual(
            _startup_error(ValueError("invalid model"))[0],
            "voice_model_config_invalid",
        )
        self.assertEqual(
            _startup_error(TimeoutError("provider url and token"))[0],
            "voice_model_timeout",
        )

    def test_stdio_is_configured_for_utf8_ipc(self):
        calls = []

        class FakeStream:
            def reconfigure(self, **kwargs):
                calls.append(kwargs)

        with patch("freefall.audio.voice_worker.sys.stdin", FakeStream()), patch(
            "freefall.audio.voice_worker.sys.stdout", FakeStream()
        ):
            _configure_utf8_stdio()

        self.assertEqual(calls, [
            {"encoding": "utf-8", "errors": "replace"},
            {"encoding": "utf-8", "errors": "replace"},
        ])

    async def test_shutdown_does_not_open_microphone(self):
        opened = False

        async def source():
            nonlocal opened
            opened = True
            await asyncio.Event().wait()
            yield b"", 16000

        commands = io.StringIO(json.dumps({
            "version": 1, "request_id": "bye", "command": "shutdown"
        }) + "\n")
        output = io.StringIO()
        await asyncio.wait_for(
            run_worker(
                commands,
                output,
                source_factory=source,
                stt_factory=lambda spec, cfg: _FakeSTT(),
                config_loader=lambda spec, language: SimpleNamespace(decider="local", provider="openai:gpt-test", api_key=lambda vendor: None),
            ),
            timeout=2,
        )
        self.assertFalse(opened)
        events = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual([event["event"] for event in events], ["ready", "state", "stopped"])
        self.assertEqual(events[1]["state"], "disabled")

    async def test_start_then_stop_closes_source_and_reports_lifecycle(self):
        opened = asyncio.Event()
        closed = asyncio.Event()

        async def source():
            opened.set()
            try:
                yield b"\x00" * 960, 16000
                await asyncio.Event().wait()
            finally:
                closed.set()

        commands = io.StringIO(
            json.dumps({
                "version": 1, "request_id": "start-1", "command": "start",
                "stt": "fake:test", "language": "zh",
            }) + "\n" +
            json.dumps({"version": 1, "request_id": "stop-1", "command": "stop"}) + "\n" +
            json.dumps({"version": 1, "request_id": "bye", "command": "shutdown"}) + "\n"
        )
        output = io.StringIO()
        await asyncio.wait_for(
            run_worker(
                commands,
                output,
                source_factory=source,
                stt_factory=lambda spec, cfg: _FakeSTT(),
                config_loader=lambda spec, language: SimpleNamespace(decider="local", provider="openai:gpt-test", api_key=lambda vendor: None),
            ),
            timeout=3,
        )
        self.assertTrue(opened.is_set())
        self.assertTrue(closed.is_set())
        events = [json.loads(line) for line in output.getvalue().splitlines()]
        states = [event.get("state") for event in events if event["event"] == "state"]
        self.assertIn("starting", states)
        self.assertIn("listening", states)
        model_events = [event for event in events if event["event"] == "models"]
        self.assertEqual(len(model_events), 1)
        self.assertEqual(model_events[0]["stt"]["vendor"], "fake")
        self.assertEqual(model_events[0]["decider"]["vendor"], "local")
        self.assertEqual(model_events[0]["planner"]["vendor"], "openai")
        self.assertGreaterEqual(states.count("disabled"), 2)
        self.assertTrue(any(event["event"] == "stopped" and event.get("request_id") == "stop-1"
                            for event in events))

    async def test_invalid_command_is_reported_without_crashing_worker(self):
        commands = io.StringIO(
            "{not json}\n" +
            json.dumps({"version": 1, "request_id": "bye", "command": "shutdown"}) + "\n"
        )
        output = io.StringIO()
        await asyncio.wait_for(run_worker(commands, output), timeout=2)
        events = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(events[1]["event"], "error")
        self.assertEqual(events[1]["code"], "invalid_json")
        self.assertEqual(events[-1]["event"], "stopped")


    async def test_start_can_restart_after_microphone_failure_without_restarting_process(self):
        commands = queue.Queue()
        output = io.StringIO()
        opened = asyncio.Event()
        closed = asyncio.Event()
        source_calls = 0

        class QueueReader:
            def readline(self):
                return commands.get()

        async def source():
            nonlocal source_calls
            source_calls += 1
            if source_calls == 1:
                raise OSError("microphone unavailable")
            opened.set()
            try:
                yield b"\x00" * 960, 16000
                await asyncio.Event().wait()
            finally:
                closed.set()

        cfg = SimpleNamespace(
            decider="local",
            provider="openai:gpt-test",
            api_key=lambda vendor: None,
        )
        task = asyncio.create_task(run_worker(
            QueueReader(),
            output,
            source_factory=source,
            stt_factory=lambda spec, config: _FakeSTT(),
            config_loader=lambda spec, language: cfg,
        ))

        start = lambda request_id: json.dumps({
            "version": 1, "request_id": request_id, "command": "start",
            "stt": "fake:test", "language": "zh",
        }) + "\n"
        commands.put(start("first"))
        for _ in range(100):
            events = [json.loads(line) for line in output.getvalue().splitlines()]
            if any(e.get("code") == "microphone_init_failed" for e in events):
                break
            await asyncio.sleep(0.01)
        else:
            self.fail("first start did not report microphone failure")

        # Rust's retry path explicitly sends stop before start to reset
        # the previous failed voice task while keeping the stdio process alive.
        commands.put(json.dumps({
            "version": 1, "request_id": "retry-stop", "command": "stop",
        }) + "\n")
        commands.put(start("second"))
        await asyncio.wait_for(opened.wait(), timeout=2)
        for _ in range(100):
            events = [json.loads(line) for line in output.getvalue().splitlines()]
            if any(e.get("event") == "state" and e.get("state") == "listening" for e in events):
                break
            await asyncio.sleep(0.01)
        else:
            self.fail("second start did not enter listening state")

        commands.put(json.dumps({
            "version": 1, "request_id": "shutdown", "command": "shutdown",
        }) + "\\n")
        await asyncio.wait_for(task, timeout=2)
        self.assertTrue(closed.is_set())
        events = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(source_calls, 2)
        self.assertTrue(any(e.get("event") == "error" and e.get("request_id") == "first" for e in events))
        self.assertTrue(any(e.get("event") == "stopped" and e.get("request_id") == "retry-stop" for e in events))
        self.assertTrue(any(e.get("event") == "state" and e.get("state") == "listening" for e in events))


    async def test_models_event_reports_when_decider_falls_back_to_local(self):
        commands = io.StringIO(
            json.dumps({
                "version": 1, "request_id": "fallback", "command": "start",
                "stt": "fake:test", "language": "zh",
            }) + "\\n" +
            json.dumps({"version": 1, "request_id": "bye", "command": "shutdown"}) + "\\n"
        )
        output = io.StringIO()

        async def source():
            await asyncio.Event().wait()
            yield b"\\x00" * 960, 16000

        cfg = SimpleNamespace(
            decider="openai:gpt-test",
            provider="openai:gpt-main",
            api_key=lambda vendor: None,
        )
        with patch("freefall.cli._key_vendor", return_value="openai"), patch(
            "freefall.decide.get_decider", return_value=object()
        ):
            await asyncio.wait_for(
                run_worker(
                    commands,
                    output,
                    source_factory=source,
                    stt_factory=lambda spec, config: _FakeSTT(),
                    config_loader=lambda spec, language: cfg,
                ),
                timeout=2,
            )
        events = [json.loads(line) for line in output.getvalue().splitlines()]
        models = next(event for event in events if event["event"] == "models")
        self.assertTrue(models["decider_fallback"])
        self.assertEqual(models["decider_fallback_reason"], "missing_api_key")
        self.assertEqual(models["decider"], {"vendor": "local", "model": ""})


if __name__ == "__main__":
    unittest.main()
