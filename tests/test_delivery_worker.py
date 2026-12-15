from datetime import timedelta

from sqlalchemy import inspect, text

from voicebridge.delivery_worker import DeliveryWorker
from voicebridge.models import (
    DeliveryChannel,
    DeliveryState,
    NotificationChannelConsent,
    NotificationDelivery,
    Role,
    utc_now,
)
from voicebridge.store import Store


def make_delivery(store: Store) -> NotificationDelivery:
    now = utc_now()
    delivery = NotificationDelivery(
        tenant_id="school-1",
        recipient_id="teacher-1",
        recipient_role=Role.teacher,
        channel=DeliveryChannel.email,
        resource_id="task-1",
        template_key="task_assignment",
        idempotency_key="task-assigned:task-1:email",
        consent_scope="task-assignment-email",
        consent_recorded_at=now - timedelta(minutes=1),
        created_at=now,
        next_attempt_at=now,
    )
    store.save_notification_channel_consent(NotificationChannelConsent(
        tenant_id=delivery.tenant_id,
        recipient_id=delivery.recipient_id,
        recipient_role=delivery.recipient_role,
        channel=delivery.channel,
        enabled=True,
        consent_scope=delivery.consent_scope,
        consent_granted_at=delivery.consent_recorded_at,
    ))
    return store.enqueue_notification_delivery(delivery)


class FakeAdapter:
    enabled = True

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[str] = []

    def send(self, delivery: NotificationDelivery, *, idempotency_key: str) -> None:
        self.calls.append(idempotency_key)
        if self.fail:
            raise OSError("Simulated provider outage")


def test_disabled_worker_does_not_claim_or_consume_retries(tmp_path):
    store = Store(str(tmp_path / "worker-disabled.sqlite3"))
    queued = make_delivery(store)

    worker = DeliveryWorker(store)
    assert worker.run_once() == "disabled"
    from sqlalchemy import text
    with store.engine.connect() as db:
        row = db.execute(
            text("SELECT payload FROM notification_deliveries WHERE delivery_id = :id"),
            {"id": queued.delivery_id},
        ).mappings().one()
    unchanged = NotificationDelivery.model_validate_json(row["payload"])
    assert unchanged.state == DeliveryState.queued
    assert unchanged.attempt_count == 0


def test_worker_dispatches_using_idempotency_key_and_records_acceptance(tmp_path):
    store = Store(str(tmp_path / "worker-success.sqlite3"))
    queued = make_delivery(store)
    adapter = FakeAdapter()
    worker = DeliveryWorker(store, adapter)

    assert worker.run_once() == DeliveryState.delivered.value
    assert adapter.calls == [queued.idempotency_key]
    assert store.claim_notification_delivery(utc_now()) is None


def test_worker_records_retry_without_leaking_provider_error_text(tmp_path):
    store = Store(str(tmp_path / "worker-failure.sqlite3"))
    queued = make_delivery(store)
    adapter = FakeAdapter(fail=True)
    worker = DeliveryWorker(store, adapter)

    assert worker.run_once() == DeliveryState.retrying.value
    with store.engine.connect() as db:
        from sqlalchemy import text
        row = db.execute(
            text("SELECT payload FROM notification_deliveries WHERE delivery_id = :id"),
            {"id": queued.delivery_id},
        ).mappings().one()
    stored = NotificationDelivery.model_validate_json(row["payload"])
    assert stored.last_error == "Adapter failure (OSError)"
    assert "Simulated provider outage" not in (stored.last_error or "")


def test_delivery_metrics_are_scoped_by_tenant_and_teacher(tmp_path):
    store = Store(str(tmp_path / "delivery-metrics.sqlite3"))
    first = make_delivery(store)

    second_consent = NotificationChannelConsent(
        tenant_id="school-1", recipient_id="teacher-2", recipient_role=Role.teacher,
        channel=DeliveryChannel.email, enabled=True,
        consent_scope="task-assignment-email",
        consent_granted_at=first.consent_recorded_at,
    )
    store.save_notification_channel_consent(second_consent)
    second = first.model_copy(update={
        "delivery_id": "delivery-teacher-2", "recipient_id": "teacher-2",
        "idempotency_key": "task-assigned:task-2:email",
    })
    store.enqueue_notification_delivery(second)

    other_tenant_consent = NotificationChannelConsent(
        tenant_id="school-2", recipient_id="teacher-3", recipient_role=Role.teacher,
        channel=DeliveryChannel.email, enabled=True,
        consent_scope="task-assignment-email",
        consent_granted_at=first.consent_recorded_at,
    )
    store.save_notification_channel_consent(other_tenant_consent)
    third = first.model_copy(update={
        "delivery_id": "delivery-other-school", "tenant_id": "school-2",
        "recipient_id": "teacher-3", "idempotency_key": "task-assigned:task-3:email",
    })
    store.enqueue_notification_delivery(third)

    tenant_metrics = store.get_notification_delivery_metrics("school-1")
    teacher_metrics = store.get_notification_delivery_metrics(
        "school-1", recipient_id="teacher-1"
    )
    assert tenant_metrics["counts"]["queued"] == 2
    assert tenant_metrics["due_now"] == 2
    assert tenant_metrics["scope"] == "tenant"
    assert tenant_metrics["provider_connected"] is False
    assert teacher_metrics["counts"]["queued"] == 1
    assert teacher_metrics["scope"] == "recipient"


def test_schema_v6_delivery_rows_are_backfilled_into_indexed_scope_columns(tmp_path):
    database = tmp_path / "delivery-schema-v6.sqlite3"
    store = Store(str(database))
    delivery = make_delivery(store)
    with store.engine.begin() as db:
        db.execute(text("UPDATE notification_deliveries SET tenant_id = NULL, recipient_id = NULL, "
                        "recipient_role = NULL, updated_at = NULL WHERE delivery_id = :id"),
                   {"id": delivery.delivery_id})
        db.execute(text("UPDATE schema_meta SET version = 6 WHERE id = 1"))
    store.engine.dispose()

    migrated = Store(str(database))
    with migrated.engine.connect() as db:
        row = db.execute(text("SELECT tenant_id, recipient_id, recipient_role, updated_at "
                              "FROM notification_deliveries WHERE delivery_id = :id"),
                         {"id": delivery.delivery_id}).mappings().one()
        indexes = {item["name"] for item in inspect(db).get_indexes("notification_deliveries")}
    assert row["tenant_id"] == "school-1"
    assert row["recipient_id"] == "teacher-1"
    assert row["recipient_role"] == Role.teacher.value
    assert row["updated_at"] is not None
    assert "ix_notification_deliveries_scope" in indexes
    assert migrated.check_health()
