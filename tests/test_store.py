import sqlite3

from sqlalchemy import text
from datetime import datetime, timedelta, timezone

from voicebridge.models import (DeliveryChannel, DeliveryState, NotificationChannelConsent, NotificationDelivery, Role)

from voicebridge.store import Store


def test_store_initializes_versioned_schema_and_closes_connections(tmp_path):
    database = tmp_path / "voicebridge.sqlite3"
    store = Store(str(database))

    assert store.check_health() is True
    with sqlite3.connect(database) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == Store.SCHEMA_VERSION
        assert db.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"


def test_store_upgrades_legacy_device_tables(tmp_path):
    database = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(database) as db:
        db.execute("""
            CREATE TABLE device_pairings (
                code_hash TEXT PRIMARY KEY,
                created_by TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                claimed_at TEXT
            )
        """)
        db.execute("""
            CREATE TABLE device_credentials (
                device_id TEXT PRIMARY KEY,
                token_hash TEXT NOT NULL UNIQUE,
                revoked_at TEXT
            )
        """)

    store = Store(str(database))

    with sqlite3.connect(database) as db:
        pairing_columns = {
            row[1] for row in db.execute("PRAGMA table_info(device_pairings)")
        }
        credential_columns = {
            row[1] for row in db.execute("PRAGMA table_info(device_credentials)")
        }
        assert "created_by_role" in pairing_columns
        assert "expires_at" in credential_columns
        assert db.execute("PRAGMA user_version").fetchone()[0] == Store.SCHEMA_VERSION

    assert store.check_health() is True


def test_store_initialization_is_idempotent(tmp_path):
    database = tmp_path / "repeat.sqlite3"
    first = Store(str(database))
    second = Store(str(database))

    assert first.check_health() is True
    assert second.check_health() is True



def _grant_consent(store, delivery):
    store.save_notification_channel_consent(NotificationChannelConsent(
        tenant_id=delivery.tenant_id,
        recipient_id=delivery.recipient_id,
        recipient_role=delivery.recipient_role,
        channel=delivery.channel,
        enabled=True,
        consent_scope=delivery.consent_scope,
        consent_granted_at=delivery.consent_recorded_at,
    ))


def test_notification_delivery_queue_requires_prior_consent_and_is_idempotent(tmp_path):
    store = Store(str(tmp_path / "delivery.sqlite3"))
    now = datetime.now(timezone.utc)
    delivery = NotificationDelivery(
        tenant_id="school-1",
        recipient_id="teacher-1",
        recipient_role=Role.teacher,
        channel=DeliveryChannel.email,
        idempotency_key="task-assigned:task-1:email",
        consent_scope="task-assignment-email",
        consent_recorded_at=now - timedelta(minutes=1),
        created_at=now,
        next_attempt_at=now,
    )
    _grant_consent(store, delivery)
    stored = store.enqueue_notification_delivery(delivery)
    duplicate = store.enqueue_notification_delivery(delivery.model_copy(update={
        "delivery_id": "different-id",
    }))
    assert duplicate.delivery_id == stored.delivery_id
    assert duplicate.state == DeliveryState.queued

    invalid = delivery.model_copy(update={
        "idempotency_key": "future-consent",
        "consent_recorded_at": now + timedelta(seconds=1),
    })
    try:
        store.enqueue_notification_delivery(invalid)
        assert False, "Future consent must not authorize an earlier queue entry."
    except ValueError:
        pass


def test_notification_delivery_queue_claim_retry_and_terminal_failure(tmp_path):
    store = Store(str(tmp_path / "delivery-retry.sqlite3"))
    now = datetime.now(timezone.utc)
    delivery = NotificationDelivery(
        tenant_id="school-1",
        recipient_id="teacher-1",
        recipient_role=Role.teacher,
        channel=DeliveryChannel.sms,
        idempotency_key="task-assigned:task-2:sms",
        consent_scope="task-assignment-sms",
        consent_recorded_at=now - timedelta(minutes=1),
        created_at=now,
        next_attempt_at=now,
        max_attempts=2,
    )
    _grant_consent(store, delivery)
    store.enqueue_notification_delivery(delivery)

    first_claim = store.claim_notification_delivery(now, lease_seconds=30)
    assert first_claim is not None
    assert first_claim.state == DeliveryState.sending
    assert first_claim.attempt_count == 1
    assert store.claim_notification_delivery(now, lease_seconds=30) is None

    retry = store.finish_notification_delivery(
        first_claim.delivery_id, lease_token=first_claim.lease_token, success=False, now=now, error="Temporary provider error"
    )
    assert retry is not None
    assert retry.state == DeliveryState.retrying
    assert retry.next_attempt_at == now + timedelta(seconds=60)
    assert retry.last_error == "Temporary provider error"

    second_claim = store.claim_notification_delivery(
        retry.next_attempt_at, lease_seconds=30
    )
    assert second_claim is not None
    assert second_claim.attempt_count == 2
    failed = store.finish_notification_delivery(
        second_claim.delivery_id, lease_token=second_claim.lease_token, success=False,
        now=retry.next_attempt_at, error="Provider unavailable"
    )
    assert failed is not None
    assert failed.state == DeliveryState.failed
    assert store.claim_notification_delivery(
        retry.next_attempt_at + timedelta(days=1)
    ) is None


