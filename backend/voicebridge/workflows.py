from __future__ import annotations

from datetime import datetime, timezone

from voicebridge.models import (
    Actor, AuditEvent, InstructionPreview, ProposedTask, Role,
    NotificationPreferences, NotificationRecord, TaskRecord, TaskStatus,
)
from voicebridge.store import Store


class WorkflowError(Exception):
    pass


def interpret_instruction(text: str, actor: Actor) -> InstructionPreview:
    """Create a conservative draft; never invent an assignee or exact deadline."""
    normalized = " ".join(text.split())
    lowered = normalized.lower()
    clarification: list[str] = []
    tasks: list[ProposedTask] = []

    if any(word in lowered for word in ("print", "send", "share", "email", "notify")):
        tasks.append(ProposedTask(
            title="Review and carry out requested distribution",
            description=normalized,
            requires_external_action=True,
        ))
        clarification.append("Confirm the exact recipients and destination before distribution.")
    else:
        tasks.append(ProposedTask(
            title="Review and complete instruction",
            description=normalized,
            requires_external_action=False,
        ))

    if any(token in lowered for token in ("tomorrow", "today", "monday", "tuesday",
                                           "wednesday", "thursday", "friday", "saturday",
                                           "sunday", "by ")):
        clarification.append("Confirm the exact calendar date and time for the deadline.")

    if any(token in lowered for token in ("all teachers", "everyone", "all staff")):
        clarification.append("Confirm the intended staff group and current membership.")

    if not clarification:
        clarification.append("Confirm the responsible person and deadline if either is required.")

    return InstructionPreview(
        original_text=normalized,
        tasks=tasks,
        clarification_needed=clarification,
        created_by=actor.actor_id,
    )


class WorkflowService:
    def __init__(self, store: Store) -> None:
        self.store = store

    def _audit(self, actor: Actor, action: str, resource_id: str, details: dict | None = None) -> None:
        self.store.add_audit(AuditEvent(
            actor_id=actor.actor_id,
            actor_role=actor.role,
            action=action,
            resource_id=resource_id,
            details=details or {},
        ))

    def preview(self, actor: Actor, text: str) -> InstructionPreview:
        if actor.role not in (Role.principal, Role.admin):
            raise PermissionError("Only a principal or admin can issue school-wide instructions.")
        preview = interpret_instruction(text, actor)
        self.store.save_preview(preview)
        self._audit(actor, "instruction.previewed", preview.preview_id,
                    {"task_count": len(preview.tasks)})
        return preview

    def resolve(self, actor: Actor, preview_id: str, answers: dict[str, str],
                assignee: str | None = None, due_date_text: str | None = None) -> InstructionPreview:
        if actor.role not in (Role.principal, Role.admin):
            raise PermissionError("Only a principal or admin can resolve instruction clarifications.")
        preview = self.store.get_preview(preview_id)
        if preview is None:
            raise LookupError("Instruction preview not found.")
        if preview.approved:
            raise WorkflowError("An approved preview cannot be changed.")
        missing = [item for item in preview.clarification_needed
                   if not answers.get(item, "").strip()]
        if missing:
            raise WorkflowError("Provide an explicit answer for every clarification item.")
        preview.resolution_answers = {key: value.strip() for key, value in answers.items()}
        for proposed in preview.tasks:
            if assignee:
                proposed.assignee = assignee
            if due_date_text:
                proposed.due_date_text = due_date_text
        preview.clarification_needed = []
        self.store.update_preview(preview)
        self._audit(actor, "instruction.clarifications_resolved", preview_id,
                    {"answer_count": len(answers), "assignee_set": bool(assignee),
                     "deadline_set": bool(due_date_text)})
        return preview

    def approve(self, actor: Actor, preview_id: str) -> list[TaskRecord]:
        if actor.role not in (Role.principal, Role.admin):
            raise PermissionError("Only a principal or admin can approve instructions.")
        preview = self.store.get_preview(preview_id)
        if preview is None:
            raise LookupError("Instruction preview not found.")
        if preview.approved:
            raise WorkflowError("This preview has already been approved.")
        if preview.clarification_needed:
            raise WorkflowError("Resolve clarification items before approval.")
        tasks = [
            TaskRecord(
                task_id=proposed.task_id,
                preview_id=preview.preview_id,
                title=proposed.title,
                description=proposed.description,
                assignee=proposed.assignee,
                due_date_text=proposed.due_date_text,
            )
            for proposed in preview.tasks
        ]
        if any(task.assignee for task in tasks) and not actor.tenant_id:
            raise WorkflowError("A tenant identity is required to create assigned-task notifications.")
        self.store.add_tasks(tasks)
        for task in tasks:
            if task.assignee and self.store.get_notification_preferences(
                actor.tenant_id, task.assignee, Role.teacher.value
            ).task_assigned_in_app:
                self.store.add_notification(NotificationRecord(
                    tenant_id=actor.tenant_id,
                    recipient_id=task.assignee,
                    recipient_role=Role.teacher,
                    category="task.assigned",
                    title="A task was assigned to you",
                    message=f"{task.title}" + (f" · Due: {task.due_date_text}" if task.due_date_text else ""),
                    resource_id=task.task_id,
                ))
        preview.approved = True
        self.store.update_preview(preview)
        self._audit(actor, "instruction.approved", preview_id,
                    {"created_task_ids": [task.task_id for task in tasks]})
        return tasks

    def update_task_status(self, actor: Actor, task_id: str, status: TaskStatus) -> TaskRecord:
        task = self.store.get_task(task_id)
        if task is None:
            raise LookupError("Task not found.")
        if actor.role == Role.teacher and task.assignee != actor.actor_id:
            raise PermissionError("Teachers can update only tasks assigned to them.")
        if actor.role not in (Role.teacher, Role.principal, Role.admin):
            raise PermissionError("This role cannot update tasks.")

        allowed = {
            TaskStatus.pending: {TaskStatus.in_progress, TaskStatus.blocked, TaskStatus.completed},
            TaskStatus.in_progress: {TaskStatus.pending, TaskStatus.blocked, TaskStatus.completed},
            TaskStatus.blocked: {TaskStatus.pending, TaskStatus.in_progress, TaskStatus.completed},
            TaskStatus.completed: set(),
        }
        if status == task.status:
            return task
        if status not in allowed[task.status]:
            raise WorkflowError(f"Task cannot move from {task.status.value} to {status.value}.")

        previous = task.status
        task.status = status
        task.updated_at = datetime.now(timezone.utc)
        self.store.update_task(task)
        details = {"from": previous.value, "to": status.value}
        if status == TaskStatus.completed:
            details["verification"] = "manual_user_attestation"
        self._audit(actor, "task.status_changed", task_id, details)
        return task

    def complete_task(self, actor: Actor, task_id: str) -> TaskRecord:
        return self.update_task_status(actor, task_id, TaskStatus.completed)
