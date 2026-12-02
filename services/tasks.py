"""Task CRUD, status transition rules, blockers, and sprint planning service."""
from __future__ import annotations

from typing import Any

from services.activity import _log_activity_raw
from services.auth import Actor, Role, require
from services.db import get_repo, new_uuid, utc_now_iso
from services.dependencies import get_downstream_dependencies, validate_dependency_graph
from services.errors import InvalidTransition, NotFound, PermissionDenied, ValidationError

TASK_STATUSES = {"Backlog", "To Do", "In Progress", "Blocked", "In Review", "Done"}
PRIORITIES = {"Critical", "High", "Medium", "Low"}
PRIORITY_RANK = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}

ALLOWED_TASK_MOVES: dict[str, set[str]] = {
    "Backlog": {"To Do"},
    "To Do": {"In Progress", "Backlog", "Blocked"},
    "In Progress": {"In Review", "Blocked", "To Do"},
    "In Review": {"Done", "In Progress"},
    "Blocked": {"In Progress", "To Do"},
    "Done": {"In Progress"},  # PM only (reopen)
}


def get_tasks(actor: Actor, project_id: str) -> list[dict[str, Any]]:
    """Return all tasks for a project (Technical Team / PM)."""
    require(actor, "task.read", project_id=project_id)
    repo = get_repo()
    return repo.select("tasks", where={"project_id": project_id}, order_by="created_at")


def get_task(actor: Actor, task_id: str) -> dict[str, Any]:
    """Return a single task verifying project binding."""
    repo = get_repo()
    task = repo.get("tasks", task_id)
    if task is None:
        raise NotFound(f"Task '{task_id}' not found.")
    require(actor, "task.read", entity_project_id=task["project_id"])
    return task


def _validate_task_payload(item: dict[str, Any]) -> dict[str, Any]:
    title = str(item.get("title", "")).strip()
    if not title:
        raise ValidationError("Task title cannot be empty.")
    priority = str(item.get("priority", "Medium")).strip()
    if priority not in PRIORITIES:
        raise ValidationError(f"Invalid priority '{priority}'.")
    status = str(item.get("status", "To Do")).strip()
    if status not in TASK_STATUSES:
        raise ValidationError(f"Invalid task status '{status}'.")
    progress = int(item.get("progress", 100 if status == "Done" else 0))
    if progress < 0 or progress > 100:
        raise ValidationError(f"Task progress must be between 0 and 100 (got {progress}).")
    if status == "Done":
        progress = 100
    effort = float(item.get("estimated_effort", 4) or 0)
    if effort < 0:
        raise ValidationError("estimated_effort cannot be negative.")
    ac = item.get("acceptance_criteria") or []
    if isinstance(ac, str):
        ac = [s.strip() for s in ac.split(";") if s.strip()]
    return {
        "title": title,
        "description": str(item.get("description", "") or "").strip(),
        "workstream": str(item.get("workstream", "architecture") or "architecture").strip(),
        "owner_role": str(item.get("owner_role", "Backend Dev") or "Backend Dev").strip(),
        "priority": priority,
        "status": status,
        "progress": progress,
        "estimated_effort": effort,
        "effort_unit": str(item.get("effort_unit", "hours") or "hours").strip(),
        "start_date": item.get("start_date") or None,
        "due_date": item.get("due_date") or None,
        "milestone_id": item.get("milestone_id") or None,
        "acceptance_criteria": [str(x).strip() for x in ac if str(x).strip()],
        "customer_visible": bool(item.get("customer_visible", False)),
        "sprint_name": item.get("sprint_name") or None,
    }


