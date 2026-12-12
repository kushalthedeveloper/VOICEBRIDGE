from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from threading import Lock

from voicebridge.models import AuditEvent, InstructionPreview, TaskRecord


class Store:
    """Small SQLite store for a single-user local development instance."""

    def __init__(self, database_path: str | None = None) -> None:
        configured = database_path or os.getenv("VOICEBRIDGE_DB", "voicebridge.sqlite3")
        self.database_path = configured
        self._lock = Lock()
        if configured != ":memory:":
            Path(configured).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS previews (
                    preview_id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    preview_id TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit (
                    event_id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL
                );
            """)

    def save_preview(self, preview: InstructionPreview) -> None:
        with self._lock, self._connect() as db:
            db.execute(
                "INSERT INTO previews(preview_id, payload) VALUES (?, ?)",
                (preview.preview_id, preview.model_dump_json()),
            )

    def get_preview(self, preview_id: str) -> InstructionPreview | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT payload FROM previews WHERE preview_id = ?", (preview_id,)
            ).fetchone()
        return InstructionPreview.model_validate_json(row["payload"]) if row else None

    def update_preview(self, preview: InstructionPreview) -> None:
        with self._lock, self._connect() as db:
            db.execute(
                "UPDATE previews SET payload = ? WHERE preview_id = ?",
                (preview.model_dump_json(), preview.preview_id),
            )

    def add_tasks(self, tasks: list[TaskRecord]) -> None:
        with self._lock, self._connect() as db:
            db.executemany(
                "INSERT INTO tasks(task_id, preview_id, payload) VALUES (?, ?, ?)",
                [(t.task_id, t.preview_id, t.model_dump_json()) for t in tasks],
            )

    def get_task(self, task_id: str) -> TaskRecord | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT payload FROM tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
        return TaskRecord.model_validate_json(row["payload"]) if row else None

    def update_task(self, task: TaskRecord) -> None:
        with self._lock, self._connect() as db:
            db.execute(
                "UPDATE tasks SET payload = ? WHERE task_id = ?",
                (task.model_dump_json(), task.task_id),
            )

    def list_tasks(self, assignee: str | None = None) -> list[TaskRecord]:
        with self._connect() as db:
            rows = db.execute("SELECT payload FROM tasks ORDER BY rowid DESC").fetchall()
        tasks = [TaskRecord.model_validate_json(row["payload"]) for row in rows]
        return [t for t in tasks if t.assignee == assignee] if assignee else tasks

    def add_audit(self, event: AuditEvent) -> None:
        with self._lock, self._connect() as db:
            db.execute(
                "INSERT INTO audit(event_id, payload) VALUES (?, ?)",
                (event.event_id, event.model_dump_json()),
            )

    def list_audit(self, limit: int = 100) -> list[AuditEvent]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT payload FROM audit ORDER BY rowid DESC LIMIT ?", (limit,)
            ).fetchall()
        return [AuditEvent.model_validate_json(row["payload"]) for row in rows]
