from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from uuid import uuid4

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return str(uuid4())


class Role(str, Enum):
    principal = "principal"
    teacher = "teacher"
    admin = "admin"


class TaskStatus(str, Enum):
    pending = "pending"
    in_progress = "in_progress"
    completed = "completed"
    blocked = "blocked"


class Actor(BaseModel):
    actor_id: str = Field(min_length=1, max_length=120)
    role: Role
    tenant_id: str | None = Field(default=None, max_length=120)


class InstructionInput(BaseModel):
    text: str = Field(min_length=3, max_length=4000)


class ProposedTask(BaseModel):
    task_id: str = Field(default_factory=new_id)
    title: str
    description: str
    assignee: str | None = None
    due_date_text: str | None = None
    requires_external_action: bool = False


class ClarificationResolution(BaseModel):
    answers: dict[str, str] = Field(min_length=1)
    assignee: str | None = Field(default=None, max_length=120)
    due_date_text: str | None = Field(default=None, max_length=120)


class InstructionPreview(BaseModel):
    preview_id: str = Field(default_factory=new_id)
    original_text: str
    tasks: list[ProposedTask]
    clarification_needed: list[str] = Field(default_factory=list)
    created_by: str
    created_at: datetime = Field(default_factory=utc_now)
    approved: bool = False
    resolution_answers: dict[str, str] = Field(default_factory=dict)


class TaskStatusUpdate(BaseModel):
    status: TaskStatus


class TaskRecord(BaseModel):
    task_id: str
    preview_id: str
    title: str
    description: str
    assignee: str | None = None
    due_date_text: str | None = None
    status: TaskStatus = TaskStatus.pending
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class AuditEvent(BaseModel):
    event_id: str = Field(default_factory=new_id)
    actor_id: str
    actor_role: Role
    action: str
    resource_id: str
    details: dict = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)


class NotificationPreferences(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=120)
    recipient_id: str = Field(min_length=1, max_length=120)
    recipient_role: Role
    task_assigned_in_app: bool = True
    updated_at: datetime = Field(default_factory=utc_now)


class NotificationRecord(BaseModel):
    notification_id: str = Field(default_factory=new_id)
    tenant_id: str = Field(min_length=1, max_length=120)
    recipient_id: str = Field(min_length=1, max_length=120)
    recipient_role: Role
    category: str = Field(min_length=1, max_length=60)
    title: str = Field(min_length=1, max_length=160)
    message: str = Field(min_length=1, max_length=500)
    resource_id: str = Field(min_length=1, max_length=120)
    delivery_status: str = "in_app_available"
    created_at: datetime = Field(default_factory=utc_now)
    read_at: datetime | None = None


class DeliveryChannel(str, Enum):
    email = "email"
    sms = "sms"
    whatsapp = "whatsapp"
    push = "push"


class DeliveryState(str, Enum):
    queued = "queued"
    sending = "sending"
    retrying = "retrying"
    delivered = "delivered"
    failed = "failed"
    cancelled = "cancelled"


class NotificationChannelConsent(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=120)
    recipient_id: str = Field(min_length=1, max_length=120)
    recipient_role: Role
    channel: DeliveryChannel
    enabled: bool = False
    consent_scope: str = Field(min_length=1, max_length=120)
    consent_granted_at: datetime | None = None
    updated_at: datetime = Field(default_factory=utc_now)


class NotificationDelivery(BaseModel):
    delivery_id: str = Field(default_factory=new_id)
    tenant_id: str = Field(min_length=1, max_length=120)
    recipient_id: str = Field(min_length=1, max_length=120)
    recipient_role: Role
    channel: DeliveryChannel
    resource_id: str | None = Field(default=None, max_length=160)
    template_key: str = Field(default="task_assignment", min_length=1, max_length=80)
    state: DeliveryState = DeliveryState.queued
    attempt_count: int = Field(default=0, ge=0, le=20)
    max_attempts: int = Field(default=5, ge=1, le=20)
    next_attempt_at: datetime = Field(default_factory=utc_now)
    lease_until: datetime | None = None
    lease_token: str | None = Field(default=None, max_length=120)
    last_error: str | None = Field(default=None, max_length=500)
    idempotency_key: str = Field(min_length=1, max_length=160)
    consent_scope: str = Field(min_length=1, max_length=120)
    consent_recorded_at: datetime
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class DeviceState(str, Enum):
    online = "online"
    idle = "idle"
    offline = "offline"


class DeviceConnectionStatus(str, Enum):
    fresh = "fresh"
    stale = "stale"
    never_seen = "never_seen"


class BatteryStatus(BaseModel):
    level_percent: int = Field(ge=0, le=100)
    is_charging: bool


class PrinterStatus(BaseModel):
    printer_name: str = Field(min_length=1, max_length=120)
    status: str = Field(default="unknown", max_length=80)
    jobs_waiting: int = Field(default=0, ge=0, le=10000)
    is_default: bool = False


class DeviceRecord(BaseModel):
    device_id: str = Field(default_factory=new_id)
    name: str = Field(min_length=1, max_length=100)
    platform: str = Field(min_length=1, max_length=40)
    capabilities: list[str] = Field(default_factory=list, max_length=10)
    state: DeviceState = DeviceState.idle
    paired_by: str
    paired_at: datetime = Field(default_factory=utc_now)
    last_seen_at: datetime | None = None
    connection_status: DeviceConnectionStatus = DeviceConnectionStatus.never_seen
    printer_status: list[PrinterStatus] = Field(default_factory=list, max_length=20)
    battery_status: BatteryStatus | None = None
    revoked_at: datetime | None = None


class DeviceClaimInput(BaseModel):
    pairing_code: str = Field(min_length=20, max_length=200)
    name: str = Field(min_length=1, max_length=100)
    platform: str = Field(min_length=1, max_length=40)
    capabilities: list[str] = Field(default_factory=list, max_length=10)


class DeviceHeartbeatInput(BaseModel):
    state: DeviceState = DeviceState.online
    printer_status: list[PrinterStatus] | None = Field(default=None, max_length=20)
    battery_status: BatteryStatus | None = None


class PairingCodeResponse(BaseModel):
    pairing_code: str
    expires_at: datetime
