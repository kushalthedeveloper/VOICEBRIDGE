from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.pool import StaticPool

from voicebridge.models import (AuditEvent, DeliveryState, InstructionPreview, NotificationChannelConsent, NotificationDelivery, NotificationPreferences, NotificationRecord, TaskRecord, new_id)


class Store:
    """Versioned SQL store supporting SQLite development and PostgreSQL deployments."""

    SCHEMA_VERSION = 7

    def __init__(self, database_path: str | None = None) -> None:
        configured_url = "" if database_path is not None else os.getenv("VOICEBRIDGE_DATABASE_URL", "").strip()
        if configured_url:
            url = configured_url
        else:
            configured = database_path or os.getenv("VOICEBRIDGE_DB", "voicebridge.sqlite3")
            if configured == ":memory:":
                url = "sqlite+pysqlite:///:memory:"
            elif "://" in configured:
                url = configured
            else:
                path = Path(configured).expanduser()
                path.parent.mkdir(parents=True, exist_ok=True)
                url = f"sqlite+pysqlite:///{path.resolve().as_posix()}"

        if url.startswith("postgres://"):
            url = "postgresql+psycopg://" + url[len("postgres://"):]
        elif url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://"):]

        engine_options: dict[str, Any] = {"pool_pre_ping": True}
        connect_args: dict[str, Any] = {}
        if url.startswith("sqlite"):
            connect_args = {"check_same_thread": False, "timeout": 15}
            engine_options["connect_args"] = connect_args
            if ":memory:" in url:
                engine_options["poolclass"] = StaticPool
        else:
            engine_options.update(pool_size=5, max_overflow=10, pool_recycle=1800)

        self.engine: Engine = create_engine(url, **engine_options)
        self.dialect = self.engine.dialect.name
        if self.dialect not in {"sqlite", "postgresql"}:
            raise ValueError("VOICEBRIDGE supports only SQLite and PostgreSQL databases.")
        self._lock = Lock()
        self._initialize()

    def _initialize(self) -> None:
        # SQLite journal mode is configured before opening the schema transaction.
        if self.dialect == "sqlite" and ":memory:" not in str(self.engine.url):
            with self.engine.connect() as connection:
                connection.exec_driver_sql("PRAGMA journal_mode = WAL")
                connection.exec_driver_sql("PRAGMA foreign_keys = ON")
                connection.commit()
        with self.engine.begin() as db:
            db.execute(text("""
                CREATE TABLE IF NOT EXISTS previews (
                    preview_id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL
                )
            """))
            db.execute(text("""
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    preview_id TEXT NOT NULL,
                    payload TEXT NOT NULL
                )
            """))
            db.execute(text("""
                CREATE TABLE IF NOT EXISTS audit (
                    event_id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL
                )
            """))
            db.execute(text("""
                CREATE TABLE IF NOT EXISTS device_pairings (
                    code_hash TEXT PRIMARY KEY,
                    created_by TEXT NOT NULL,
                    created_by_role TEXT NOT NULL DEFAULT 'principal',
                    expires_at TEXT NOT NULL,
                    claimed_at TEXT
                )
            """))
            db.execute(text("""
                CREATE TABLE IF NOT EXISTS devices (
                    device_id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL
                )
            """))
            db.execute(text("""
                CREATE TABLE IF NOT EXISTS device_credentials (
                    device_id TEXT PRIMARY KEY,
                    token_hash TEXT NOT NULL UNIQUE,
                    expires_at TEXT NOT NULL DEFAULT '1970-01-01T00:00:00+00:00',
                    revoked_at TEXT
                )
            """))
            db.execute(text("""
                CREATE TABLE IF NOT EXISTS notifications (
                    notification_id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    recipient_id TEXT NOT NULL,
                    recipient_role TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    read_at TEXT,
                    payload TEXT NOT NULL
                )
            """))
            db.execute(text("""
                CREATE TABLE IF NOT EXISTS notification_preferences (
                    tenant_id TEXT NOT NULL,
                    recipient_id TEXT NOT NULL,
                    recipient_role TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, recipient_id, recipient_role)
                )
            """))
            db.execute(text("""
                CREATE TABLE IF NOT EXISTS notification_channel_consents (
                    tenant_id TEXT NOT NULL,
                    recipient_id TEXT NOT NULL,
                    recipient_role TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, recipient_id, recipient_role, channel)
                )
            """))
            db.execute(text("""
                CREATE TABLE IF NOT EXISTS notification_deliveries (
                    delivery_id TEXT PRIMARY KEY,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    tenant_id TEXT,
                    recipient_id TEXT,
                    recipient_role TEXT,
                    state TEXT NOT NULL,
                    next_attempt_at TEXT NOT NULL,
                    lease_until TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT,
                    payload TEXT NOT NULL
                )
            """))
            delivery_columns = {column["name"] for column in inspect(db).get_columns("notification_deliveries")}
            for column_name in ("tenant_id", "recipient_id", "recipient_role", "updated_at"):
                if column_name not in delivery_columns:
                    db.execute(text(f"ALTER TABLE notification_deliveries ADD COLUMN {column_name} TEXT"))
            # Backfill indexed scope fields from the canonical JSON payload for existing rows.
            legacy_delivery_rows = db.execute(
                text("SELECT delivery_id, payload FROM notification_deliveries "
                     "WHERE tenant_id IS NULL OR recipient_id IS NULL OR recipient_role IS NULL OR updated_at IS NULL")
            ).mappings().all()
            for legacy_row in legacy_delivery_rows:
                legacy_delivery = NotificationDelivery.model_validate_json(legacy_row["payload"])
                db.execute(
                    text("UPDATE notification_deliveries SET tenant_id = :tenant, recipient_id = :recipient, "
                         "recipient_role = :role, updated_at = :updated WHERE delivery_id = :id"),
                    {"tenant": legacy_delivery.tenant_id, "recipient": legacy_delivery.recipient_id,
                     "role": legacy_delivery.recipient_role.value, "updated": legacy_delivery.updated_at.isoformat(),
                     "id": legacy_row["delivery_id"]},
                )
            db.execute(text("""
                CREATE INDEX IF NOT EXISTS ix_notification_deliveries_due
                ON notification_deliveries(state, next_attempt_at)
            """))
            db.execute(text("""
                CREATE INDEX IF NOT EXISTS ix_notification_deliveries_scope
                ON notification_deliveries(tenant_id, recipient_id, state)
            """))
            db.execute(text("""
                CREATE TABLE IF NOT EXISTS schema_meta (
                    id INTEGER PRIMARY KEY,
                    version INTEGER NOT NULL
                )
            """))

            # Additive, restart-safe migrations for databases created by older releases.
            inspector = inspect(db)
            pairing_columns = {column["name"] for column in inspector.get_columns("device_pairings")}
            if "created_by_role" not in pairing_columns:
                db.execute(text(
                    "ALTER TABLE device_pairings ADD COLUMN created_by_role "
                    "TEXT NOT NULL DEFAULT 'principal'"
                ))
            credential_columns = {
                column["name"] for column in inspector.get_columns("device_credentials")
            }
            if "expires_at" not in credential_columns:
                db.execute(text(
                    "ALTER TABLE device_credentials ADD COLUMN expires_at "
                    "TEXT NOT NULL DEFAULT '1970-01-01T00:00:00+00:00'"
                ))

            version_row = db.execute(
                text("SELECT version FROM schema_meta WHERE id = 1")
            ).first()
            if version_row is None:
                db.execute(
                    text("INSERT INTO schema_meta(id, version) VALUES (1, :version)"),
                    {"version": self.SCHEMA_VERSION},
                )
            elif version_row[0] < self.SCHEMA_VERSION:
                db.execute(
                    text("UPDATE schema_meta SET version = :version WHERE id = 1"),
                    {"version": self.SCHEMA_VERSION},
                )
            if self.dialect == "sqlite":
                db.execute(text(f"PRAGMA user_version = {self.SCHEMA_VERSION}"))

    def check_health(self) -> bool:
        try:
            with self.engine.connect() as db:
                db.execute(text("SELECT 1")).scalar_one()
                version = db.execute(
                    text("SELECT version FROM schema_meta WHERE id = 1")
                ).scalar_one()
            return version == self.SCHEMA_VERSION
        except Exception:
            return False

    @staticmethod
    def _payload(row: Any) -> str | None:
        return row["payload"] if row is not None else None

    def save_preview(self, preview: InstructionPreview) -> None:
        with self._lock, self.engine.begin() as db:
            db.execute(
                text("INSERT INTO previews(preview_id, payload) VALUES (:id, :payload)"),
                {"id": preview.preview_id, "payload": preview.model_dump_json()},
            )

    def get_preview(self, preview_id: str) -> InstructionPreview | None:
        with self.engine.connect() as db:
            row = db.execute(
                text("SELECT payload FROM previews WHERE preview_id = :id"), {"id": preview_id}
            ).mappings().first()
        payload = self._payload(row)
        return InstructionPreview.model_validate_json(payload) if payload else None

    def update_preview(self, preview: InstructionPreview) -> None:
        with self._lock, self.engine.begin() as db:
            db.execute(
                text("UPDATE previews SET payload = :payload WHERE preview_id = :id"),
                {"payload": preview.model_dump_json(), "id": preview.preview_id},
            )

    def add_tasks(self, tasks: list[TaskRecord]) -> None:
        if not tasks:
            return
        with self._lock, self.engine.begin() as db:
            db.execute(
                text("INSERT INTO tasks(task_id, preview_id, payload) "
                     "VALUES (:task_id, :preview_id, :payload)"),
                [
                    {"task_id": task.task_id, "preview_id": task.preview_id,
                     "payload": task.model_dump_json()}
                    for task in tasks
                ],
            )

    def get_task(self, task_id: str) -> TaskRecord | None:
        with self.engine.connect() as db:
            row = db.execute(
                text("SELECT payload FROM tasks WHERE task_id = :id"), {"id": task_id}
            ).mappings().first()
        payload = self._payload(row)
        return TaskRecord.model_validate_json(payload) if payload else None

    def update_task(self, task: TaskRecord) -> None:
        with self._lock, self.engine.begin() as db:
            db.execute(
                text("UPDATE tasks SET payload = :payload WHERE task_id = :id"),
                {"payload": task.model_dump_json(), "id": task.task_id},
            )

    def list_tasks(self, assignee: str | None = None) -> list[TaskRecord]:
        with self.engine.connect() as db:
            rows = db.execute(text("SELECT payload FROM tasks")).mappings().all()
        tasks = [TaskRecord.model_validate_json(row["payload"]) for row in rows]
        tasks.sort(key=lambda task: task.created_at, reverse=True)
        return [task for task in tasks if task.assignee == assignee] if assignee else tasks

    def add_audit(self, event: AuditEvent) -> None:
        with self._lock, self.engine.begin() as db:
            db.execute(
                text("INSERT INTO audit(event_id, payload) VALUES (:id, :payload)"),
                {"id": event.event_id, "payload": event.model_dump_json()},
            )

    def list_audit(self, limit: int = 100) -> list[AuditEvent]:
        with self.engine.connect() as db:
            rows = db.execute(
                text("SELECT payload FROM audit")
            ).mappings().all()
        events = [AuditEvent.model_validate_json(row["payload"]) for row in rows]
        events.sort(key=lambda event: event.created_at, reverse=True)
        return events[:limit]

    def get_notification_preferences(
        self, tenant_id: str, recipient_id: str, recipient_role: str
    ) -> NotificationPreferences:
        with self.engine.connect() as db:
            row = db.execute(
                text("SELECT payload FROM notification_preferences "
                     "WHERE tenant_id = :tenant AND recipient_id = :recipient "
                     "AND recipient_role = :role"),
                {"tenant": tenant_id, "recipient": recipient_id, "role": recipient_role},
            ).mappings().first()
        if row is None:
            return NotificationPreferences(
                tenant_id=tenant_id, recipient_id=recipient_id,
                recipient_role=recipient_role,
            )
        return NotificationPreferences.model_validate_json(row["payload"])

    def save_notification_preferences(self, preferences: NotificationPreferences) -> None:
        with self._lock, self.engine.begin() as db:
            db.execute(
                text("INSERT INTO notification_preferences "
                     "(tenant_id, recipient_id, recipient_role, payload) "
                     "VALUES (:tenant, :recipient, :role, :payload) "
                     "ON CONFLICT (tenant_id, recipient_id, recipient_role) "
                     "DO UPDATE SET payload = excluded.payload"),
                {"tenant": preferences.tenant_id, "recipient": preferences.recipient_id,
                 "role": preferences.recipient_role.value, "payload": preferences.model_dump_json()},
            )

    def add_notification(self, notification: NotificationRecord) -> None:
        with self._lock, self.engine.begin() as db:
            db.execute(
                text("INSERT INTO notifications "
                     "(notification_id, tenant_id, recipient_id, recipient_role, created_at, read_at, payload) "
                     "VALUES (:id, :tenant, :recipient, :role, :created, :read_at, :payload)"),
                {
                    "id": notification.notification_id,
                    "tenant": notification.tenant_id,
                    "recipient": notification.recipient_id,
                    "role": notification.recipient_role.value,
                    "created": notification.created_at.isoformat(),
                    "read_at": notification.read_at.isoformat() if notification.read_at else None,
                    "payload": notification.model_dump_json(),
                },
            )

    def list_notifications(
        self, tenant_id: str, recipient_id: str, recipient_role: str, limit: int = 100
    ) -> list[NotificationRecord]:
        with self.engine.connect() as db:
            rows = db.execute(
                text("SELECT payload FROM notifications "
                     "WHERE tenant_id = :tenant AND recipient_id = :recipient "
                     "AND recipient_role = :role ORDER BY created_at DESC LIMIT :limit"),
                {"tenant": tenant_id, "recipient": recipient_id,
                 "role": recipient_role, "limit": limit},
            ).mappings().all()
        return [NotificationRecord.model_validate_json(row["payload"]) for row in rows]

    def mark_notification_read(
        self, notification_id: str, tenant_id: str, recipient_id: str,
        recipient_role: str, read_at: str
    ) -> NotificationRecord | None:
        with self._lock, self.engine.begin() as db:
            row = db.execute(
                text("SELECT payload FROM notifications WHERE notification_id = :id "
                     "AND tenant_id = :tenant AND recipient_id = :recipient "
                     "AND recipient_role = :role"),
                {"id": notification_id, "tenant": tenant_id,
                 "recipient": recipient_id, "role": recipient_role},
            ).mappings().first()
            if row is None:
                return None
            notification = NotificationRecord.model_validate_json(row["payload"])
            if notification.read_at is None:
                notification.read_at = datetime.fromisoformat(read_at)
                db.execute(
                    text("UPDATE notifications SET read_at = :read_at, payload = :payload "
                         "WHERE notification_id = :id"),
                    {"read_at": read_at, "payload": notification.model_dump_json(),
                     "id": notification_id},
                )
            return notification

    def create_device_pairing(
        self, code_hash: str, created_by: str, created_by_role: str, expires_at: str
    ) -> None:
        with self._lock, self.engine.begin() as db:
            db.execute(
                text("INSERT INTO device_pairings"
                     "(code_hash, created_by, created_by_role, expires_at) "
                     "VALUES (:code_hash, :created_by, :role, :expires_at)"),
                {"code_hash": code_hash, "created_by": created_by,
                 "role": created_by_role, "expires_at": expires_at},
            )

    def claim_device_pairing(
        self, code_hash: str, device, token_hash: str, token_expires_at: str, now: str
    ) -> tuple[str, str] | None:
        # The conditional UPDATE is the single-use gate. The device and credential
        # inserts share the same transaction, so failures roll the claim back.
        with self._lock, self.engine.begin() as db:
            result = db.execute(
                text("UPDATE device_pairings SET claimed_at = :now "
                     "WHERE code_hash = :code_hash AND claimed_at IS NULL "
                     "AND expires_at > :now"),
                {"now": now, "code_hash": code_hash},
            )
            if result.rowcount != 1:
                return None
            row = db.execute(
                text("SELECT created_by, created_by_role FROM device_pairings "
                     "WHERE code_hash = :code_hash"),
                {"code_hash": code_hash},
            ).mappings().one()
            device.paired_by = row["created_by"]
            db.execute(
                text("INSERT INTO devices(device_id, payload) VALUES (:id, :payload)"),
                {"id": device.device_id, "payload": device.model_dump_json()},
            )
            db.execute(
                text("INSERT INTO device_credentials(device_id, token_hash, expires_at) "
                     "VALUES (:id, :token_hash, :expires_at)"),
                {"id": device.device_id, "token_hash": token_hash,
                 "expires_at": token_expires_at},
            )
            return row["created_by"], row["created_by_role"]

    def get_device_for_token(self, token_hash: str):
        from voicebridge.models import DeviceRecord

        with self.engine.connect() as db:
            row = db.execute(
                text("SELECT d.payload, c.revoked_at, c.expires_at FROM devices d "
                     "JOIN device_credentials c ON c.device_id = d.device_id "
                     "WHERE c.token_hash = :token_hash"),
                {"token_hash": token_hash},
            ).mappings().first()
        if row is None or row["revoked_at"] is not None:
            return None
        if row["expires_at"] <= datetime.now(timezone.utc).isoformat():
            return None
        return DeviceRecord.model_validate_json(row["payload"])

    def update_device(self, device) -> None:
        with self._lock, self.engine.begin() as db:
            db.execute(
                text("UPDATE devices SET payload = :payload WHERE device_id = :id"),
                {"payload": device.model_dump_json(), "id": device.device_id},
            )

    def list_devices(self):
        from voicebridge.models import DeviceRecord

        with self.engine.connect() as db:
            rows = db.execute(text("SELECT payload FROM devices")).mappings().all()
        devices = [DeviceRecord.model_validate_json(row["payload"]) for row in rows]
        devices.sort(key=lambda device: device.paired_at, reverse=True)
        return devices

    def get_device(self, device_id: str):
        from voicebridge.models import DeviceRecord

        with self.engine.connect() as db:
            row = db.execute(
                text("SELECT payload FROM devices WHERE device_id = :id"), {"id": device_id}
            ).mappings().first()
        payload = self._payload(row)
        return DeviceRecord.model_validate_json(payload) if payload else None

    def revoke_device(self, device_id: str, revoked_at: str) -> bool:
        with self._lock, self.engine.begin() as db:
            row = db.execute(
                text("SELECT device_id FROM devices WHERE device_id = :id"), {"id": device_id}
            ).first()
            if row is None:
                return False
            db.execute(
                text("UPDATE device_credentials SET revoked_at = :revoked_at "
                     "WHERE device_id = :id"),
                {"revoked_at": revoked_at, "id": device_id},
            )
            return True


    def get_notification_channel_consents(
        self, tenant_id: str, recipient_id: str, recipient_role: str
    ) -> list[NotificationChannelConsent]:
        with self.engine.connect() as db:
            rows = db.execute(
                text("SELECT payload FROM notification_channel_consents "
                     "WHERE tenant_id = :tenant AND recipient_id = :recipient "
                     "AND recipient_role = :role ORDER BY channel"),
                {"tenant": tenant_id, "recipient": recipient_id, "role": recipient_role},
            ).mappings().all()
        return [NotificationChannelConsent.model_validate_json(row["payload"]) for row in rows]

    def save_notification_channel_consent(
        self, consent: NotificationChannelConsent
    ) -> None:
        with self._lock, self.engine.begin() as db:
            db.execute(
                text("INSERT INTO notification_channel_consents "
                     "(tenant_id, recipient_id, recipient_role, channel, payload) "
                     "VALUES (:tenant, :recipient, :role, :channel, :payload) "
                     "ON CONFLICT (tenant_id, recipient_id, recipient_role, channel) "
                     "DO UPDATE SET payload = excluded.payload"),
                {"tenant": consent.tenant_id, "recipient": consent.recipient_id,
                 "role": consent.recipient_role.value, "channel": consent.channel.value,
                 "payload": consent.model_dump_json()},
            )

    def enqueue_notification_delivery(
        self, delivery: NotificationDelivery
    ) -> NotificationDelivery:
        if delivery.consent_recorded_at > delivery.created_at:
            raise ValueError("Delivery consent must be recorded before enqueueing.")
        with self._lock, self.engine.begin() as db:
            consent_row = db.execute(
                text("SELECT payload FROM notification_channel_consents "
                     "WHERE tenant_id = :tenant AND recipient_id = :recipient "
                     "AND recipient_role = :role AND channel = :channel"),
                {"tenant": delivery.tenant_id, "recipient": delivery.recipient_id,
                 "role": delivery.recipient_role.value, "channel": delivery.channel.value},
            ).mappings().first()
            if consent_row is None:
                raise PermissionError("No channel-specific consent is recorded.")
            consent = NotificationChannelConsent.model_validate_json(consent_row["payload"])
            if (not consent.enabled or consent.consent_scope != delivery.consent_scope
                    or consent.consent_granted_at is None
                    or consent.consent_granted_at != delivery.consent_recorded_at):
                raise PermissionError("Delivery does not match the recipient's current channel consent.")
            db.execute(
                text("INSERT INTO notification_deliveries "
                     "(delivery_id, idempotency_key, tenant_id, recipient_id, recipient_role, state, "
                     "next_attempt_at, lease_until, created_at, updated_at, payload) "
                     "VALUES (:id, :key, :tenant, :recipient, :role, :state, :next_attempt, :lease, "
                     ":created, :updated, :payload) ON CONFLICT (idempotency_key) DO NOTHING"),
                {
                    "id": delivery.delivery_id,
                    "key": delivery.idempotency_key,
                    "tenant": delivery.tenant_id,
                    "recipient": delivery.recipient_id,
                    "role": delivery.recipient_role.value,
                    "state": delivery.state.value,
                    "next_attempt": delivery.next_attempt_at.isoformat(),
                    "lease": delivery.lease_until.isoformat() if delivery.lease_until else None,
                    "created": delivery.created_at.isoformat(),
                    "updated": delivery.updated_at.isoformat(),
                    "payload": delivery.model_dump_json(),
                },
            )
            row = db.execute(
                text("SELECT payload FROM notification_deliveries WHERE idempotency_key = :key"),
                {"key": delivery.idempotency_key},
            ).mappings().one()
        return NotificationDelivery.model_validate_json(row["payload"])

    def get_notification_delivery_metrics(
        self, tenant_id: str, *, recipient_id: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Return indexed, privacy-safe delivery counts for one tenant or recipient."""
        current_text = (now or datetime.now(timezone.utc)).isoformat()
        filters = "tenant_id = :tenant"
        params: dict[str, Any] = {"tenant": tenant_id, "now": current_text}
        if recipient_id is not None:
            filters += " AND recipient_id = :recipient"
            params["recipient"] = recipient_id
        with self.engine.connect() as db:
            grouped = db.execute(
                text("SELECT state, COUNT(*) AS total FROM notification_deliveries "
                     f"WHERE {filters} GROUP BY state"),
                params,
            ).mappings().all()
            due_now = db.execute(
                text("SELECT COUNT(*) FROM notification_deliveries "
                     f"WHERE {filters} AND state IN ('queued', 'retrying') AND next_attempt_at <= :now"),
                params,
            ).scalar_one()
            last_updated = db.execute(
                text(f"SELECT MAX(updated_at) FROM notification_deliveries WHERE {filters}"),
                params,
            ).scalar_one()
        counts_by_state = {row["state"]: row["total"] for row in grouped}
        return {
            "counts": {state.value: counts_by_state.get(state.value, 0) for state in DeliveryState},
            "due_now": due_now,
            "last_updated_at": last_updated,
            "scope": "recipient" if recipient_id is not None else "tenant",
            "provider_connected": False,
        }

    def claim_notification_delivery(
        self, now: datetime, lease_seconds: int = 60
    ) -> NotificationDelivery | None:
        from datetime import timedelta

        if lease_seconds < 1 or lease_seconds > 900:
            raise ValueError("Delivery lease must be between 1 and 900 seconds.")
        now_text = now.isoformat()
        lease_until = (now + timedelta(seconds=lease_seconds)).isoformat()
        with self._lock, self.engine.begin() as db:
            exhausted = db.execute(
                text("SELECT delivery_id, payload FROM notification_deliveries "
                     "WHERE state = 'sending' AND lease_until <= :now"),
                {"now": now_text},
            ).mappings().all()
            for expired in exhausted:
                abandoned = NotificationDelivery.model_validate_json(expired["payload"])
                if abandoned.attempt_count >= abandoned.max_attempts:
                    abandoned.state = DeliveryState.failed
                    abandoned.lease_until = None
                    abandoned.lease_token = None
                    abandoned.last_error = "Worker lease expired after the final attempt."
                    abandoned.updated_at = now
                    db.execute(
                        text("UPDATE notification_deliveries SET state = 'failed', lease_until = NULL, updated_at = :updated, payload = :payload "
                             "WHERE delivery_id = :id AND payload = :old_payload"),
                        {"payload": abandoned.model_dump_json(), "updated": abandoned.updated_at.isoformat(),
                         "id": abandoned.delivery_id, "old_payload": expired["payload"]},
                    )
            candidates = db.execute(
                text("SELECT delivery_id, payload FROM notification_deliveries "
                     "WHERE ((state IN ('queued', 'retrying') AND next_attempt_at <= :now) "
                     "OR (state = 'sending' AND lease_until <= :now)) "
                     "ORDER BY next_attempt_at ASC, created_at ASC"),
                {"now": now_text},
            ).mappings().all()
            row = None
            for candidate in candidates:
                candidate_delivery = NotificationDelivery.model_validate_json(candidate["payload"])
                if (candidate_delivery.state != DeliveryState.sending
                        and candidate_delivery.attempt_count >= candidate_delivery.max_attempts):
                    continue
                consent_row = db.execute(
                    text("SELECT payload FROM notification_channel_consents "
                         "WHERE tenant_id = :tenant AND recipient_id = :recipient "
                         "AND recipient_role = :role AND channel = :channel"),
                    {"tenant": candidate_delivery.tenant_id,
                     "recipient": candidate_delivery.recipient_id,
                     "role": candidate_delivery.recipient_role.value,
                     "channel": candidate_delivery.channel.value},
                ).mappings().first()
                if consent_row is None:
                    consent_valid = False
                else:
                    current_consent = NotificationChannelConsent.model_validate_json(consent_row["payload"])
                    consent_valid = (
                        current_consent.enabled
                        and current_consent.consent_scope == candidate_delivery.consent_scope
                        and current_consent.consent_granted_at == candidate_delivery.consent_recorded_at
                    )
                if not consent_valid:
                    candidate_delivery.state = DeliveryState.cancelled
                    candidate_delivery.lease_until = None
                    candidate_delivery.lease_token = None
                    candidate_delivery.last_error = "Channel consent was withdrawn before dispatch."
                    candidate_delivery.updated_at = now
                    db.execute(
                        text("UPDATE notification_deliveries SET state = 'cancelled', lease_until = NULL, updated_at = :updated, payload = :payload "
                             "WHERE delivery_id = :id AND payload = :old_payload"),
                        {"payload": candidate_delivery.model_dump_json(),
                         "updated": candidate_delivery.updated_at.isoformat(),
                         "id": candidate_delivery.delivery_id, "old_payload": candidate["payload"]},
                    )
                    continue
                row = candidate
                break
            if row is None:
                return None
            delivery = NotificationDelivery.model_validate_json(row["payload"])
            delivery.state = DeliveryState.sending
            delivery.attempt_count += 1
            delivery.lease_until = datetime.fromisoformat(lease_until)
            delivery.lease_token = new_id()
            delivery.updated_at = now
            result = db.execute(
                text("UPDATE notification_deliveries SET state = :state, lease_until = :lease, updated_at = :updated, payload = :payload "
                     "WHERE delivery_id = :id AND payload = :old_payload AND "
                     "(((state IN ('queued', 'retrying')) AND next_attempt_at <= :now) "
                     "OR (state = 'sending' AND lease_until <= :now))"),
                {"state": delivery.state.value, "lease": lease_until,
                 "updated": delivery.updated_at.isoformat(),
                 "payload": delivery.model_dump_json(), "id": delivery.delivery_id,
                 "now": now_text, "old_payload": row["payload"]},
            )
            if result.rowcount != 1:
                return None
            return delivery

    def finish_notification_delivery(
        self, delivery_id: str, *, lease_token: str, success: bool, now: datetime, error: str | None = None
    ) -> NotificationDelivery | None:
        from datetime import timedelta

        with self._lock, self.engine.begin() as db:
            row = db.execute(
                text("SELECT payload FROM notification_deliveries WHERE delivery_id = :id"),
                {"id": delivery_id},
            ).mappings().first()
            if row is None:
                return None
            delivery = NotificationDelivery.model_validate_json(row["payload"])
            if (delivery.state != DeliveryState.sending or not lease_token
                    or delivery.lease_token != lease_token or delivery.lease_until is None
                    or now > delivery.lease_until):
                return None
            old_payload = row["payload"]
            delivery.updated_at = now
            delivery.lease_until = None
            delivery.lease_token = None
            if success:
                delivery.state = DeliveryState.delivered
                delivery.last_error = None
            else:
                delivery.last_error = (error or "Delivery attempt failed.")[:500]
                if delivery.attempt_count >= delivery.max_attempts:
                    delivery.state = DeliveryState.failed
                else:
                    delay = min(60 * (2 ** max(delivery.attempt_count - 1, 0)), 3600)
                    delivery.state = DeliveryState.retrying
                    delivery.next_attempt_at = now + timedelta(seconds=delay)
            result = db.execute(
                text("UPDATE notification_deliveries SET state = :state, next_attempt_at = :next_attempt, "
                     "lease_until = NULL, updated_at = :updated, payload = :payload WHERE delivery_id = :id AND state = 'sending' AND payload = :old_payload"),
                {"state": delivery.state.value, "next_attempt": delivery.next_attempt_at.isoformat(),
                 "updated": delivery.updated_at.isoformat(),
                 "payload": delivery.model_dump_json(), "id": delivery_id, "old_payload": old_payload},
            )
            return delivery if result.rowcount == 1 else None

