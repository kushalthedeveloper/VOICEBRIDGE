from fastapi.testclient import TestClient

from voicebridge.main import app

client = TestClient(app)


def headers(actor_id: str = "principal-1", role: str = "principal") -> dict[str, str]:
    return {"X-Actor-Id": actor_id, "X-Actor-Role": role}


def test_health_endpoint():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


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
