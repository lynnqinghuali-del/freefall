import json

import pytest

from freefall.runtime.companion_protocol import (
    CompanionCommand,
    CompanionProtocolError,
    encode_event,
)


def test_parse_explicit_approval_and_shutdown_commands():
    command = CompanionCommand.parse(json.dumps({
        "version": 1,
        "command": "approval_response",
        "request_id": "approval-123",
        "approved": True,
    }))
    assert command.request_id == "approval-123"
    assert command.approved is True

    shutdown = CompanionCommand.parse('{"version":1,"command":"shutdown"}')
    assert shutdown.command == "shutdown"


@pytest.mark.parametrize("raw", [
    '{"command":"shutdown"}',
    '{"version":2,"command":"shutdown"}',
    '{"version":1,"command":"execute"}',
    '{"version":1,"command":"approval_response","request_id":"x","approved":"yes"}',
    '{"version":1,"command":"approval_response","request_id":"x","approved":true,"shell":"bad"}',
    '[]',
])
def test_rejects_invalid_or_unsafe_commands(raw):
    with pytest.raises(CompanionProtocolError):
        CompanionCommand.parse(raw)


def test_encode_event_is_versioned_bounded_and_utf8():
    line = encode_event(
        "approval.request",
        sequence=3,
        data={"request_id": "id-1", "summary": "确认操作"},
    )
    payload = json.loads(line)
    assert payload["version"] == 1
    assert payload["sequence"] == 3
    assert payload["data"]["summary"] == "确认操作"


def test_encode_event_rejects_unknown_event_and_oversize():
    with pytest.raises(CompanionProtocolError):
        encode_event("desktop.execute", sequence=1, data={})
    with pytest.raises(CompanionProtocolError):
        encode_event("brain.log", sequence=1, data={"message": "x" * 70000})



def test_parse_session_permission_mode_command():
    command = CompanionCommand.parse(json.dumps({
        "version": 1,
        "command": "set_permission_mode",
        "mode": "continuous",
        "scope": "session",
    }))
    assert command.mode == "continuous"
    assert command.scope == "session"


@pytest.mark.parametrize("raw", [
    '{"version":1,"command":"set_permission_mode","mode":"unrestricted","scope":"session"}',
    '{"version":1,"command":"set_permission_mode","mode":"continuous","scope":"permanent"}',
    '{"version":1,"command":"set_permission_mode","mode":"continuous","scope":"session","extra":true}',
])
def test_rejects_invalid_permission_mode_commands(raw):
    with pytest.raises(CompanionProtocolError):
        CompanionCommand.parse(raw)


def test_parse_revoke_and_task_lifecycle_commands():
    revoke = CompanionCommand.parse('{"version":1,"command":"revoke_permissions"}')
    start = CompanionCommand.parse(json.dumps({
        "version": 1, "command": "task_start", "task_id": "t-1", "title": "task",
    }))
    complete = CompanionCommand.parse('{"version":1,"command":"task_complete","task_id":"t-1"}')
    assert revoke.command == "revoke_permissions"
    assert (start.task_id, start.title) == ("t-1", "task")
    assert complete.task_id == "t-1"


@pytest.mark.parametrize("raw", [
    '{"version":1,"command":"task_start","task_id":"","title":"task"}',
    '{"version":1,"command":"task_start","task_id":"t-1","title":""}',
    '{"version":1,"command":"task_complete","task_id":"t-1","title":"unexpected"}',
])
def test_rejects_invalid_task_lifecycle_commands(raw):
    with pytest.raises(CompanionProtocolError):
        CompanionCommand.parse(raw)



def test_parse_guarded_task_resume_command():
    resume = CompanionCommand.parse('{"version":1,"command":"task_resume","task_id":"recover-1"}')
    assert resume.command == "task_resume"
    assert resume.task_id == "recover-1"

    with pytest.raises(CompanionProtocolError):
        CompanionCommand.parse('{"version":1,"command":"task_resume","task_id":"recover-1","title":"unexpected"}')
