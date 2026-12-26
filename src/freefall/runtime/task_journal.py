"""Durable, privacy-minimal task journal for the desktop Companion.

Only user task titles and short result summaries are stored. Screen frames,
accessibility trees, raw model prompts and credentials are never journaled.
"""
from __future__ import annotations

import sqlite3
import time
import threading
from pathlib import Path
from typing import Any


class CompanionTaskJournal:
    """Persist task lifecycle metadata and expose interrupted tasks for review."""

    def __init__(self, path: str | Path) -> None:
        self._lock = threading.RLock()
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute(
            """
            CREATE TABLE IF NOT EXISTS companion_tasks (
                task_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                state TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                interrupt_reason TEXT NOT NULL DEFAULT '',
                turns INTEGER NOT NULL DEFAULT 0,
                commands INTEGER NOT NULL DEFAULT 0,
                permission_mode TEXT NOT NULL DEFAULT 'preview',
                created REAL NOT NULL,
                updated REAL NOT NULL
            )
            """
        )
        now = time.time()
        with self._lock, self.db:
            self.db.execute(
                """UPDATE companion_tasks
                   SET state='interrupted',
                       interrupt_reason=CASE WHEN interrupt_reason='' THEN 'worker_restarted' ELSE interrupt_reason END,
                       updated=?
                   WHERE state IN ('queued','planning','running')""",
                (now,),
            )

    def start(self, task_id: str, title: str, permission_mode: str = "preview") -> None:
        now = time.time()
        with self.db:
            self.db.execute(
                """INSERT INTO companion_tasks
                   (task_id,title,state,summary,interrupt_reason,turns,commands,permission_mode,created,updated)
                   VALUES (?,?, 'queued','', '',0,0,?,?,?)
                   ON CONFLICT(task_id) DO UPDATE SET
                     title=excluded.title,state='queued',summary='',interrupt_reason='',
                     turns=0,commands=0,permission_mode=excluded.permission_mode,updated=excluded.updated""",
                (task_id, title, permission_mode, now, now),
            )

    def update(self, task: dict[str, Any]) -> None:
        task_id = task.get("task_id")
        if not isinstance(task_id, str) or not task_id:
            return
        now = time.time()
        state = str(task.get("state") or "unknown")[:40]
        summary = str(task.get("summary") or "")[:1000]
        reason = str(task.get("interrupt_reason") or "")[:200]
        turns = task.get("turns", 0)
        commands = task.get("commands", 0)
        permission_mode = str(task.get("permission_mode") or "preview")[:40]
        with self.db:
            self.db.execute(
                """UPDATE companion_tasks
                   SET state=?, summary=CASE WHEN ?='' THEN summary ELSE ? END,
                       interrupt_reason=CASE WHEN ?='' THEN interrupt_reason ELSE ? END,
                       turns=MAX(turns,?), commands=MAX(commands,?),
                       permission_mode=?,updated=?
                   WHERE task_id=?""",
                (state, summary, summary, reason, reason, max(0, int(turns or 0)),
                 max(0, int(commands or 0)), permission_mode, now, task_id),
            )

    def prepare_resume(self, task_id: str) -> dict[str, Any] | None:
        """Move a recoverable task back to queued without discarding its checkpoint."""
        now = time.time()
        allowed = ("interrupted", "error", "timeout", "max_turns", "stuck", "unverified")
        with self._lock, self.db:
            row = self.db.execute(
                "SELECT * FROM companion_tasks WHERE task_id=?", (task_id,)
            ).fetchone()
            if row is None or row["state"] not in allowed:
                return None
            self.db.execute(
                "UPDATE companion_tasks SET state='queued',interrupt_reason='',updated=? WHERE task_id=?",
                (now, task_id),
            )
            updated = self.db.execute(
                "SELECT * FROM companion_tasks WHERE task_id=?", (task_id,)
            ).fetchone()
            return dict(updated) if updated else None

    def get(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self.db.execute(
                "SELECT * FROM companion_tasks WHERE task_id=?", (task_id,)
            ).fetchone()
            return dict(row) if row else None

    def recent(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.db.execute(
                "SELECT * FROM companion_tasks ORDER BY updated DESC LIMIT ?", (max(1, min(limit, 100)),)
            ).fetchall()
            return [dict(row) for row in rows]

    def recoverable(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.db.execute(
                """SELECT * FROM companion_tasks
                   WHERE state IN ('interrupted','error','timeout','max_turns','stuck','unverified')
                   ORDER BY updated DESC LIMIT ?""",
                (max(1, min(limit, 100)),),
            ).fetchall()
            return [dict(row) for row in rows]

    def close(self) -> None:
        with self._lock:
            self.db.close()
