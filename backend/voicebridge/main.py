from __future__ import annotations

from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query

from voicebridge.models import Actor, ClarificationResolution, InstructionInput, Role
from voicebridge.store import Store
from voicebridge.workflows import WorkflowError, WorkflowService

app = FastAPI(
    title="VOICEBRIDGE API",
    version="0.1.0",
    description="Permission-based school workflow foundation. Development identity headers are not production authentication.",
)
store = Store()
service = WorkflowService(store)


def current_actor(
    actor_id: Annotated[str, Header(alias="X-Actor-Id")],
    actor_role: Annotated[Role, Header(alias="X-Actor-Role")],
) -> Actor:
    if not actor_id.strip():
        raise HTTPException(status_code=401, detail="Actor identity is required.")
    return Actor(actor_id=actor_id, role=actor_role)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "voicebridge-api"}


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


@app.get("/v1/audit")
def list_audit(
    actor: Annotated[Actor, Depends(current_actor)],
    limit: int = Query(default=100, ge=1, le=500),
):
    if actor.role not in (Role.principal, Role.admin):
        raise HTTPException(status_code=403, detail="Only principals and admins can view audit events.")
    return {"events": store.list_audit(limit=limit)}