def save_generated_tasks(
    actor: Actor,
    project_id: str,
    draft_tasks: list[dict[str, Any]],
) -> dict[str, Any]:
    """PM-only confirmed bulk save of validated task drafts for an Active/Approved project."""
    require(actor, "task.confirm_save", project_id=project_id)
    if not draft_tasks:
        raise ValidationError("No tasks provided to save.")

    repo = get_repo()
    proj = repo.get("projects", project_id)
    if proj is None:
        raise NotFound(f"Project '{project_id}' not found.")
    if proj["approval_status"] != "Approved":
        raise InvalidTransition(
            f"Cannot save tasks until project brief is Approved (current: {proj['approval_status']})."
        )
    if proj["status"] == "On Hold":
        raise InvalidTransition("Cannot generate or save tasks while project is On Hold.")
    if proj["status"] == "Completed":
        raise InvalidTransition("Completed project is read-only.")

    # Pre-validate all tasks and dependency references before writing anything
    now = utc_now_iso()
    rows: list[dict[str, Any]] = []
    key_to_id: dict[str, str] = {}
    title_to_id: dict[str, str] = {}

    for idx, raw in enumerate(draft_tasks):
        cleaned = _validate_task_payload(raw)
        tid = str(raw.get("id") or new_uuid())
        draft_key = str(raw.get("draft_key") or raw.get("temp_id") or f"T{idx + 1}")
        key_to_id[draft_key] = tid
        title_to_id[cleaned["title"].lower()] = tid
        rows.append(
            {
                "id": tid,
                "project_id": project_id,
                "milestone_id": cleaned["milestone_id"],
                "title": cleaned["title"],
                "description": cleaned["description"],
                "workstream": cleaned["workstream"],
                "owner_role": cleaned["owner_role"],
                "priority": cleaned["priority"],
                "status": cleaned["status"],
                "progress": cleaned["progress"],
                "estimated_effort": cleaned["estimated_effort"],
                "effort_unit": cleaned["effort_unit"],
                "start_date": cleaned["start_date"],
                "due_date": cleaned["due_date"],
                "acceptance_criteria": cleaned["acceptance_criteria"],
                "customer_visible": cleaned["customer_visible"],
                "blocker_text": None,
                "blocker_at": None,
                "blocker_resolved_at": None,
                "sprint_name": cleaned["sprint_name"],
                "created_at": now,
                "updated_at": now,
            }
        )

    existing_tasks = repo.select("tasks", where={"project_id": project_id})
    for t in existing_tasks:
        title_to_id.setdefault(t["title"].lower(), t["id"])

    all_ids = {r["id"] for r in rows} | {t["id"] for t in existing_tasks}
    edges: list[tuple[str, str]] = []
    dep_rows: list[dict[str, Any]] = []

    for idx, raw in enumerate(draft_tasks):
        tid = rows[idx]["id"]
        refs = raw.get("depends_on") or raw.get("dependencies") or []
        if isinstance(refs, str):
            refs = [s.strip() for s in refs.split(",") if s.strip()]
        for ref in refs:
            ref_str = str(ref).strip()
            target_id = key_to_id.get(ref_str) or title_to_id.get(ref_str.lower()) or (ref_str if ref_str in all_ids else None)
            if target_id is None:
                raise ValidationError(f"Unresolved dependency reference '{ref_str}' on task '{rows[idx]['title']}'.")
            edges.append((tid, target_id))
            dep_rows.append({"id": new_uuid(), "task_id": tid, "depends_on_task_id": target_id})

    if existing_tasks:
        existing_deps = repo.select("task_dependencies", where={"task_id": ("in", [t["id"] for t in existing_tasks])})
        all_edges = [(d["task_id"], d["depends_on_task_id"]) for d in existing_deps] + edges
    else:
        all_edges = edges
    validate_dependency_graph(all_ids, all_edges)

    saved_tasks = repo.insert_many("tasks", rows)
    saved_deps = repo.insert_many("task_dependencies", dep_rows) if dep_rows else []
    _log_activity_raw(
        project_id=project_id,
        actor_role=actor.role.value,
        action="tasks_confirmed_saved",
        entity_type="task",
        entity_id=project_id,
        details={"task_count": len(saved_tasks), "dependency_count": len(saved_deps)},
        repo=repo,
    )
    return {"tasks": saved_tasks, "dependencies": saved_deps}


