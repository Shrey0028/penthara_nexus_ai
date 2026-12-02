"""Customer-safe visibility filter for ClientPulse AI (§8.3)."""
from __future__ import annotations

from typing import Any

from services.auth import Actor, require
from services.db import get_repo
from services.errors import NotFound


def build_customer_context(actor: Actor, project_id: str) -> dict[str, Any]:
    """Return strictly customer-visible data for ClientPulse AI.

    Never includes internal notes, blocker text, risk rows, activity logs,
    or non-visible tasks/milestones.
    """
    require(actor, "context.customer", project_id=project_id)
    repo = get_repo()
    proj = repo.get("projects", project_id)
    if proj is None:
        raise NotFound(f"Project '{project_id}' not found.")

    reqs = proj.get("requirements") or {}
    clarifications = reqs.get("clarifications") or []
    pending_clarifications = [
        {"q": c.get("q", ""), "a": c.get("a", "")}
        for c in clarifications
        if isinstance(c, dict) and not str(c.get("a", "")).strip()
    ]
    answered_clarifications = [
        {"q": c.get("q", ""), "a": c.get("a", "")}
        for c in clarifications
        if isinstance(c, dict) and str(c.get("a", "")).strip()
    ]

    visible_milestones = [
        {
            "id": m["id"],
            "name": m["name"],
            "description": m.get("description", ""),
            "due_date": m.get("due_date"),
            "status": m["status"],
        }
        for m in repo.select(
            "milestones",
            where={"project_id": project_id, "customer_visible": True},
            order_by="due_date",
        )
    ]

    # Strictly project only: title, status, progress, due_date (no description/notes/blockers)
    visible_tasks = [
        {
            "id": t["id"],
            "title": t["title"],
            "status": t["status"],
            "progress": t["progress"],
            "due_date": t.get("due_date"),
        }
        for t in repo.select(
            "tasks",
            where={"project_id": project_id, "customer_visible": True},
            order_by="due_date",
        )
    ]

    customer_updates = [
        {
            "id": u["id"],
            "author_role": u["author_role"],
            "kind": u["kind"],
            "text": u["text"],
            "created_at": u["created_at"],
        }
        for u in repo.select(
            "project_updates",
            where={"project_id": project_id, "visibility": "customer"},
            order_by="-created_at",
        )
    ]

    return {
        "project": {
            "id": proj["id"],
            "name": proj["name"],
            "client_name": proj["client_name"],
            "description": proj.get("description", ""),
            "business_objective": proj.get("business_objective", ""),
            "status": proj["status"],
            "approval_status": proj["approval_status"],
            "approval_reason": proj.get("approval_reason"),
            "duration_text": reqs.get("duration_text", "Not specified"),
            "start_date": proj.get("start_date"),
            "target_date": proj.get("target_date"),
        },
        "milestones": visible_milestones,
        "tasks": visible_tasks,
        "updates": customer_updates,
        "pending_clarifications": pending_clarifications,
        "answered_clarifications": answered_clarifications,
        "missing_info": list(reqs.get("missing_info") or []),
    }
