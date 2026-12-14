from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta

from voicebridge.models import Actor, AuditEvent, DeviceClaimInput, DeviceConnectionStatus, DeviceRecord, DeviceState, utc_now
from voicebridge.store import Store

ALLOWED_STATUS_CAPABILITIES = {
    "device.status.read", "battery.status.read", "printer.status.read", "network.status.read",
}


class DeviceGatewayError(Exception):
    pass


class DeviceCapabilityError(PermissionError):
    pass


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class DeviceGateway:
    HEARTBEAT_STALE_AFTER = timedelta(seconds=180)

    def __init__(self, store: Store) -> None:
        self.store = store

    def list_devices(self):
        now = utc_now()
        result = []
        for device in self.store.list_devices():
            if device.revoked_at is not None or device.last_seen_at is None:
                freshness = DeviceConnectionStatus.never_seen if device.last_seen_at is None else DeviceConnectionStatus.stale
            elif now - device.last_seen_at > self.HEARTBEAT_STALE_AFTER:
                freshness = DeviceConnectionStatus.stale
            else:
                freshness = DeviceConnectionStatus.fresh
            result.append(device.model_copy(update={"connection_status": freshness}))
        return result

    def issue_pairing_code(self, actor: Actor):
        code = secrets.token_urlsafe(32)
        expires_at = utc_now() + timedelta(minutes=5)
        self.store.create_device_pairing(_sha256(code), actor.actor_id, actor.role.value, expires_at.isoformat())
        self.store.add_audit(AuditEvent(
            actor_id=actor.actor_id, actor_role=actor.role,
            action="device.pairing_code_issued", resource_id="pending",
            details={"expires_at": expires_at.isoformat()},
        ))
        return code, expires_at

    def claim(self, body: DeviceClaimInput):
        unsupported = sorted(set(body.capabilities) - ALLOWED_STATUS_CAPABILITIES)
        if unsupported:
            raise DeviceGatewayError("Unsupported capability requested: " + ", ".join(unsupported))
        token = secrets.token_urlsafe(48)
        now = utc_now()
        token_expires_at = now + timedelta(days=90)
        device = DeviceRecord(
            name=body.name.strip(), platform=body.platform.strip().lower(),
            capabilities=sorted(set(body.capabilities)), paired_by="pending",
            paired_at=now,
        )
        pairing_owner = self.store.claim_device_pairing(
            _sha256(body.pairing_code), device, _sha256(token), token_expires_at.isoformat(), now.isoformat()
        )
        if pairing_owner is None:
            raise DeviceGatewayError("Pairing code is invalid, expired, or already used.")
        created_by, created_by_role = pairing_owner
        self.store.add_audit(AuditEvent(
            actor_id=created_by, actor_role=created_by_role,
            action="device.paired", resource_id=device.device_id,
            details={"platform": device.platform, "capabilities": device.capabilities},
        ))
        return device, token, token_expires_at

    def heartbeat(self, token: str, state: DeviceState, printer_status=None, battery_status=None):
        device = self.store.get_device_for_token(_sha256(token))
        if device is None:
            raise PermissionError("Device credential is invalid or revoked.")
        if battery_status is not None:
            if "battery.status.read" not in device.capabilities:
                raise DeviceCapabilityError("This device was not paired with battery.status.read capability.")
            device.battery_status = battery_status
        if printer_status is not None:
            if "printer.status.read" not in device.capabilities:
                raise DeviceCapabilityError("This device was not paired with printer.status.read capability.")
            device.printer_status = printer_status
        device.state = state
        device.last_seen_at = utc_now()
        self.store.update_device(device)
        return device

    def revoke(self, actor: Actor, device_id: str):
        device = self.store.get_device(device_id)
        if device is None:
            raise LookupError("Device not found.")
        if device.revoked_at is not None:
            return
        now = utc_now()
        device.revoked_at = now
        device.state = DeviceState.offline
        self.store.revoke_device(device_id, now.isoformat())
        self.store.update_device(device)
        self.store.add_audit(AuditEvent(
            actor_id=actor.actor_id, actor_role=actor.role,
            action="device.revoked", resource_id=device_id,
        ))
