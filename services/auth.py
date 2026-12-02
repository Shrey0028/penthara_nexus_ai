"""Authorization definitions and enforcement for Project Nexus AI."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from services.errors import PermissionDenied


class Role(str, Enum):
    CUSTOMER = "Customer"
    TECH = "Technical Team"
    PM = "Project Manager"
    SYSTEM = "System"


@dataclass(frozen=True)
class Actor:
    role: Role
    project_id: str | None = None


PERMISSIONS: dict[str, set[Role]] = {
    "project.create": {Role.CUSTOMER, Role.PM, Role.SYSTEM},
    "project.list": {Role.CUSTOMER, Role.TECH, Role.PM, Role.SYSTEM},
    "project.read_summary": {Role.CUSTOMER, Role.TECH, Role.PM, Role.SYSTEM},
    "brief.edit": {Role.CUSTOMER, Role.PM, Role.SYSTEM},
    "clarification.answer": {Role.CUSTOMER, Role.PM, Role.SYSTEM},
    "message.send": {Role.CUSTOMER, Role.PM, Role.SYSTEM},
    "update.draft": {Role.CUSTOMER, Role.PM, Role.SYSTEM},
    "context.customer": {Role.CUSTOMER, Role.PM, Role.SYSTEM},
    "update.read_customer": {Role.CUSTOMER, Role.TECH, Role.PM, Role.SYSTEM},
    "project.resubmit": {Role.CUSTOMER, Role.PM, Role.SYSTEM},
    "project.approve": {Role.PM, Role.SYSTEM},
    "project.reject": {Role.PM, Role.SYSTEM},
    "project.hold": {Role.PM, Role.SYSTEM},
    "project.resume": {Role.PM, Role.SYSTEM},
    "project.reopen_brief": {Role.PM, Role.SYSTEM},
    "project.complete": {Role.PM, Role.SYSTEM},
    "project.reopen_completed": {Role.PM, Role.SYSTEM},
    "task.read": {Role.TECH, Role.PM, Role.SYSTEM},
    "dependency.read": {Role.TECH, Role.PM, Role.SYSTEM},
    "risk.read": {Role.TECH, Role.PM, Role.SYSTEM},
    "risk.calculate": {Role.TECH, Role.PM, Role.SYSTEM},
    "sprint.plan": {Role.TECH, Role.PM, Role.SYSTEM},
    "standup.generate": {Role.TECH, Role.PM, Role.SYSTEM},
    "activity.read": {Role.TECH, Role.PM, Role.SYSTEM},
    "note.read_internal": {Role.TECH, Role.PM, Role.SYSTEM},
    "note.add_internal": {Role.TECH, Role.PM, Role.SYSTEM},
    "task.generate_draft": {Role.TECH, Role.PM, Role.SYSTEM},
    "task.update_status": {Role.TECH, Role.PM, Role.SYSTEM},
    "task.block": {Role.TECH, Role.PM, Role.SYSTEM},
    "task.confirm_save": {Role.PM, Role.SYSTEM},
    "task.edit": {Role.PM, Role.SYSTEM},
    "dependency.edit": {Role.PM, Role.SYSTEM},
    "milestone.manage": {Role.PM, Role.SYSTEM},
    "visibility.set": {Role.PM, Role.SYSTEM},
    "update.publish": {Role.PM, Role.SYSTEM},
    "dashboard.read": {Role.PM, Role.SYSTEM},
}


def _log_denial(actor: Actor, action: str, project_id: str | None, reason: str) -> None:
    """Best-effort audit logging of permission denials."""
    try:
        from services.activity import _log_activity_raw

        target_pid = project_id or actor.project_id or "global"
        _log_activity_raw(
            project_id=target_pid,
            actor_role=actor.role.value if isinstance(actor.role, Role) else str(actor.role),
            action="permission_denied",
            entity_type="auth",
            entity_id=action,
            details={"action": action, "reason": reason},
        )
    except Exception:
        # Never mask PermissionDenied if logging or DB is unavailable
        pass


def require(
    actor: Actor,
    action: str,
    *,
    project_id: str | None = None,
    entity_project_id: str | None = None,
) -> None:
    """Verify role and project-binding permissions, logging and raising PermissionDenied on failure."""
    if not isinstance(actor, Actor):
        raise PermissionDenied("Invalid actor.")

    allowed_roles = PERMISSIONS.get(action)
    if not allowed_roles or actor.role not in allowed_roles:
        reason = f"Role {actor.role.value} is not permitted for action '{action}'."
        _log_denial(actor, action, entity_project_id or project_id, reason)
        raise PermissionDenied(reason)

    if actor.role == Role.SYSTEM:
        return

    if action not in {"project.create", "project.list"}:
        target_project = project_id if project_id is not None else entity_project_id
        if target_project is not None and actor.project_id != target_project:
            reason = (
                f"Actor bound to project '{actor.project_id}' cannot access "
                f"project '{target_project}' for '{action}'."
            )
            _log_denial(actor, action, target_project, reason)
            raise PermissionDenied(reason)
        if entity_project_id is not None and actor.project_id != entity_project_id:
            reason = (
                f"Entity belongs to project '{entity_project_id}', not actor's "
                f"bound project '{actor.project_id}'."
            )
            _log_denial(actor, action, entity_project_id, reason)
            raise PermissionDenied(reason)
        if target_project is None and actor.project_id is None:
            reason = f"Actor must be bound to a project for action '{action}'."
            _log_denial(actor, action, None, reason)
            raise PermissionDenied(reason)
