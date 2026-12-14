from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Iterator

from voicebridge.models import AuditEvent, InstructionPreview, TaskRecord


class Store:
    """SQLite store for local development and single-tenant pilot deployments."""

    SCHEMA_VERSION = 2

    def __init__(self, database_path: str | None = None) -> None:
        configured = database_path or os.getenv("VOICEBRIDGE_DB", "voicebridge.sqlite3")
        self.database_path = configured
        self._lock = Lock()
        if configured != ":memory:":
            Path(configured).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database_path,
            check_same_thread=False,
            timeout=15.0,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 15000")
        return connection

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        """Commit or roll back a unit of work and always close its connection."""
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _has_column(db: sqlite3.Connection, table: str, column: str) -> bool:
        return any(row["name"] == column for row in db.execute(f"PRAGMA table_info({table})"))

    def _initialize(self) -> None:
        with self._db() as db:
            if self.database_path != ":memory:":
                db.execute("PRAGMA journal_mode = WAL")

            db.execute("""
                CREATE TABLE IF NOT EXISTS previews (
                    preview_id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    preview_id TEXT NOT NULL,
                    payload TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS audit (
                    event_id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS device_pairings (
                    code_hash TEXT PRIMARY KEY,
                    created_by TEXT NOT NULL,
                    created_by_role TEXT NOT NULL DEFAULT 'principal',
                    expires_at TEXT NOT NULL,
                    claimed_at TEXT
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS devices (
                    device_id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS device_credentials (
                    device_id TEXT PRIMARY KEY,
                    token_hash TEXT NOT NULL UNIQUE,
                    expires_at TEXT NOT NULL DEFAULT '1970-01-01T00:00:00+00:00',
                    revoked_at TEXT
                )
            """)

            # Version 2 adds fields that older development databases may lack.
            if not self._has_column(db, "device_pairings", "created_by_role"):
                db.execute(
                    "ALTER TABLE device_pairings ADD COLUMN created_by_role "
                    "TEXT NOT NULL DEFAULT 'principal'"
                )
            if not self._has_column(db, "device_credentials", "expires_at"):
                db.execute(
                    "ALTER TABLE device_credentials ADD COLUMN expires_at "
                    "TEXT NOT NULL DEFAULT '1970-01-01T00:00:00+00:00'"
                )

            db.execute(f"PRAGMA user_version = {self.SCHEMA_VERSION}")

    def check_health(self) -> bool:
        try:
            with self._db() as db:
                db.execute("SELECT 1").fetchone()
                version = db.execute("PRAGMA user_version").fetchone()[0]
            return version == self.SCHEMA_VERSION
        except sqlite3.Error:
            return False

    def save_preview(self, preview: InstructionPreview) -> None:
        with self._lock, self._db() as db:
            db.execute(
                "INSERT INTO previews(preview_id, payload) VALUES (?, ?)",
                (preview.preview_id, preview.model_dump_json()),
            )

    def get_preview(self, preview_id: str) -> InstructionPreview | None:
        with self._db() as db:
            row = db.execute(
                "SELECT payload FROM previews WHERE preview_id = ?", (preview_id,)
            ).fetchone()
        return InstructionPreview.model_validate_json(row["payload"]) if row else None

    def update_preview(self, preview: InstructionPreview) -> None:
        with self._lock, self._db() as db:
            db.execute(
                "UPDATE previews SET payload = ? WHERE preview_id = ?",
                (preview.model_dump_json(), preview.preview_id),
            )

    def add_tasks(self, tasks: list[TaskRecord]) -> None:
        with self._lock, self._db() as db:
            db.executemany(
                "INSERT INTO tasks(task_id, preview_id, payload) VALUES (?, ?, ?)",
                [(task.task_id, task.preview_id, task.model_dump_json()) for task in tasks],
            )

    def get_task(self, task_id: str) -> TaskRecord | None:
        with self._db() as db:
            row = db.execute(
                "SELECT payload FROM tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
        return TaskRecord.model_validate_json(row["payload"]) if row else None

    def update_task(self, task: TaskRecord) -> None:
        with self._lock, self._db() as db:
            db.execute(
                "UPDATE tasks SET payload = ? WHERE task_id = ?",
                (task.model_dump_json(), task.task_id),
            )

    def list_tasks(self, assignee: str | None = None) -> list[TaskRecord]:
        with self._db() as db:
            rows = db.execute("SELECT payload FROM tasks ORDER BY rowid DESC").fetchall()
        tasks = [TaskRecord.model_validate_json(row["payload"]) for row in rows]
        return [task for task in tasks if task.assignee == assignee] if assignee else tasks

    def add_audit(self, event: AuditEvent) -> None:
        with self._lock, self._db() as db:
            db.execute(
                "INSERT INTO audit(event_id, payload) VALUES (?, ?)",
                (event.event_id, event.model_dump_json()),
            )

    def list_audit(self, limit: int = 100) -> list[AuditEvent]:
        with self._db() as db:
            rows = db.execute(
                "SELECT payload FROM audit ORDER BY rowid DESC LIMIT ?", (limit,)
            ).fetchall()
        return [AuditEvent.model_validate_json(row["payload"]) for row in rows]

    def create_device_pairing(
        self, code_hash: str, created_by: str, created_by_role: str, expires_at: str
    ) -> None:
        with self._lock, self._db() as db:
            db.execute(
                "INSERT INTO device_pairings(code_hash, created_by, created_by_role, expires_at) "
                "VALUES (?, ?, ?, ?)",
                (code_hash, created_by, created_by_role, expires_at),
            )

    def claim_device_pairing(
        self, code_hash: str, device, token_hash: str, token_expires_at: str, now: str
    ) -> tuple[str, str] | None:
        with self._lock, self._db() as db:
            cursor = db.execute(
                "UPDATE device_pairings SET claimed_at = ? "
                "WHERE code_hash = ? AND claimed_at IS NULL AND expires_at > ?",
                (now, code_hash, now),
            )
            if cursor.rowcount != 1:
                return None
            row = db.execute(
                "SELECT created_by, created_by_role FROM device_pairings WHERE code_hash = ?",
                (code_hash,),
            ).fetchone()
            device.paired_by = row["created_by"]
            db.execute(
                "INSERT INTO devices(device_id, payload) VALUES (?, ?)",
                (device.device_id, device.model_dump_json()),
            )
            db.execute(
                "INSERT INTO device_credentials(device_id, token_hash, expires_at) "
                "VALUES (?, ?, ?)",
                (device.device_id, token_hash, token_expires_at),
            )
            return row["created_by"], row["created_by_role"]

    def get_device_for_token(self, token_hash: str):
        from voicebridge.models import DeviceRecord

        with self._db() as db:
            row = db.execute(
                "SELECT d.payload, c.revoked_at, c.expires_at FROM devices d "
                "JOIN device_credentials c ON c.device_id = d.device_id "
                "WHERE c.token_hash = ?",
                (token_hash,),
            ).fetchone()
        if (
            row is None
            or row["revoked_at"] is not None
            or row["expires_at"] <= datetime.now(timezone.utc).isoformat()
        ):
            return None
        return DeviceRecord.model_validate_json(row["payload"])

    def update_device(self, device) -> None:
        with self._lock, self._db() as db:
            db.execute(
                "UPDATE devices SET payload = ? WHERE device_id = ?",
                (device.model_dump_json(), device.device_id),
            )

    def list_devices(self):
        from voicebridge.models import DeviceRecord

        with self._db() as db:
            rows = db.execute("SELECT payload FROM devices ORDER BY rowid DESC").fetchall()
        return [DeviceRecord.model_validate_json(row["payload"]) for row in rows]

    def get_device(self, device_id: str):
        from voicebridge.models import DeviceRecord

        with self._db() as db:
            row = db.execute(
                "SELECT payload FROM devices WHERE device_id = ?", (device_id,)
            ).fetchone()
        return DeviceRecord.model_validate_json(row["payload"]) if row else None

    def revoke_device(self, device_id: str, revoked_at: str) -> bool:
        with self._lock, self._db() as db:
            row = db.execute(
                "SELECT device_id FROM devices WHERE device_id = ?", (device_id,)
            ).fetchone()
            if row is None:
                return False
            db.execute(
                "UPDATE device_credentials SET revoked_at = ? WHERE device_id = ?",
                (revoked_at, device_id),
            )
            return True
