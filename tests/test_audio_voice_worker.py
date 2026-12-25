import asyncio
import io
import json
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from freefall.audio.voice_worker import _configure_utf8_stdio, run_worker


class _FakeSTT:
    name = "fake:test"
    key_missing = False

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        return ""


class VoiceWorkerTests(unittest.IsolatedAsyncioTestCase):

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
                yield b"\\x00" * 960, 16000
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


if __name__ == "__main__":
    unittest.main()
