from __future__ import annotations

import os
from ipaddress import ip_address
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware

from voicebridge.models import (
    Actor, AuditEvent, ClarificationResolution, DeviceClaimInput, DeviceHeartbeatInput,
    InstructionInput, PairingCodeResponse, Role, NotificationPreferences,
    NotificationChannelConsent, DeliveryChannel, TaskStatus, TaskStatusUpdate, utc_now,
)
from voicebridge.store import Store
from voicebridge.workflows import WorkflowError, WorkflowService
from voicebridge.device_gateway import DeviceCapabilityError, DeviceGateway, DeviceGatewayError
from voicebridge.auth import OIDCAuthError, authenticate_oidc

app = FastAPI(
    title="VOICEBRIDGE API",
    version="0.1.0",
    description="Permission-based school workflow foundation. Development identity headers are not production authentication.",
)
store = Store()
service = WorkflowService(store)
devices = DeviceGateway(store)

# Explicit origin allowlist for a separately hosted dashboard. Never use "*" here.
_cors_origins = [
    origin.strip().rstrip("/")
    for origin in os.getenv("VOICEBRIDGE_CORS_ORIGINS", "").split(",")
    if origin.strip()
]
if _cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Actor-Id", "X-Actor-Role"],
        max_age=600,
    )


def current_actor(
    authorization: Annotated[str | None, Header()] = None,
    actor_id: Annotated[str | None, Header(alias="X-Actor-Id")] = None,
    actor_role: Annotated[Role | None, Header(alias="X-Actor-Role")] = None,
) -> Actor:
    auth_mode = os.getenv("VOICEBRIDGE_AUTH_MODE", "development").lower()
    environment = os.getenv("VOICEBRIDGE_ENV", "development").lower()

    if auth_mode == "oidc":
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="A valid bearer token is required.")
        try:
            return authenticate_oidc(authorization[7:].strip())
        except OIDCAuthError as exc:
            raise HTTPException(status_code=401, detail="Bearer token validation failed.") from exc

    if auth_mode != "development" or environment == "production":
        raise HTTPException(status_code=503, detail="A production OIDC authentication configuration is required.")
    if not actor_id or not actor_id.strip() or actor_role is None:
        raise HTTPException(status_code=401, detail="Development actor headers are required.")
    return Actor(
        actor_id=actor_id.strip(),
        role=actor_role,
        tenant_id=os.getenv("VOICEBRIDGE_TENANT_ID", "local-development"),
    )


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "voicebridge-api"}


@app.get("/ready")
def readiness() -> dict[str, str]:
    if not store.check_health():
        raise HTTPException(status_code=503, detail="Database is not ready.")
    return {"status": "ready", "service": "voicebridge-api", "database": "ok"}


@app.post("/v1/instructions/preview")
def preview_instruction(
    body: InstructionInput,
    actor: Annotated[Actor, Depends(current_actor)],
):
    try:
        return service.preview(actor, body.text)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@app.post("/v1/instructions/{preview_id}/resolve")
