"""Versioned JSONL wire contract for the XiaoShen Companion voice worker.

This module is deliberately transport-only: importing it never imports
sounddevice, opens a microphone, or starts a speech model.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

PROTOCOL_VERSION = 1
MAX_LINE_BYTES = 64 * 1024
COMMANDS = {"start", "stop", "shutdown"}


class ProtocolError(ValueError):
    """A malformed or unsupported worker message."""


@dataclass(frozen=True)
class WorkerCommand:
    request_id: str
    command: str
    stt: str | None = None
    language: str = "zh"

    @classmethod
    def parse(cls, line: str | bytes) -> "WorkerCommand":
        raw = line.encode("utf-8") if isinstance(line, str) else line
        if len(raw) > MAX_LINE_BYTES:
            raise ProtocolError("message_too_large")
        try:
            value: Any = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ProtocolError("invalid_json") from exc
        if not isinstance(value, dict):
            raise ProtocolError("message_must_be_object")
        if type(value.get("version")) is not int or value.get("version") != PROTOCOL_VERSION:
            raise ProtocolError("unsupported_protocol_version")
        request_id = value.get("request_id")
        if not isinstance(request_id, str) or not request_id or len(request_id) > 128:
            raise ProtocolError("invalid_request_id")
        command = value.get("command")
        if not isinstance(command, str) or command not in COMMANDS:
            raise ProtocolError("invalid_command")
        stt = value.get("stt")
        language = value.get("language", "zh")
        if command == "start" and (not isinstance(stt, str) or not stt or len(stt) > 256):
            raise ProtocolError("start_requires_stt_spec")
        if stt is not None and (not isinstance(stt, str) or len(stt) > 256):
            raise ProtocolError("invalid_stt_spec")
        if not isinstance(language, str) or len(language) > 16:
            raise ProtocolError("invalid_language")
        # The UI protocol is intentionally allowlisted. Credentials,
        # arbitrary URLs, shell commands, file paths and unknown future fields
        # must never cross this process boundary implicitly.
        allowed = {"version", "request_id", "command", "stt", "language"}
        if set(value) - allowed:
            raise ProtocolError("unknown_field")
        return cls(request_id, command, stt, language)


def encode_event(event: str, *, request_id: str | None = None, **fields: Any) -> str:
    if event not in {"ready", "state", "models", "transcript", "intent", "error", "stopped"}:
        raise ProtocolError("invalid_event")
    payload = {"version": PROTOCOL_VERSION, "event": event, **fields}
    if request_id is not None:
        payload["request_id"] = request_id
    try:
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise ProtocolError("event_not_json_serializable") from exc
    if len(encoded.encode("utf-8")) > MAX_LINE_BYTES:
        raise ProtocolError("event_too_large")
    return encoded + "\n"