def test_notification_delivery_expired_lease_can_be_reclaimed(tmp_path):
    store = Store(str(tmp_path / "delivery-lease.sqlite3"))
    now = datetime.now(timezone.utc)
    delivery = NotificationDelivery(
        tenant_id="school-1",
        recipient_id="teacher-2",
        recipient_role=Role.teacher,
        channel=DeliveryChannel.push,
        idempotency_key="task-assigned:task-3:push",
        consent_scope="task-assignment-push",
        consent_recorded_at=now - timedelta(minutes=1),
        created_at=now,
        next_attempt_at=now,
    )
    _grant_consent(store, delivery)
    store.enqueue_notification_delivery(delivery)
    first = store.claim_notification_delivery(now, lease_seconds=10)
    assert first is not None
    reclaimed = store.claim_notification_delivery(now + timedelta(seconds=11), lease_seconds=10)
    assert reclaimed is not None
    assert reclaimed.delivery_id == first.delivery_id
    assert reclaimed.attempt_count == 2
    assert store.finish_notification_delivery(
        first.delivery_id, lease_token=first.lease_token, success=True,
        now=now + timedelta(seconds=12)
    ) is None  # An expired worker cannot finish a newer worker's lease.



def test_final_expired_delivery_lease_becomes_failed(tmp_path):
    store = Store(str(tmp_path / "delivery-final-lease.sqlite3"))
    now = datetime.now(timezone.utc)
    delivery = NotificationDelivery(
        tenant_id="school-1",
        recipient_id="teacher-3",
        recipient_role=Role.teacher,
        channel=DeliveryChannel.email,
        idempotency_key="task-assigned:task-4:email",
        consent_scope="task-assignment-email",
        consent_recorded_at=now - timedelta(minutes=1),
        created_at=now,
        next_attempt_at=now,
        max_attempts=1,
    )
    _grant_consent(store, delivery)
    store.enqueue_notification_delivery(delivery)
    claim = store.claim_notification_delivery(now, lease_seconds=5)
    assert claim is not None
    assert store.claim_notification_delivery(now + timedelta(seconds=6)) is None
    with store.engine.connect() as db:
        row = db.execute(
            text("SELECT payload FROM notification_deliveries WHERE delivery_id = :id"),
            {"id": claim.delivery_id},
        ).mappings().one()
    final = NotificationDelivery.model_validate_json(row["payload"])
    assert final.state == DeliveryState.failed
    assert final.lease_token is None



def test_notification_delivery_requires_matching_current_channel_consent(tmp_path):
    store = Store(str(tmp_path / "delivery-consent.sqlite3"))
    now = datetime.now(timezone.utc)
    delivery = NotificationDelivery(
        tenant_id="school-1",
        recipient_id="teacher-4",
        recipient_role=Role.teacher,
        channel=DeliveryChannel.whatsapp,
        idempotency_key="task-assigned:task-5:whatsapp",
        consent_scope="task-assignment-whatsapp",
        consent_recorded_at=now - timedelta(minutes=1),
        created_at=now,
        next_attempt_at=now,
    )
    try:
        store.enqueue_notification_delivery(delivery)
        assert False, "No channel consent must block queue insertion."
    except PermissionError:
        pass

    _grant_consent(store, delivery)
    store.enqueue_notification_delivery(delivery)
    revoked = NotificationChannelConsent(
        tenant_id=delivery.tenant_id,
        recipient_id=delivery.recipient_id,
        recipient_role=delivery.recipient_role,
        channel=delivery.channel,
        enabled=False,
        consent_scope=delivery.consent_scope,
        consent_granted_at=None,
    )
    store.save_notification_channel_consent(revoked)
    assert store.claim_notification_delivery(now + timedelta(seconds=1)) is None
    with store.engine.connect() as db:
        queued_row = db.execute(
            text("SELECT payload FROM notification_deliveries WHERE delivery_id = :id"),
            {"id": delivery.delivery_id},
        ).mappings().one()
    cancelled = NotificationDelivery.model_validate_json(queued_row["payload"])
    assert cancelled.state == DeliveryState.cancelled

    another = delivery.model_copy(update={
        "delivery_id": "new-after-revocation",
        "idempotency_key": "task-assigned:task-6:whatsapp",
        "created_at": now + timedelta(seconds=1),
        "consent_recorded_at": now - timedelta(minutes=1),
    })
    try:
        store.enqueue_notification_delivery(another)
        assert False, "Revoked channel consent must block new queue insertion."
    except PermissionError:
        pass
