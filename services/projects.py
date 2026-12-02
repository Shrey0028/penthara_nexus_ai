"""Project lifecycle, brief management, milestones, and updates service."""
from __future__ import annotations

from typing import Any

from services.activity import _log_activity_raw
from services.auth import Actor, require
from services.db import get_repo, new_uuid, utc_now_iso
from services.errors import InvalidTransition, NotFound, ValidationError

PROJECT_STATUSES = {"Intake", "Active", "On Hold", "Completed"}
APPROVAL_STATUSES = {"Pending", "Approved", "Rejected"}
MILESTONE_STATUSES = {"Not Started", "In Progress", "At Risk", "Done"}

DEFAULT_REQUIREMENTS: dict[str, Any] = {
    "scope": [],
    "features": [],
    "deliverables": [],
    "constraints": [],
    "duration_text": "Not specified",
    "stakeholders": [],
    "assumptions": [],
    "missing_info": [],
    "clarifications": [],
}

# (action, from_status, from_approval) -> (to_status, to_approval, perm_action, requires_reason)
TRANSITION_TABLE: dict[tuple[str, str, str], tuple[str, str, str, bool]] = {
    ("approve", "Intake", "Pending"): ("Active", "Approved", "project.approve", False),
    ("approve", "On Hold", "Pending"): ("Active", "Approved", "project.approve", False),
    ("reject", "Intake", "Pending"): ("Intake", "Rejected", "project.reject", True),
    ("resubmit", "Intake", "Rejected"): ("Intake", "Pending", "project.resubmit", False),
    ("hold", "Active", "Approved"): ("On Hold", "Approved", "project.hold", True),
    ("resume", "On Hold", "Approved"): ("Active", "Approved", "project.resume", False),
    ("reopen_brief", "Active", "Approved"): ("On Hold", "Pending", "project.reopen_brief", True),
    ("reopen_brief", "On Hold", "Approved"): ("On Hold", "Pending", "project.reopen_brief", True),
    ("complete", "Active", "Approved"): ("Completed", "Approved", "project.complete", False),
    ("reopen_completed", "Completed", "Approved"): ("Active", "Approved", "project.reopen_completed", True),
}

ACTION_TO_PERM: dict[str, str] = {
    "approve": "project.approve",
    "reject": "project.reject",
    "resubmit": "project.resubmit",
    "hold": "project.hold",
    "resume": "project.resume",
    "reopen_brief": "project.reopen_brief",
    "complete": "project.complete",
    "reopen_completed": "project.reopen_completed",
}


def normalize_requirements(req: dict[str, Any] | None) -> dict[str, Any]:
    base = {k: (list(v) if isinstance(v, list) else v) for k, v in DEFAULT_REQUIREMENTS.items()}
    if not req:
        return base
    for key in ("scope", "features", "deliverables", "constraints", "stakeholders", "assumptions", "missing_info"):
        val = req.get(key)
        if isinstance(val, list):
            base[key] = [str(x).strip() for x in val if str(x).strip()]
    if req.get("duration_text"):
        base["duration_text"] = str(req["duration_text"]).strip()
    clars = req.get("clarifications")
    if isinstance(clars, list):
        cleaned: list[dict[str, str]] = []
        for item in clars:
            if isinstance(item, dict) and str(item.get("q", "")).strip():
                cleaned.append({"q": str(item["q"]).strip(), "a": str(item.get("a", "")).strip()})
        base["clarifications"] = cleaned
    return base


def list_projects(actor: Actor) -> list[dict[str, Any]]:
    """List projects (summary fields)."""
    require(actor, "project.list")
    repo = get_repo()
    return repo.select("projects", order_by="-created_at")


def get_project(actor: Actor, project_id: str) -> dict[str, Any]:
    """Return customer-safe project summary + approval status/reason."""
    require(actor, "project.read_summary", project_id=project_id)
    repo = get_repo()
    proj = repo.get("projects", project_id)
    if proj is None:
        raise NotFound(f"Project '{project_id}' not found.")
    return proj


