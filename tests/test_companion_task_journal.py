from __future__ import annotations

from freefall.runtime.task_journal import CompanionTaskJournal


def test_task_journal_persists_interrupted_tasks_and_result_metadata(tmp_path):
    path = tmp_path / "companion" / "tasks.sqlite3"
    journal = CompanionTaskJournal(path)
    journal.start("task-1", "检查当前屏幕", "preview")
    journal.update({
        "task_id": "task-1",
        "state": "planning",
        "permission_mode": "preview",
    })
    journal.update({
        "task_id": "task-1",
        "state": "interrupted",
        "summary": "已检查窗口列表，尚未完成内容核对。",
        "interrupt_reason": "user_stop",
        "turns": 3,
        "commands": 2,
    })
    journal.close()

    reopened = CompanionTaskJournal(path)
    record = reopened.get("task-1")
    assert record is not None
    assert record["state"] == "interrupted"
    assert record["summary"] == "已检查窗口列表，尚未完成内容核对。"
    assert record["interrupt_reason"] == "user_stop"
    assert record["turns"] == 3
    assert record["commands"] == 2
    assert [item["task_id"] for item in reopened.recoverable()] == ["task-1"]
    reopened.close()


def test_task_journal_marks_unclean_running_task_interrupted_on_restart(tmp_path):
    path = tmp_path / "tasks.sqlite3"
    first = CompanionTaskJournal(path)
    first.start("task-crash", "读取文档", "preview")
    first.update({"task_id": "task-crash", "state": "planning"})
    first.db.close()

    second = CompanionTaskJournal(path)
    record = second.get("task-crash")
    assert record is not None
    assert record["state"] == "interrupted"
    assert record["interrupt_reason"] == "worker_restarted"
    assert second.recoverable()[0]["task_id"] == "task-crash"
    second.close()


def test_task_journal_does_not_offer_completed_task_for_recovery(tmp_path):
    journal = CompanionTaskJournal(tmp_path / "tasks.sqlite3")
    journal.start("task-done", "描述屏幕", "preview")
    journal.update({"task_id": "task-done", "state": "done", "summary": "已完成"})
    assert journal.recoverable() == []
    assert journal.recent()[0]["state"] == "done"
    journal.close()