def update_task_status(
    actor: Actor,
    task_id: str,
    status: str,
    progress: int | None = None,
    note: str | None = None,
    *,
    blocker_text: str | None = None,
    override: bool = False,
) -> dict[str, Any]:
    """Transition task status per §4.3 rules."""
    repo = get_repo()
    task = repo.get("tasks", task_id)
    if task is None:
        raise NotFound(f"Task '{task_id}' not found.")
    require(actor, "task.update_status", entity_project_id=task["project_id"])

    if status not in TASK_STATUSES:
        raise ValidationError(f"Invalid task status '{status}'.")

    proj = repo.get("projects", task["project_id"])
    if proj is None:
        raise NotFound(f"Project '{task['project_id']}' not found.")
    if proj["status"] == "Completed":
        raise InvalidTransition("Completed project is read-only; task status cannot be changed.")
    if proj["status"] == "On Hold" and status == "In Progress":
        raise InvalidTransition("Cannot move task to In Progress while project is On Hold.")

    current_status = task["status"]
    if current_status == "Done" and status == "In Progress":
        if actor.role not in {Role.PM, Role.SYSTEM}:
            from services.auth import _log_denial

            reason = "Only Project Manager can reopen a Done task."
            _log_denial(actor, "task.reopen_done", task["project_id"], reason)
            raise PermissionDenied(reason)

    if status != current_status:
        allowed_next = ALLOWED_TASK_MOVES.get(current_status, set())
        if status not in allowed_next:
            raise InvalidTransition(f"Task cannot transition from '{current_status}' to '{status}'.")

    if override and actor.role not in {Role.PM, Role.SYSTEM}:
        from services.auth import _log_denial

        reason = "Only Project Manager can pass override=True on prerequisite check."
        _log_denial(actor, "task.override", task["project_id"], reason)
        raise PermissionDenied(reason)

    warning: str | None = None
    if status == "In Progress":
        deps = repo.select("task_dependencies", where={"task_id": task_id})
        if deps:
            prereq_ids = [d["depends_on_task_id"] for d in deps]
            prereqs = repo.select("tasks", where={"id": ("in", prereq_ids)})
            unmet = [p for p in prereqs if p["status"] != "Done"]
            if unmet:
                names = ", ".join(f"{p['title']} ({p['status']})" for p in unmet)
                if not override:
                    return {
                        "task": task,
                        "moved": False,
                        "warning": f"Task cannot move to In Progress; incomplete prerequisite(s): {names}",
                    }
                warning = f"PM override applied despite incomplete prerequisite(s): {names}"

    new_progress = task["progress"] if progress is None else int(progress)
    if new_progress < 0 or new_progress > 100:
        raise ValidationError(f"Task progress must be between 0 and 100 (got {new_progress}).")
    if status == "Done":
        new_progress = 100

    now = utc_now_iso()
    changes: dict[str, Any] = {
        "status": status,
        "progress": new_progress,
        "updated_at": now,
    }

    if status == "Blocked":
        btext = str(blocker_text or note or "").strip()
        if not btext:
            raise ValidationError("Moving a task to Blocked requires non-empty blocker_text.")
        changes["blocker_text"] = btext
        changes["blocker_at"] = now
        changes["blocker_resolved_at"] = None
    elif current_status == "Blocked" and status in {"In Progress", "To Do"}:
        changes["blocker_resolved_at"] = now

    updated = repo.update("tasks", task_id, changes)
    _log_activity_raw(
        project_id=task["project_id"],
        actor_role=actor.role.value,
        action="task_dependency_override" if warning else "task_status_updated",
        entity_type="task",
        entity_id=task_id,
        details={
            "from": current_status,
            "to": status,
            "progress": new_progress,
            "note": note,
            "warning": warning,
        },
        repo=repo,
    )
    result: dict[str, Any] = {"task": updated, "moved": True}
    if warning:
        result["warning"] = warning
    return result


def block_task(actor: Actor, task_id: str, blocker_text: str) -> dict[str, Any]:
    """Mark a task Blocked and return impacted downstream tasks and milestones."""
    repo = get_repo()
    task = repo.get("tasks", task_id)
    if task is None:
        raise NotFound(f"Task '{task_id}' not found.")
    require(actor, "task.block", entity_project_id=task["project_id"])

    clean = str(blocker_text or "").strip()
    if not clean:
        raise ValidationError("blocker_text cannot be empty.")

    proj = repo.get("projects", task["project_id"])
    if proj and proj["status"] == "Completed":
        raise InvalidTransition("Completed project is read-only.")

    if task["status"] != "Blocked" and "Blocked" not in ALLOWED_TASK_MOVES.get(task["status"], set()):
        raise InvalidTransition(f"Task cannot transition from '{task['status']}' to 'Blocked'.")

    now = utc_now_iso()
    updated = repo.update(
        "tasks",
        task_id,
        {
            "status": "Blocked",
            "blocker_text": clean,
            "blocker_at": now,
            "blocker_resolved_at": None,
            "updated_at": now,
        },
    )
    downstream = get_downstream_dependencies(actor, task_id)
    ms_ids = {t["milestone_id"] for t in [updated, *downstream] if t.get("milestone_id")}
    affected_milestones = (
        repo.select("milestones", where={"id": ("in", list(ms_ids))}) if ms_ids else []
    )
    _log_activity_raw(
        project_id=task["project_id"],
        actor_role=actor.role.value,
        action="task_blocked",
        entity_type="task",
        entity_id=task_id,
        details={
            "blocker_text": clean,
            "downstream_count": len(downstream),
            "affected_milestone_count": len(affected_milestones),
        },
        repo=repo,
    )
    return {
        "task": updated,
        "downstream_tasks": downstream,
        "affected_milestones": affected_milestones,
    }


