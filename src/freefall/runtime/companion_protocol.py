"""Versioned JSONL protocol shared by the Python runtime host and Companion.

This is transport-only. It has no desktop-control or model imports.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

PROTOCOL_VERSION = 1
MAX_MESSAGE_BYTES = 64 * 1024
COMMANDS = {
    "approval_response", "set_permission_mode", "revoke_permissions",
    "task_start", "task_complete", "task_interrupt", "task_resume", "snapshot", "shutdown",
}


class CompanionProtocolError(ValueError):
    pass


@dataclass(frozen=True)
class CompanionCommand:
    command: str
    request_id: str | None = None
    approved: bool | None = None
    mode: str | None = None
    scope: str | None = None
    task_id: str | None = None
    title: str | None = None

    @classmethod
    def parse(cls, raw: str | bytes) -> "CompanionCommand":
        encoded = raw.encode("utf-8") if isinstance(raw, str) else raw
        if len(encoded) > MAX_MESSAGE_BYTES:
            raise CompanionProtocolError("message_too_large")
        try:
            value: Any = json.loads(encoded)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CompanionProtocolError("invalid_json") from exc
        if not isinstance(value, dict):
            raise CompanionProtocolError("message_must_be_object")
        if type(value.get("version")) is not int or value["version"] != PROTOCOL_VERSION:
            raise CompanionProtocolError("unsupported_protocol_version")
        command = value.get("command")
        if not isinstance(command, str) or command not in COMMANDS:
            raise CompanionProtocolError("invalid_command")
        if command == "shutdown":
            if set(value) != {"version", "command"}:
                raise CompanionProtocolError("unknown_field")
            return cls(command=command)
        if command == "set_permission_mode":
            mode, scope = value.get("mode"), value.get("scope")
            if not isinstance(mode, str) or mode not in {"preview", "per_action", "continuous"}:
                raise CompanionProtocolError("invalid_permission_mode")
            if scope != "session":
                raise CompanionProtocolError("invalid_permission_scope")
            if set(value) != {"version", "command", "mode", "scope"}:
                raise CompanionProtocolError("unknown_field")
            return cls(command=command, mode=mode, scope=scope)
        if command == "revoke_permissions" or command == "snapshot":
            if set(value) != {"version", "command"}:
                raise CompanionProtocolError("unknown_field")
            return cls(command=command)
        if command in {"task_start", "task_complete", "task_interrupt", "task_resume"}:
            task_id = value.get("task_id")
            expected = (
                {"version", "command", "task_id", "title"}
                if command == "task_start"
                else {"version", "command", "task_id"}
            )
            if set(value) != expected:
                raise CompanionProtocolError("unknown_field")
            if not isinstance(task_id, str) or not task_id or len(task_id) > 128:
                raise CompanionProtocolError("invalid_task_id")
            title = value.get("title")
            if command == "task_start" and (not isinstance(title, str) or not title.strip() or len(title) > 512):
                raise CompanionProtocolError("invalid_task_title")
            return cls(command=command, task_id=task_id, title=title)
        request_id, approved = value.get("request_id"), value.get("approved")
        if not isinstance(request_id, str) or not request_id or len(request_id) > 128:
            raise CompanionProtocolError("invalid_request_id")
        if type(approved) is not bool:
            raise CompanionProtocolError("invalid_approval_value")
        if set(value) != {"version", "command", "request_id", "approved"}:
            raise CompanionProtocolError("unknown_field")
        return cls(command=command, request_id=request_id, approved=approved)


def encode_event(event: str, *, sequence: int, data: dict[str, Any]) -> str:
    if not isinstance(event, str) or event not in {
        "session.closing", "session.closed", "brain.log", "approval.request",
        "approval.expired", "permission.changed", "runtime.ready", "runtime.snapshot",
        "runtime.closed", "runtime.error", "runtime.stop_requested", "task.state",
        "approval.resolved",
    }:
        raise CompanionProtocolError("invalid_event")
    if type(sequence) is not int or sequence < 1:
        raise CompanionProtocolError("invalid_sequence")
    payload = {
        "version": PROTOCOL_VERSION,
        "event": event,
        "sequence": sequence,
        "data": data,
    }
    try:
        line = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise CompanionProtocolError("event_not_json_serializable") from exc
    if len(line.encode("utf-8")) > MAX_MESSAGE_BYTES:
        raise CompanionProtocolError("message_too_large")
    return line + "\n"
