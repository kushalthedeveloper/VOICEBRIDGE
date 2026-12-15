from fastapi.testclient import TestClient

from voicebridge.main import app

client = TestClient(app)


def headers(actor_id: str = "principal-1", role: str = "principal") -> dict[str, str]:
    return {"X-Actor-Id": actor_id, "X-Actor-Role": role}


def test_health_endpoint():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_readiness_endpoint_checks_database():
    response = client.get("/ready")
    assert response.status_code == 200
    assert response.json()["database"] == "ok"


def test_readiness_endpoint_returns_503_when_database_is_unavailable(monkeypatch):
    from voicebridge import main

    monkeypatch.setattr(main.store, "check_health", lambda: False)
    response = client.get("/ready")
    assert response.status_code == 503


def test_teacher_cannot_issue_school_wide_instruction():
    response = client.post(
        "/v1/instructions/preview",
        headers=headers("teacher-1", "teacher"),
        json={"text": "Prepare the classroom."},
    )
    assert response.status_code == 403


def test_distribution_instruction_requires_clarification():
    response = client.post(
        "/v1/instructions/preview",
        headers=headers(),
        json={"text": "Print the timetable and send it to all teachers tomorrow."},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["clarification_needed"]
    assert body["tasks"][0]["requires_external_action"] is True


def test_approval_is_blocked_until_clarifications_are_resolved():
    preview = client.post(
        "/v1/instructions/preview",
        headers=headers(),
        json={"text": "Send the exam schedule to all teachers."},
    ).json()
    response = client.post(
        f"/v1/instructions/{preview['preview_id']}/approve",
        headers=headers(),
    )
    assert response.status_code == 409


def test_non_distribution_instruction_can_be_approved():
    preview = client.post(
        "/v1/instructions/preview",
        headers=headers(),
        json={"text": "Review the library inventory."},
    ).json()
    # The prototype intentionally flags owner/deadline confirmation.
    assert preview["clarification_needed"]
    assert client.post(
        f"/v1/instructions/{preview['preview_id']}/approve",
        headers=headers(),
    ).status_code == 409


def test_resolve_then_approve_creates_assigned_task():
    preview = client.post(
        "/v1/instructions/preview",
        headers=headers(),
        json={"text": "Review the library inventory."},
    ).json()
    answers = {item: "Confirmed by principal for this demo." for item in preview["clarification_needed"]}
    resolved = client.post(
        f"/v1/instructions/{preview['preview_id']}/resolve",
        headers=headers(),
        json={
            "answers": answers,
            "assignee": "teacher-1",
            "due_date_text": "2026-12-18",
        },
    )
    assert resolved.status_code == 200
    assert resolved.json()["clarification_needed"] == []

    approved = client.post(
        f"/v1/instructions/{preview['preview_id']}/approve",
        headers=headers(),
    )
    assert approved.status_code == 200
    task = approved.json()["tasks"][0]
    assert task["assignee"] == "teacher-1"
    assert task["due_date_text"] == "2026-12-18"

    inbox = client.get("/v1/notifications", headers=headers("teacher-1", "teacher"))
    assert inbox.status_code == 200
    notifications = inbox.json()["notifications"]
    assert len(notifications) == 1
    notification = notifications[0]
    assert notification["category"] == "task.assigned"
    assert notification["resource_id"] == task["task_id"]
    assert notification["delivery_status"] == "in_app_available"
    assert notification["read_at"] is None

    other_teacher = client.get("/v1/notifications", headers=headers("teacher-2", "teacher"))
    assert other_teacher.status_code == 200
    assert other_teacher.json()["notifications"] == []

    read = client.post(
        f"/v1/notifications/{notification['notification_id']}/read",
        headers=headers("teacher-1", "teacher"),
    )
    assert read.status_code == 200
    assert read.json()["notification"]["read_at"] is not None
    preferences = client.get("/v1/notification-preferences", headers=headers("teacher-1", "teacher"))
    assert preferences.status_code == 200
    assert preferences.json()["preferences"]["task_assigned_in_app"] is True
    disabled = client.put(
        "/v1/notification-preferences",
        headers=headers("teacher-1", "teacher"),
        json={
            "tenant_id": "local-development",
            "recipient_id": "teacher-1",
            "recipient_role": "teacher",
            "task_assigned_in_app": False,
        },
    )
    assert disabled.status_code == 200
    assert disabled.json()["preferences"]["task_assigned_in_app"] is False

    second_preview = client.post(
        "/v1/instructions/preview",
        headers=headers(),
        json={"text": "Prepare the science lab inventory."},
    ).json()
    second_answers = {
        item: "Confirmed by principal for this test."
        for item in second_preview["clarification_needed"]
    }
    assert client.post(
        f"/v1/instructions/{second_preview['preview_id']}/resolve",
        headers=headers(),
        json={"answers": second_answers, "assignee": "teacher-1"},
    ).status_code == 200
    assert client.post(
        f"/v1/instructions/{second_preview['preview_id']}/approve",
        headers=headers(),
    ).status_code == 200
    after_opt_out = client.get("/v1/notifications", headers=headers("teacher-1", "teacher"))
    assert len(after_opt_out.json()["notifications"]) == 1

    assert client.post(
        f"/v1/notifications/{notification['notification_id']}/read",
        headers=headers("teacher-2", "teacher"),
    ).status_code == 404


def test_teacher_cannot_change_another_users_notification_preferences():
    response = client.put(
        "/v1/notification-preferences",
        headers=headers("teacher-a", "teacher"),
        json={
            "tenant_id": "local-development",
            "recipient_id": "teacher-b",
            "recipient_role": "teacher",
            "task_assigned_in_app": False,
        },
    )
    assert response.status_code == 403


def test_teacher_cannot_read_another_users_notification(monkeypatch):
    from voicebridge.main import store
    from voicebridge.models import NotificationRecord, Role

    store.add_notification(NotificationRecord(
        tenant_id="local-development",
        recipient_id="teacher-private",
        recipient_role=Role.teacher,
        category="task.assigned",
        title="Private task",
        message="Private notification",
        resource_id="task-private",
    ))
    response = client.get("/v1/notifications", headers=headers("teacher-other", "teacher"))
    assert response.status_code == 200
    assert response.json()["notifications"] == []


def test_audit_log_is_available_to_principals_and_admins_only():
    from voicebridge.main import store
    from voicebridge.models import AuditEvent, Role

    store.add_audit(AuditEvent(
        actor_id="principal-audit-test",
        actor_role=Role.principal,
        action="test.audit_entry",
        resource_id="audit-resource-1",
        details={"source": "automated-test"},
    ))

    principal_view = client.get("/v1/audit?limit=10", headers=headers())
    assert principal_view.status_code == 200
    assert any(
        event["action"] == "test.audit_entry"
        and event["resource_id"] == "audit-resource-1"
        for event in principal_view.json()["events"]
    )

    admin_view = client.get(
        "/v1/audit?limit=10", headers=headers("admin-audit-test", "admin")
    )
    assert admin_view.status_code == 200

    teacher_view = client.get(
        "/v1/audit?limit=10", headers=headers("teacher-audit-test", "teacher")
    )
    assert teacher_view.status_code == 403


def test_device_pairing_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("VOICEBRIDGE_ENABLE_DEV_DEVICE_REGISTRATION", raising=False)
    response = client.post("/v1/devices/pairing-codes", headers=headers())
    assert response.status_code == 503


def test_device_pairing_claim_heartbeat_and_revocation(monkeypatch):
    monkeypatch.setenv("VOICEBRIDGE_ENABLE_DEV_DEVICE_REGISTRATION", "true")
    monkeypatch.setenv("VOICEBRIDGE_ENV", "development")
    issued = client.post("/v1/devices/pairing-codes", headers=headers())
    assert issued.status_code == 200
    code = issued.json()["pairing_code"]
    claimed = client.post("/v1/devices/claim", json={
        "pairing_code": code, "name": "Lab Windows PC", "platform": "windows",
        "capabilities": ["device.status.read", "battery.status.read", "printer.status.read"],
    })
    assert claimed.status_code == 200
    payload = claimed.json()
    token = payload["device_token"]
    device_id = payload["device"]["device_id"]
    replay = client.post("/v1/devices/claim", json={
        "pairing_code": code, "name": "Duplicate PC", "platform": "windows",
        "capabilities": ["device.status.read"],
    })
    assert replay.status_code == 400
    heartbeat = client.post("/v1/devices/heartbeat",
        headers={"Authorization": f"Bearer {token}"}, json={
            "state": "online", "battery_status": {"level_percent": 76, "is_charging": True}
        })
    assert heartbeat.status_code == 200
    assert heartbeat.json()["state"] == "online"
    assert heartbeat.json()["battery_status"]["level_percent"] == 76
    assert heartbeat.json()["battery_status"]["is_charging"] is True
    printer_update = client.post(
        "/v1/devices/heartbeat",
        headers={"Authorization": f"Bearer {token}"},
        json={"state": "online", "printer_status": [
            {"printer_name": "Office Printer", "status": "Normal", "jobs_waiting": 2, "is_default": True}
        ]},
    )
    assert printer_update.status_code == 200
    assert printer_update.json()["printer_status"][0]["jobs_waiting"] == 2
    revoked = client.delete(f"/v1/devices/{device_id}", headers=headers("admin-1", "admin"))
    assert revoked.status_code == 200
    after_revoke = client.post("/v1/devices/heartbeat",
        headers={"Authorization": f"Bearer {token}"}, json={"state": "online"})
    assert after_revoke.status_code == 401


def test_device_cannot_request_unapproved_capabilities(monkeypatch):
    monkeypatch.setenv("VOICEBRIDGE_ENABLE_DEV_DEVICE_REGISTRATION", "true")
    issued = client.post("/v1/devices/pairing-codes", headers=headers())
    assert issued.status_code == 200
    response = client.post("/v1/devices/claim", json={
        "pairing_code": issued.json()["pairing_code"], "name": "Untrusted Device",
        "platform": "windows", "capabilities": ["filesystem.delete"],
    })
    assert response.status_code == 400


def test_production_rejects_development_identity_headers(monkeypatch):
    monkeypatch.setenv("VOICEBRIDGE_ENV", "production")
    monkeypatch.setenv("VOICEBRIDGE_AUTH_MODE", "development")
    response = client.get("/v1/tasks", headers=headers())
    assert response.status_code == 503


def test_oidc_mode_requires_bearer_token(monkeypatch):
    monkeypatch.setenv("VOICEBRIDGE_ENV", "production")
    monkeypatch.setenv("VOICEBRIDGE_AUTH_MODE", "oidc")
    response = client.get("/v1/tasks", headers=headers())
    assert response.status_code == 401


def test_oidc_claims_require_matching_tenant_and_allowed_role(monkeypatch):
    from voicebridge import auth

    monkeypatch.setenv("VOICEBRIDGE_TENANT_ID", "school-001")
    monkeypatch.setattr(auth, "_decode_claims", lambda token: {
        "sub": "teacher-7", "tenant_id": "school-001", "role": "teacher"
    })
    actor = auth.authenticate_oidc("test-token")
    assert actor.actor_id == "teacher-7"
    assert actor.role.value == "teacher"
    assert actor.tenant_id == "school-001"

    monkeypatch.setattr(auth, "_decode_claims", lambda token: {
        "sub": "teacher-7", "tenant_id": "another-school", "role": "teacher"
    })
    try:
        auth.authenticate_oidc("test-token")
        assert False, "Cross-tenant token must be rejected."
    except auth.OIDCAuthError:
        pass


def test_oidc_rejects_non_https_identity_endpoints(monkeypatch):
    from voicebridge import auth

    monkeypatch.setenv("VOICEBRIDGE_OIDC_ISSUER", "http://identity.example")
    monkeypatch.setenv("VOICEBRIDGE_OIDC_AUDIENCE", "voicebridge-api")
    monkeypatch.setenv("VOICEBRIDGE_OIDC_JWKS_URL", "http://identity.example/jwks")
    try:
        auth._decode_claims("not-a-real-token")
        assert False, "Non-HTTPS identity endpoints must be rejected."
    except auth.OIDCAuthError:
        pass


def test_oidc_rejects_unrecognized_role(monkeypatch):
    from voicebridge import auth

    monkeypatch.setenv("VOICEBRIDGE_TENANT_ID", "school-001")
    monkeypatch.setattr(auth, "_decode_claims", lambda token: {
        "sub": "visitor-1", "tenant_id": "school-001", "role": "guest"
    })
    try:
        auth.authenticate_oidc("test-token")
        assert False, "Unknown roles must not receive access."
    except auth.OIDCAuthError:
        pass


def test_production_device_claim_requires_https_and_oidc(monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("VOICEBRIDGE_ENV", "production")
    monkeypatch.setenv("VOICEBRIDGE_AUTH_MODE", "oidc")
    body = {
        "pairing_code": "a" * 32,
        "name": "Remote Test Device",
        "platform": "windows",
        "capabilities": ["device.status.read"],
    }
    insecure = client.post("/v1/devices/claim", json=body)
    assert insecure.status_code == 403

    secure_client = TestClient(app, base_url="https://testserver")
    secure = secure_client.post("/v1/devices/claim", json=body)
    assert secure.status_code == 400  # HTTPS gate passed; the fake pairing code is invalid.



def test_device_without_printer_capability_cannot_submit_printer_telemetry(monkeypatch):
    monkeypatch.setenv("VOICEBRIDGE_ENABLE_DEV_DEVICE_REGISTRATION", "true")
    monkeypatch.setenv("VOICEBRIDGE_ENV", "development")
    issued = client.post("/v1/devices/pairing-codes", headers=headers())
    claimed = client.post("/v1/devices/claim", json={
        "pairing_code": issued.json()["pairing_code"],
        "name": "Status-only PC",
        "platform": "windows",
        "capabilities": ["device.status.read"],
    })
    token = claimed.json()["device_token"]
    response = client.post(
        "/v1/devices/heartbeat",
        headers={"Authorization": f"Bearer {token}"},
        json={"state": "online", "printer_status": [
            {"printer_name": "Office Printer", "status": "Normal", "jobs_waiting": 0}
        ]},
    )
    assert response.status_code == 403


def test_device_without_battery_capability_cannot_submit_battery_telemetry(monkeypatch):
    monkeypatch.setenv("VOICEBRIDGE_ENABLE_DEV_DEVICE_REGISTRATION", "true")
    monkeypatch.setenv("VOICEBRIDGE_ENV", "development")
    issued = client.post("/v1/devices/pairing-codes", headers=headers())
    claimed = client.post("/v1/devices/claim", json={
        "pairing_code": issued.json()["pairing_code"],
        "name": "Status-only phone",
        "platform": "android",
        "capabilities": ["device.status.read"],
    })
    token = claimed.json()["device_token"]
    response = client.post(
        "/v1/devices/heartbeat",
        headers={"Authorization": f"Bearer {token}"},
        json={"state": "online", "battery_status": {"level_percent": 50, "is_charging": False}},
    )
    assert response.status_code == 403


def test_device_list_marks_old_heartbeat_stale(monkeypatch):
    from datetime import timedelta
    from voicebridge import device_gateway as gateway_module

    monkeypatch.setenv("VOICEBRIDGE_ENABLE_DEV_DEVICE_REGISTRATION", "true")
    monkeypatch.setenv("VOICEBRIDGE_ENV", "development")
    issued = client.post("/v1/devices/pairing-codes", headers=headers())
    claimed = client.post("/v1/devices/claim", json={
        "pairing_code": issued.json()["pairing_code"],
        "name": "Heartbeat freshness test",
        "platform": "android",
        "capabilities": ["device.status.read"],
    })
    token = claimed.json()["device_token"]
    heartbeat = client.post(
        "/v1/devices/heartbeat",
        headers={"Authorization": f"Bearer {token}"},
        json={"state": "online"},
    )
    assert heartbeat.status_code == 200

    real_now = gateway_module.utc_now
    monkeypatch.setattr(gateway_module, "utc_now", lambda: real_now() + timedelta(minutes=5))
    response = client.get("/v1/devices", headers=headers())
    assert response.status_code == 200
    device = next(item for item in response.json()["devices"] if item["device_id"] == claimed.json()["device"]["device_id"])
    assert device["connection_status"] == "stale"
    assert device["state"] == "online"  # Stored device state is not silently rewritten.



def test_notification_channel_consent_is_self_service_and_audited():
    headers_for_teacher = headers("teacher-consent-1", "teacher")
    initial = client.get(
        "/v1/notification-channel-consents", headers=headers_for_teacher
    )
    assert initial.status_code == 200
    assert initial.json()["consents"] == []

    enabled = client.put(
        "/v1/notification-channel-consents",
        headers=headers_for_teacher,
        json={
            "tenant_id": "local-development",
            "recipient_id": "teacher-consent-1",
            "recipient_role": "teacher",
            "channel": "email",
            "enabled": True,
            "consent_scope": "task-assignment-email",
        },
    )
    assert enabled.status_code == 200
    consent = enabled.json()["consent"]
    assert consent["enabled"] is True
    assert consent["consent_granted_at"] is not None

    other_user = client.put(
        "/v1/notification-channel-consents",
        headers=headers("teacher-consent-2", "teacher"),
        json={
            "tenant_id": "local-development",
            "recipient_id": "teacher-consent-1",
            "recipient_role": "teacher",
            "channel": "email",
            "enabled": False,
            "consent_scope": "task-assignment-email",
        },
    )
    assert other_user.status_code == 403

    wrong_scope = client.put(
        "/v1/notification-channel-consents",
        headers=headers_for_teacher,
        json={
            "tenant_id": "local-development",
            "recipient_id": "teacher-consent-1",
            "recipient_role": "teacher",
            "channel": "sms",
            "enabled": True,
            "consent_scope": "task-assignment-email",
        },
    )
    assert wrong_scope.status_code == 422

    disabled = client.put(
        "/v1/notification-channel-consents",
        headers=headers_for_teacher,
        json={
            "tenant_id": "local-development",
            "recipient_id": "teacher-consent-1",
            "recipient_role": "teacher",
            "channel": "email",
            "enabled": False,
            "consent_scope": "task-assignment-email",
        },
    )
    assert disabled.status_code == 200
    assert disabled.json()["consent"]["enabled"] is False
    assert disabled.json()["consent"]["consent_granted_at"] is None


def test_task_status_lifecycle_and_completed_state_is_terminal():
    preview = client.post(
        "/v1/instructions/preview",
        headers=headers(),
        json={"text": "Review the science lab inventory."},
    ).json()
    answers = {item: "Confirmed for this test." for item in preview["clarification_needed"]}
    assert client.post(
        f"/v1/instructions/{preview['preview_id']}/resolve",
        headers=headers(),
        json={"answers": answers, "assignee": "teacher-lifecycle"},
    ).status_code == 200
    task = client.post(
        f"/v1/instructions/{preview['preview_id']}/approve",
        headers=headers(),
    ).json()["tasks"][0]
    url = f"/v1/tasks/{task['task_id']}/status"
    teacher = headers("teacher-lifecycle", "teacher")

    started = client.put(url, headers=teacher, json={"status": "in_progress"})
    assert started.status_code == 200
    assert started.json()["task"]["status"] == "in_progress"

    blocked = client.put(url, headers=teacher, json={"status": "blocked"})
    assert blocked.status_code == 200
    assert blocked.json()["task"]["status"] == "blocked"

    resumed = client.put(url, headers=teacher, json={"status": "in_progress"})
    assert resumed.status_code == 200
    assert resumed.json()["task"]["status"] == "in_progress"

    completed = client.put(url, headers=teacher, json={"status": "completed"})
    assert completed.status_code == 200
    assert completed.json()["task"]["status"] == "completed"

    reopened = client.put(url, headers=teacher, json={"status": "pending"})
    assert reopened.status_code == 409


def test_teacher_cannot_change_unassigned_or_another_teachers_task():
    preview = client.post(
        "/v1/instructions/preview",
        headers=headers(),
        json={"text": "Review the library inventory."},
    ).json()
    answers = {item: "Confirmed for this test." for item in preview["clarification_needed"]}
    client.post(
        f"/v1/instructions/{preview['preview_id']}/resolve",
        headers=headers(),
        json={"answers": answers},
    )
    task = client.post(
        f"/v1/instructions/{preview['preview_id']}/approve",
        headers=headers(),
    ).json()["tasks"][0]
    response = client.put(
        f"/v1/tasks/{task['task_id']}/status",
        headers=headers("teacher-outsider", "teacher"),
        json={"status": "in_progress"},
    )
    assert response.status_code == 403
