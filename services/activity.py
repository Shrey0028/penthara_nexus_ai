"""Audit activity logging service."""
from __future__ import annotations

from typing import Any

from services.auth import Actor, require
from services.db import Repository, get_repo, new_uuid, utc_now_iso


def _log_activity_raw(
    *,
    project_id: str,
    actor_role: str,
    action: str,
    entity_type: str,
    entity_id: str,
    details: dict[str, Any] | None = None,
    repo: Repository | None = None,
) -> dict[str, Any]:
    r = repo or get_repo()
    row = {
        "id": new_uuid(),
        "project_id": project_id,
        "actor_role": actor_role,
        "action": action,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "details": details or {},
        "created_at": utc_now_iso(),
    }
    return r.insert("activity_logs", row)


def log_activity(
    actor: Actor,
    project_id: str,
    action: str,
    entity_type: str,
    entity_id: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Record an activity log entry on behalf of an authorized actor."""
    require(actor, "activity.read", project_id=project_id)
    return _log_activity_raw(
        project_id=project_id,
        actor_role=actor.role.value,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )


def list_activity(actor: Actor, project_id: str, limit: int = 50) -> list[dict[str, Any]]:
    """Return recent activity log entries for a project (Technical Team / PM)."""
    require(actor, "activity.read", project_id=project_id)
    repo = get_repo()
    return repo.select(
        "activity_logs",
        where={"project_id": project_id},
        order_by="-created_at",
        limit=limit,
    )