def resolve_instruction(
    preview_id: str,
    body: ClarificationResolution,
    actor: Annotated[Actor, Depends(current_actor)],
):
    try:
        return service.resolve(
            actor, preview_id, body.answers, body.assignee, body.due_date_text
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except WorkflowError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/v1/instructions/{preview_id}/approve")
def approve_instruction(
    preview_id: str,
    actor: Annotated[Actor, Depends(current_actor)],
):
    try:
        return {"tasks": service.approve(actor, preview_id)}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except WorkflowError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/v1/tasks")
def list_tasks(
    actor: Annotated[Actor, Depends(current_actor)],
    assignee: str | None = Query(default=None),
):
    if actor.role == Role.teacher:
        if assignee is not None and assignee != actor.actor_id:
            raise HTTPException(status_code=403, detail="Teachers may view only their own tasks.")
        assignee = actor.actor_id
    return {"tasks": store.list_tasks(assignee=assignee)}


@app.post("/v1/tasks/{task_id}/complete")
def complete_task(
    task_id: str,
    actor: Annotated[Actor, Depends(current_actor)],
):
    try:
        return service.complete_task(actor, task_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.put("/v1/tasks/{task_id}/status")
def update_task_status(
    task_id: str,
    body: TaskStatusUpdate,
    actor: Annotated[Actor, Depends(current_actor)],
):
    try:
        return {"task": service.update_task_status(actor, task_id, body.status)}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except WorkflowError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/v1/notification-preferences")
def get_notification_preferences(actor: Annotated[Actor, Depends(current_actor)]):
    if actor.role not in (Role.teacher, Role.principal, Role.admin):
        raise HTTPException(status_code=403, detail="This role cannot manage notification preferences.")
    if not actor.tenant_id:
        raise HTTPException(status_code=403, detail="A tenant identity is required.")
    return {"preferences": store.get_notification_preferences(
        actor.tenant_id, actor.actor_id, actor.role.value
    )}


@app.put("/v1/notification-preferences")
def update_notification_preferences(
    body: NotificationPreferences,
    actor: Annotated[Actor, Depends(current_actor)],
):
    if actor.role not in (Role.teacher, Role.principal, Role.admin):
        raise HTTPException(status_code=403, detail="This role cannot manage notification preferences.")
    if not actor.tenant_id:
        raise HTTPException(status_code=403, detail="A tenant identity is required.")
    if (body.tenant_id != actor.tenant_id or body.recipient_id != actor.actor_id
            or body.recipient_role != actor.role):
        raise HTTPException(status_code=403, detail="Preferences may only be changed for your own account.")
    body.updated_at = utc_now()
    store.save_notification_preferences(body)
    store.add_audit(AuditEvent(
        actor_id=actor.actor_id, actor_role=actor.role,
        action="notification.preferences_updated", resource_id=actor.actor_id,
        details={"task_assigned_in_app": body.task_assigned_in_app},
    ))
    return {"preferences": body}


_DELIVERY_CONSENT_SCOPES = {
    DeliveryChannel.email: "task-assignment-email",
    DeliveryChannel.sms: "task-assignment-sms",
    DeliveryChannel.whatsapp: "task-assignment-whatsapp",
    DeliveryChannel.push: "task-assignment-push",
}


@app.get("/v1/notification-channel-consents")
def get_notification_channel_consents(actor: Annotated[Actor, Depends(current_actor)]):
    if actor.role not in (Role.teacher, Role.principal, Role.admin):
        raise HTTPException(status_code=403, detail="This role cannot manage notification consent.")
    if not actor.tenant_id:
        raise HTTPException(status_code=403, detail="A tenant identity is required.")
    return {"tenant_id": actor.tenant_id, "consents": store.get_notification_channel_consents(
        actor.tenant_id, actor.actor_id, actor.role.value
    )}


@app.put("/v1/notification-channel-consents")
def update_notification_channel_consent(
    body: NotificationChannelConsent,
    actor: Annotated[Actor, Depends(current_actor)],
):
    if actor.role not in (Role.teacher, Role.principal, Role.admin):
        raise HTTPException(status_code=403, detail="This role cannot manage notification consent.")
    if not actor.tenant_id:
        raise HTTPException(status_code=403, detail="A tenant identity is required.")
    if (body.tenant_id != actor.tenant_id or body.recipient_id != actor.actor_id
            or body.recipient_role != actor.role):
        raise HTTPException(status_code=403, detail="Consent may only be changed for your own account.")
    expected_scope = _DELIVERY_CONSENT_SCOPES[body.channel]
    if body.consent_scope != expected_scope:
        raise HTTPException(status_code=422, detail="The consent scope does not match this channel.")
    body.updated_at = utc_now()
    body.consent_granted_at = body.updated_at if body.enabled else None
    store.save_notification_channel_consent(body)
    store.add_audit(AuditEvent(
        actor_id=actor.actor_id, actor_role=actor.role,
        action="notification.channel_consent_updated", resource_id=actor.actor_id,
        details={"channel": body.channel.value, "enabled": body.enabled,
                 "consent_scope": body.consent_scope},
    ))
    return {"consent": body}


@app.get("/v1/notification-delivery-status")
def get_notification_delivery_status(actor: Annotated[Actor, Depends(current_actor)]):
    if actor.role not in (Role.teacher, Role.principal, Role.admin):
        raise HTTPException(status_code=403, detail="This role cannot access delivery status.")
    if not actor.tenant_id:
        raise HTTPException(status_code=403, detail="A tenant identity is required.")
    # Teachers see only their own delivery counts; principals/admins see tenant aggregates.
    recipient_id = actor.actor_id if actor.role == Role.teacher else None
    metrics = store.get_notification_delivery_metrics(
        actor.tenant_id, recipient_id=recipient_id, now=utc_now()
    )
    return {"delivery_status": metrics}


@app.get("/v1/notifications")
def list_notifications(
    actor: Annotated[Actor, Depends(current_actor)],
    limit: int = Query(default=100, ge=1, le=200),
):
    if actor.role not in (Role.teacher, Role.principal, Role.admin):
        raise HTTPException(status_code=403, detail="This role cannot access the notification inbox.")
    if not actor.tenant_id:
        raise HTTPException(status_code=403, detail="A tenant identity is required.")
    return {"notifications": store.list_notifications(
        actor.tenant_id, actor.actor_id, actor.role.value, limit=limit
    )}


@app.post("/v1/notifications/{notification_id}/read")
def mark_notification_read(
    notification_id: str,
    actor: Annotated[Actor, Depends(current_actor)],
):
    if actor.role not in (Role.teacher, Role.principal, Role.admin):
        raise HTTPException(status_code=403, detail="This role cannot access the notification inbox.")
    if not actor.tenant_id:
        raise HTTPException(status_code=403, detail="A tenant identity is required.")
    notification = store.mark_notification_read(
        notification_id, actor.tenant_id, actor.actor_id, actor.role.value, utc_now().isoformat()
    )
    if notification is None:
        raise HTTPException(status_code=404, detail="Notification not found.")
    store.add_audit(AuditEvent(
        actor_id=actor.actor_id, actor_role=actor.role,
        action="notification.marked_read", resource_id=notification_id,
        details={"category": notification.category},
    ))
    return {"notification": notification}


@app.get("/v1/audit")
def list_audit(
    actor: Annotated[Actor, Depends(current_actor)],
    limit: int = Query(default=100, ge=1, le=500),
):
    if actor.role not in (Role.principal, Role.admin):
        raise HTTPException(status_code=403, detail="Only principals and admins can view audit events.")
    return {"events": store.list_audit(limit=limit)}


def require_device_gateway_access(request: Request) -> None:
    environment = os.getenv("VOICEBRIDGE_ENV", "development").lower()
    auth_mode = os.getenv("VOICEBRIDGE_AUTH_MODE", "development").lower()
    if environment == "production":
        if auth_mode != "oidc":
            raise HTTPException(status_code=503, detail="Production device access requires OIDC authentication.")
        if request.url.scheme != "https":
            raise HTTPException(status_code=403, detail="Production device access requires HTTPS.")
        return
    if os.getenv("VOICEBRIDGE_ENABLE_DEV_DEVICE_REGISTRATION", "").lower() != "true":
        raise HTTPException(status_code=503, detail="Device registration is disabled.")
    host = request.client.host if request.client else ""
    if host == "testclient":
        return
    try:
        if not ip_address(host).is_loopback:
            raise HTTPException(status_code=403, detail="Development device endpoints are local-only.")
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Development device endpoints are local-only.") from exc


@app.post("/v1/devices/pairing-codes", response_model=PairingCodeResponse)
def issue_device_pairing_code(request: Request, actor: Annotated[Actor, Depends(current_actor)]):
    require_device_gateway_access(request)
    if actor.role not in (Role.principal, Role.admin):
        raise HTTPException(status_code=403, detail="Only principals and admins can pair devices.")
    code, expires_at = devices.issue_pairing_code(actor)
    return PairingCodeResponse(pairing_code=code, expires_at=expires_at)


@app.post("/v1/devices/claim")
def claim_device(request: Request, body: DeviceClaimInput):
    require_device_gateway_access(request)
    try:
        device, token, token_expires_at = devices.claim(body)
        return {"device": device, "device_token": token, "device_token_expires_at": token_expires_at}
    except DeviceGatewayError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/v1/devices")
def list_devices(request: Request, actor: Annotated[Actor, Depends(current_actor)]):
    require_device_gateway_access(request)
    if actor.role not in (Role.principal, Role.admin):
        raise HTTPException(status_code=403, detail="Only principals and admins can list devices.")
    return {"devices": devices.list_devices()}


@app.post("/v1/devices/heartbeat")
def device_heartbeat(request: Request, body: DeviceHeartbeatInput,
                     authorization: Annotated[str | None, Header()] = None):
    require_device_gateway_access(request)
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Device bearer credential is required.")
    try:
        return devices.heartbeat(authorization[7:].strip(), body.state, body.printer_status, body.battery_status)
    except DeviceCapabilityError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


@app.delete("/v1/devices/{device_id}")
def revoke_device(device_id: str, request: Request,
                  actor: Annotated[Actor, Depends(current_actor)]):
    require_device_gateway_access(request)
    if actor.role != Role.admin:
        raise HTTPException(status_code=403, detail="Only admins can revoke devices.")
    try:
        devices.revoke(actor, device_id)
        return {"device_id": device_id, "revoked": True}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
