"""Provider-independent notification dispatch worker.

The default adapter is deliberately disabled. No network client or provider
credentials are loaded by this module.
"""
from __future__ import annotations

from typing import Protocol

from voicebridge.models import NotificationDelivery, utc_now
from voicebridge.store import Store


class DeliveryAdapter(Protocol):
    """A configured adapter must deduplicate requests by idempotency_key."""

    enabled: bool

    def send(self, delivery: NotificationDelivery, *, idempotency_key: str) -> None:
        """Raise on provider rejection or transient failure."""


class DisabledDeliveryAdapter:
    enabled = False

    def send(self, delivery: NotificationDelivery, *, idempotency_key: str) -> None:
        raise RuntimeError("No external notification provider is configured.")


class DeliveryWorker:
    """Processes at most one consent-checked queue item per call."""

    def __init__(self, store: Store, adapter: DeliveryAdapter | None = None) -> None:
        self.store = store
        self.adapter = adapter or DisabledDeliveryAdapter()

    def run_once(self) -> str:
        # Do not claim work when no provider is configured: this preserves
        # queued records and avoids burning retry attempts.
        if not self.adapter.enabled:
            return "disabled"

        claimed_at = utc_now()
        delivery = self.store.claim_notification_delivery(claimed_at)
        if delivery is None:
            return "idle"
        if not delivery.lease_token:
            return "lease_lost"

        try:
            self.adapter.send(delivery, idempotency_key=delivery.idempotency_key)
        except Exception as exc:
            result = self.store.finish_notification_delivery(
                delivery.delivery_id,
                lease_token=delivery.lease_token,
                success=False,
                now=utc_now(),
                error=f"Adapter failure ({type(exc).__name__})",
            )
            return result.state.value if result else "lease_lost"

        result = self.store.finish_notification_delivery(
            delivery.delivery_id,
            lease_token=delivery.lease_token,
            success=True,
            now=utc_now(),
        )
        return result.state.value if result else "lease_lost"