def create_project(
    actor: Actor,
    *,
    name: str,
    client_name: str,
    description: str = "",
    business_objective: str = "",
    requirements: dict[str, Any] | None = None,
    start_date: str | None = None,
    target_date: str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    """Create a new project in Intake/Pending state."""
    require(actor, "project.create")
    if not str(name).strip():
        raise ValidationError("Project name is required.")
    if not str(client_name).strip():
        raise ValidationError("Client name is required.")

    repo = get_repo()
    now = utc_now_iso()
    pid = project_id or new_uuid()
    row = {
        "id": pid,
        "name": str(name).strip(),
        "client_name": str(client_name).strip(),
        "description": str(description or "").strip(),
        "business_objective": str(business_objective or "").strip(),
        "requirements": normalize_requirements(requirements),
        "status": "Intake",
        "approval_status": "Pending",
        "approval_reason": None,
        "approved_by_role": None,
        "approved_at": None,
        "start_date": start_date,
        "target_date": target_date,
        "created_at": now,
        "updated_at": now,
    }
    created = repo.insert("projects", row)
    _log_activity_raw(
        project_id=pid,
        actor_role=actor.role.value,
        action="project_created",
        entity_type="project",
        entity_id=pid,
        details={"name": created["name"], "client_name": created["client_name"]},
        repo=repo,
    )
    return created


def edit_brief(actor: Actor, project_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    """Edit project brief fields while approval_status is Pending or Rejected."""
    require(actor, "brief.edit", project_id=project_id)
    repo = get_repo()
    proj = repo.get("projects", project_id)
    if proj is None:
        raise NotFound(f"Project '{project_id}' not found.")
    if proj["status"] == "Completed":
        raise InvalidTransition("Completed project is read-only; brief cannot be edited.")
    if proj["approval_status"] not in {"Pending", "Rejected"}:
        raise InvalidTransition(
            f"Brief can only be edited when approval_status is Pending or Rejected (current: {proj['approval_status']})."
        )

    allowed_fields = {"name", "client_name", "description", "business_objective", "requirements", "start_date", "target_date"}
    updates: dict[str, Any] = {}
    for k, v in changes.items():
        if k not in allowed_fields:
            raise ValidationError(f"Field '{k}' cannot be edited via brief.edit.")
        if k == "requirements":
            merged = dict(proj.get("requirements") or {})
            if isinstance(v, dict):
                merged.update(v)
            updates["requirements"] = normalize_requirements(merged)
        elif k in {"name", "client_name"}:
            s = str(v or "").strip()
            if not s:
                raise ValidationError(f"'{k}' cannot be empty.")
            updates[k] = s
        elif k in {"description", "business_objective"}:
            updates[k] = str(v or "").strip()
        else:
            updates[k] = v

    updates["updated_at"] = utc_now_iso()
    updated = repo.update("projects", project_id, updates)
    _log_activity_raw(
        project_id=project_id,
        actor_role=actor.role.value,
        action="brief_edited",
        entity_type="project",
        entity_id=project_id,
        details={"fields": sorted(k for k in updates if k != "updated_at")},
        repo=repo,
    )
    return updated


def answer_clarification(actor: Actor, project_id: str, question: str, answer: str) -> dict[str, Any]:
    """Save or update a clarification answer without overwriting previous answers."""
    require(actor, "clarification.answer", project_id=project_id)
    q = str(question or "").strip()
    a = str(answer or "").strip()
    if not q:
        raise ValidationError("Clarification question cannot be empty.")

    repo = get_repo()
    proj = repo.get("projects", project_id)
    if proj is None:
        raise NotFound(f"Project '{project_id}' not found.")
    if proj["status"] == "Completed":
        raise InvalidTransition("Completed project is read-only.")

    reqs = normalize_requirements(proj.get("requirements"))
    clars: list[dict[str, str]] = list(reqs.get("clarifications") or [])
    matched = False
    for item in clars:
        if item.get("q", "").strip().lower() == q.lower():
            if a:
                item["a"] = a
            matched = True
            break
    if not matched:
        clars.append({"q": q, "a": a})
    reqs["clarifications"] = clars

    updated = repo.update("projects", project_id, {"requirements": reqs, "updated_at": utc_now_iso()})
    _log_activity_raw(
        project_id=project_id,
        actor_role=actor.role.value,
        action="clarification_answered",
        entity_type="project",
        entity_id=project_id,
        details={"question": q, "answered": bool(a)},
        repo=repo,
    )
    return updated


def _was_brief_edited_since_rejection(repo: Any, project_id: str) -> bool:
    logs = repo.select("activity_logs", where={"project_id": project_id}, order_by="created_at")
    edited_since = False
    for entry in logs:
        act = entry.get("action")
        if act == "project_rejected":
            edited_since = False
        elif act == "brief_edited":
            edited_since = True
    return edited_since


def transition_project(actor: Actor, project_id: str, action: str, reason: str | None = None) -> dict[str, Any]:
    """Execute a lifecycle transition per §4.2 transition table."""
    perm = ACTION_TO_PERM.get(action)
    if perm is None:
        # Still verify PM permission so unauthorized callers are logged/denied
        require(actor, "project.approve", project_id=project_id)
        raise InvalidTransition(f"Unknown lifecycle action '{action}'.")

    require(actor, perm, project_id=project_id)
    repo = get_repo()
    proj = repo.get("projects", project_id)
    if proj is None:
        raise NotFound(f"Project '{project_id}' not found.")

    key = (action, proj["status"], proj["approval_status"])
    if key not in TRANSITION_TABLE:
        raise InvalidTransition(
            f"Cannot '{action}' project from status='{proj['status']}', approval='{proj['approval_status']}'."
        )

    to_status, to_approval, _, requires_reason = TRANSITION_TABLE[key]
    clean_reason = str(reason).strip() if reason is not None else ""
    if requires_reason and not clean_reason:
        raise ValidationError(f"A non-empty reason is required for '{action}'.")

    if action == "resubmit":
        if not _was_brief_edited_since_rejection(repo, project_id):
            raise InvalidTransition("Cannot resubmit until the brief has been edited since rejection.")

    if action == "complete":
        tasks = repo.select("tasks", where={"project_id": project_id})
        if not tasks:
            raise InvalidTransition("Cannot complete project with zero tasks.")
        open_tasks = [t for t in tasks if t["status"] != "Done"]
        if open_tasks:
            names = ", ".join(f"{t['title']} ({t['status']})" for t in open_tasks[:10])
            raise InvalidTransition(f"Cannot complete project while tasks remain open: {names}")

    now = utc_now_iso()
    changes: dict[str, Any] = {
        "status": to_status,
        "approval_status": to_approval,
        "updated_at": now,
    }
    if action == "approve":
        changes["approved_by_role"] = actor.role.value
        changes["approved_at"] = now
        changes["approval_reason"] = None
    elif action == "reject":
        changes["approval_reason"] = clean_reason

    updated = repo.update("projects", project_id, changes)
    _log_activity_raw(
        project_id=project_id,
        actor_role=actor.role.value,
        action=f"project_{action}" if not action.startswith("project_") else action,
        entity_type="project",
        entity_id=project_id,
        details={
            "from": [proj["status"], proj["approval_status"]],
            "to": [to_status, to_approval],
            "reason": clean_reason or None,
        },
        repo=repo,
    )
    return updated


def send_customer_message(
    actor: Actor,
    project_id: str,
    message: str,
    reply: str | None = None,
) -> list[dict[str, Any]]:
    """Store customer Q&A messages with visibility='customer'."""
    require(actor, "message.send", project_id=project_id)
    msg_text = str(message or "").strip()
    if not msg_text:
        raise ValidationError("Message text cannot be empty.")

    repo = get_repo()
    proj = repo.get("projects", project_id)
    if proj is None:
        raise NotFound(f"Project '{project_id}' not found.")
    if proj["status"] == "Completed":
        raise InvalidTransition("Completed project is read-only.")

    rows = [
        {
            "id": new_uuid(),
            "project_id": project_id,
            "author_role": actor.role.value,
            "kind": "customer_message",
            "text": msg_text,
            "visibility": "customer",
            "created_at": utc_now_iso(),
        }
    ]
    if reply is not None and str(reply).strip():
        rows.append(
            {
                "id": new_uuid(),
                "project_id": project_id,
                "author_role": "ClientPulse AI",
                "kind": "customer_reply",
                "text": str(reply).strip(),
                "visibility": "customer",
                "created_at": utc_now_iso(),
            }
        )
    created = repo.insert_many("project_updates", rows)
    _log_activity_raw(
        project_id=project_id,
        actor_role=actor.role.value,
        action="customer_message_sent",
        entity_type="project_update",
        entity_id=created[0]["id"],
        details={"has_reply": len(created) > 1},
        repo=repo,
    )
    return created


def publish_customer_update(actor: Actor, project_id: str, text: str) -> dict[str, Any]:
    """PM-only publication of a customer-visible progress update."""
    require(actor, "update.publish", project_id=project_id)
    clean = str(text or "").strip()
    if not clean:
        raise ValidationError("Update text cannot be empty.")

    repo = get_repo()
    proj = repo.get("projects", project_id)
    if proj is None:
        raise NotFound(f"Project '{project_id}' not found.")
    if proj["status"] == "Completed":
        raise InvalidTransition("Completed project is read-only.")

    row = repo.insert(
        "project_updates",
        {
            "id": new_uuid(),
            "project_id": project_id,
            "author_role": actor.role.value,
            "kind": "update",
            "text": clean,
            "visibility": "customer",
            "created_at": utc_now_iso(),
        },
    )
    _log_activity_raw(
        project_id=project_id,
        actor_role=actor.role.value,
        action="customer_update_published",
        entity_type="project_update",
        entity_id=row["id"],
        details={"length": len(clean)},
        repo=repo,
    )
    return row


def add_internal_note(
    actor: Actor,
    project_id: str,
    text: str,
    task_id: str | None = None,
) -> dict[str, Any]:
    """Add an internal-only note (Technical Team or PM)."""
    require(actor, "note.add_internal", project_id=project_id)
    clean = str(text or "").strip()
    if not clean:
        raise ValidationError("Internal note cannot be empty.")

    repo = get_repo()
    proj = repo.get("projects", project_id)
    if proj is None:
        raise NotFound(f"Project '{project_id}' not found.")
    if proj["status"] == "Completed":
        raise InvalidTransition("Completed project is read-only.")

    note_text = clean
    if task_id:
        task = repo.get("tasks", task_id)
        if task is None:
            raise NotFound(f"Task '{task_id}' not found.")
        require(actor, "note.add_internal", entity_project_id=task["project_id"])
        note_text = f"[Task: {task['title']}] {clean}"

    row = repo.insert(
        "project_updates",
        {
            "id": new_uuid(),
            "project_id": project_id,
            "author_role": actor.role.value,
            "kind": "internal_note",
            "text": note_text,
            "visibility": "internal",
            "created_at": utc_now_iso(),
        },
    )
    _log_activity_raw(
        project_id=project_id,
        actor_role=actor.role.value,
        action="internal_note_added",
        entity_type="project_update",
        entity_id=row["id"],
        details={"task_id": task_id},
        repo=repo,
    )
    return row


def list_internal_notes(actor: Actor, project_id: str) -> list[dict[str, Any]]:
    """List internal notes for a project (Technical Team / PM)."""
    require(actor, "note.read_internal", project_id=project_id)
    repo = get_repo()
    return repo.select(
        "project_updates",
        where={"project_id": project_id, "visibility": "internal"},
        order_by="-created_at",
    )


def list_customer_updates(actor: Actor, project_id: str) -> list[dict[str, Any]]:
    """List customer-visible updates and messages for a project."""
    require(actor, "update.read_customer", project_id=project_id)
    repo = get_repo()
    return repo.select(
        "project_updates",
        where={"project_id": project_id, "visibility": "customer"},
        order_by="-created_at",
    )


def list_milestones(actor: Actor, project_id: str) -> list[dict[str, Any]]:
    """List all milestones for a project (Technical Team / PM)."""
    require(actor, "task.read", project_id=project_id)
    repo = get_repo()
    return repo.select("milestones", where={"project_id": project_id}, order_by="due_date")


def create_milestone(
    actor: Actor,
    project_id: str,
    *,
    name: str,
    description: str = "",
    due_date: str | None = None,
    status: str = "Not Started",
    customer_visible: bool = False,
    milestone_id: str | None = None,
) -> dict[str, Any]:
    """Create a project milestone (PM only)."""
    require(actor, "milestone.manage", project_id=project_id)
    if not str(name).strip():
        raise ValidationError("Milestone name is required.")
    if status not in MILESTONE_STATUSES:
        raise ValidationError(f"Invalid milestone status: {status}")

    repo = get_repo()
    proj = repo.get("projects", project_id)
    if proj is None:
        raise NotFound(f"Project '{project_id}' not found.")
    if proj["status"] == "Completed":
        raise InvalidTransition("Completed project is read-only.")

    now = utc_now_iso()
    row = repo.insert(
        "milestones",
        {
            "id": milestone_id or new_uuid(),
            "project_id": project_id,
            "name": str(name).strip(),
            "description": str(description or "").strip(),
            "due_date": due_date,
            "status": status,
            "customer_visible": bool(customer_visible),
            "created_at": now,
            "updated_at": now,
        },
    )
    _log_activity_raw(
        project_id=project_id,
        actor_role=actor.role.value,
        action="milestone_created",
        entity_type="milestone",
        entity_id=row["id"],
        details={"name": row["name"]},
        repo=repo,
    )
    return row


def update_milestone(actor: Actor, milestone_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    """Update milestone fields (PM only)."""
    repo = get_repo()
    ms = repo.get("milestones", milestone_id)
    if ms is None:
        raise NotFound(f"Milestone '{milestone_id}' not found.")
    require(actor, "milestone.manage", entity_project_id=ms["project_id"])

    proj = repo.get("projects", ms["project_id"])
    if proj and proj["status"] == "Completed":
        raise InvalidTransition("Completed project is read-only.")

    allowed = {"name", "description", "due_date", "status", "customer_visible"}
    updates: dict[str, Any] = {}
    for k, v in changes.items():
        if k not in allowed:
            raise ValidationError(f"Invalid milestone field: {k}")
        if k == "status" and v not in MILESTONE_STATUSES:
            raise ValidationError(f"Invalid milestone status: {v}")
        updates[k] = v
    updates["updated_at"] = utc_now_iso()
    updated = repo.update("milestones", milestone_id, updates)
    _log_activity_raw(
        project_id=ms["project_id"],
        actor_role=actor.role.value,
        action="milestone_updated",
        entity_type="milestone",
        entity_id=milestone_id,
        details={"fields": sorted(k for k in updates if k != "updated_at")},
        repo=repo,
    )
    return updated


def set_milestone_visibility(actor: Actor, milestone_id: str, customer_visible: bool) -> dict[str, Any]:
    """Toggle milestone customer visibility (PM only)."""
    repo = get_repo()
    ms = repo.get("milestones", milestone_id)
    if ms is None:
        raise NotFound(f"Milestone '{milestone_id}' not found.")
    require(actor, "visibility.set", entity_project_id=ms["project_id"])
    updated = repo.update(
        "milestones",
        milestone_id,
        {"customer_visible": bool(customer_visible), "updated_at": utc_now_iso()},
    )
    _log_activity_raw(
        project_id=ms["project_id"],
        actor_role=actor.role.value,
        action="milestone_visibility_set",
        entity_type="milestone",
        entity_id=milestone_id,
        details={"customer_visible": bool(customer_visible)},
        repo=repo,
    )
    return updated