def edit_task(actor: Actor, task_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    """PM-only edit of task metadata (priority, due_date, owner_role, milestone_id, etc.)."""
    repo = get_repo()
    task = repo.get("tasks", task_id)
    if task is None:
        raise NotFound(f"Task '{task_id}' not found.")
    require(actor, "task.edit", entity_project_id=task["project_id"])

    proj = repo.get("projects", task["project_id"])
    if proj and proj["status"] == "Completed":
        raise InvalidTransition("Completed project is read-only.")

    allowed = {
        "title",
        "description",
        "workstream",
        "owner_role",
        "priority",
        "estimated_effort",
        "effort_unit",
        "start_date",
        "due_date",
        "milestone_id",
        "acceptance_criteria",
        "sprint_name",
    }
    updates: dict[str, Any] = {}
    for k, v in changes.items():
        if k not in allowed:
            raise ValidationError(f"Field '{k}' cannot be edited via task.edit.")
        if k == "priority" and v not in PRIORITIES:
            raise ValidationError(f"Invalid priority '{v}'.")
        if k == "title" and not str(v or "").strip():
            raise ValidationError("Task title cannot be empty.")
        if k == "estimated_effort":
            eff = float(v or 0)
            if eff < 0:
                raise ValidationError("estimated_effort cannot be negative.")
            updates[k] = eff
        else:
            updates[k] = v

    updates["updated_at"] = utc_now_iso()
    updated = repo.update("tasks", task_id, updates)
    _log_activity_raw(
        project_id=task["project_id"],
        actor_role=actor.role.value,
        action="task_edited",
        entity_type="task",
        entity_id=task_id,
        details={"fields": sorted(k for k in updates if k != "updated_at")},
        repo=repo,
    )
    return updated


def set_task_visibility(actor: Actor, task_id: str, customer_visible: bool) -> dict[str, Any]:
    """PM-only toggle for customer visibility on a task."""
    repo = get_repo()
    task = repo.get("tasks", task_id)
    if task is None:
        raise NotFound(f"Task '{task_id}' not found.")
    require(actor, "visibility.set", entity_project_id=task["project_id"])

    updated = repo.update(
        "tasks",
        task_id,
        {"customer_visible": bool(customer_visible), "updated_at": utc_now_iso()},
    )
    _log_activity_raw(
        project_id=task["project_id"],
        actor_role=actor.role.value,
        action="task_visibility_set",
        entity_type="task",
        entity_id=task_id,
        details={"customer_visible": bool(customer_visible)},
        repo=repo,
    )
    return updated


def plan_sprint(actor: Actor, project_id: str, capacity: float) -> dict[str, Any]:
    """Deterministic sprint packer by priority and dependencies within effort capacity."""
    require(actor, "sprint.plan", project_id=project_id)
    cap = float(capacity)
    if cap <= 0:
        raise ValidationError("Sprint capacity must be greater than zero.")

    repo = get_repo()
    tasks = repo.select("tasks", where={"project_id": project_id})
    task_map = {t["id"]: t for t in tasks}
    deps = repo.select("task_dependencies", where={"task_id": ("in", list(task_map.keys()))}) if tasks else []
    prereqs_of: dict[str, list[str]] = {}
    for d in deps:
        prereqs_of.setdefault(d["task_id"], []).append(d["depends_on_task_id"])

    candidates = [t for t in tasks if t["status"] != "Done"]
    candidates.sort(
        key=lambda t: (
            PRIORITY_RANK.get(t["priority"], 9),
            t.get("due_date") or "9999-12-31",
            float(t.get("estimated_effort") or 0),
        )
    )

    selected: list[dict[str, Any]] = []
    deferred: list[dict[str, Any]] = []
    warnings: list[str] = []
    used = 0.0
    selected_ids: set[str] = set()

    # Pass 1: pack highest priority tasks whose prereqs are Done or already selected; if blocked/unmet, flag warning
    for t in candidates:
        effort = float(t.get("estimated_effort") or 0)
        if used + effort <= cap:
            unmet = [
                task_map[pid]["title"]
                for pid in prereqs_of.get(t["id"], [])
                if pid in task_map and task_map[pid]["status"] != "Done" and pid not in selected_ids
            ]
            if unmet:
                warnings.append(f"'{t['title']}' has unmet prerequisite(s) not yet Done or earlier in sprint: {', '.join(unmet)}")
            if t["status"] == "Blocked":
                warnings.append(f"'{t['title']}' is currently Blocked: {t.get('blocker_text') or 'no reason'}")
            selected.append(t)
            selected_ids.add(t["id"])
            used += effort
        else:
            deferred.append(t)

    return {
        "capacity": cap,
        "used_effort": round(used, 2),
        "remaining_effort": round(cap - used, 2),
        "selected_tasks": selected,
        "deferred_tasks": deferred,
        "warnings": warnings,
    }
