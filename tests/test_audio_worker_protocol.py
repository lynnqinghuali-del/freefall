import json

import pytest

from freefall.audio.worker_protocol import (
    PROTOCOL_VERSION,
    ProtocolError,
    WorkerCommand,
    encode_event,
)


def test_start_command_round_trips_as_utf8_jsonl():
    command = WorkerCommand.parse(
        json.dumps({"version": PROTOCOL_VERSION, "request_id": "r-1", "command": "start",
                    "stt": "fake:你好小深", "language": "zh"}, ensure_ascii=False)
    )
    assert command == WorkerCommand("r-1", "start", "fake:你好小深", "zh")
    event = json.loads(encode_event("transcript", request_id=command.request_id,
                                    text="打开记事本", final=True))
    assert event == {"version": 1, "event": "transcript", "request_id": "r-1",
                     "text": "打开记事本", "final": True}


@pytest.mark.parametrize("value,reason", [
    ("{", "invalid_json"),
    ("[]", "message_must_be_object"),
    (json.dumps({"version": 99, "request_id": "x", "command": "stop"}), "unsupported_protocol_version"),
    (json.dumps({"version": 1, "request_id": "", "command": "stop"}), "invalid_request_id"),
    (json.dumps({"version": 1, "request_id": "x", "command": "start"}), "start_requires_stt_spec"),
    (json.dumps({"version": 1, "request_id": "x", "command": "shell"}), "invalid_command"),
    (json.dumps({"version": 1, "request_id": "x", "command": []}), "invalid_command"),
    (json.dumps({"version": True, "request_id": "x", "command": "stop"}), "unsupported_protocol_version"),
    (json.dumps({"version": 1, "request_id": "x", "command": "stop", "api_key": "secret"}), "unknown_field"),
    (json.dumps({"version": 1, "request_id": "x", "command": "stop", "debug": True}), "unknown_field"),
    (json.dumps({"version": 1, "request_id": "x", "command": "stop", "url": "https://example.invalid"}), "unknown_field"),
])
def test_rejects_malformed_or_unsafe_commands(value, reason):
    with pytest.raises(ProtocolError, match=reason):
        WorkerCommand.parse(value)


def test_rejects_oversized_message():
    with pytest.raises(ProtocolError, match="message_too_large"):
        WorkerCommand.parse(" " * (64 * 1024 + 1))


def test_rejects_unknown_event_and_oversized_transcript():
    with pytest.raises(ProtocolError, match="invalid_event"):
        encode_event("execute")
    with pytest.raises(ProtocolError, match="event_too_large"):
        encode_event("transcript", text="字" * (64 * 1024))


def test_llm_confirmed_intent_event_round_trips():
    event = json.loads(encode_event("intent", request_id="voice-1", text="打开浏览器", final=False))
    assert event == {
        "version": PROTOCOL_VERSION,
        "event": "intent",
        "request_id": "voice-1",
        "text": "打开浏览器",
        "final": False,
    }


def test_model_status_event_round_trips_without_credentials():
    event = json.loads(encode_event("models", request_id="voice-2",
                                  stt={"vendor": "parakeet", "model": "v3"},
                                  decider={"vendor": "local", "model": ""},
                                  planner={"vendor": "openai", "model": "gpt-test"}))
    assert event["event"] == "models"
    assert event["stt"]["vendor"] == "parakeet"
    assert event["decider"]["vendor"] == "local"
    assert event["planner"]["model"] == "gpt-test"