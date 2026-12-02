"""Task dependency management and graph validation service."""
from __future__ import annotations

from collections import deque
from typing import Any

from services.activity import _log_activity_raw
from services.auth import Actor, require
from services.db import get_repo, new_uuid
from services.errors import ConflictError, NotFound, ValidationError


def validate_dependency_graph(
    task_ids: set[str] | list[str],
    edges: list[tuple[str, str]],
) -> None:
    """Validate that (task_id, depends_on_task_id) edges have valid refs, no self-deps, no dupes, and no cycles."""
    valid_ids = set(task_ids)
    seen: set[tuple[str, str]] = set()
    # Build adjacency: prereq -> list of dependent tasks
    adj: dict[str, list[str]] = {tid: [] for tid in valid_ids}
    in_degree: dict[str, int] = {tid: 0 for tid in valid_ids}

    for task_id, prereq_id in edges:
        if task_id not in valid_ids:
            raise ValidationError(f"Unknown task reference in dependency: '{task_id}'.")
        if prereq_id not in valid_ids:
            raise ValidationError(f"Unknown prerequisite reference in dependency: '{prereq_id}'.")
        if task_id == prereq_id:
            raise ValidationError("A task cannot depend on itself.")
        pair = (task_id, prereq_id)
        if pair in seen:
            raise ConflictError(f"Duplicate dependency: '{task_id}' already depends on '{prereq_id}'.")
        seen.add(pair)
        adj[prereq_id].append(task_id)
        in_degree[task_id] += 1

    q = deque([tid for tid, deg in in_degree.items() if deg == 0])
    visited = 0
    while q:
        cur = q.popleft()
        visited += 1
        for nxt in adj[cur]:
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                q.append(nxt)

    if visited != len(valid_ids):
        raise ValidationError("Dependency cycle detected.")


def list_dependencies(actor: Actor, project_id: str) -> list[dict[str, Any]]:
    """List all task dependencies for a project."""
    require(actor, "dependency.read", project_id=project_id)
    repo = get_repo()
    tasks = repo.select("tasks", where={"project_id": project_id})
    task_ids = [t["id"] for t in tasks]
    if not task_ids:
        return []
    return repo.select("task_dependencies", where={"task_id": ("in", task_ids)})


def add_dependency(actor: Actor, task_id: str, depends_on_task_id: str) -> dict[str, Any]:
    """Create a dependency (task_id depends on depends_on_task_id), rejecting self-deps, duplicates, and cycles."""
    repo = get_repo()
    task = repo.get("tasks", task_id)
    if task is None:
        raise NotFound(f"Task '{task_id}' not found.")
    require(actor, "dependency.edit", entity_project_id=task["project_id"])

    if task_id == depends_on_task_id:
        raise ValidationError("A task cannot depend on itself.")

    prereq = repo.get("tasks", depends_on_task_id)
    if prereq is None:
        raise NotFound(f"Prerequisite task '{depends_on_task_id}' not found.")
    if prereq["project_id"] != task["project_id"]:
        raise ValidationError("Dependencies cannot cross projects.")

    project_tasks = repo.select("tasks", where={"project_id": task["project_id"]})
    all_ids = [t["id"] for t in project_tasks]
    existing = repo.select("task_dependencies", where={"task_id": ("in", all_ids)})
    edges = [(d["task_id"], d["depends_on_task_id"]) for d in existing]
    edges.append((task_id, depends_on_task_id))
    validate_dependency_graph(all_ids, edges)

    row = repo.insert(
        "task_dependencies",
        {
            "id": new_uuid(),
            "task_id": task_id,
            "depends_on_task_id": depends_on_task_id,
        },
    )
    _log_activity_raw(
        project_id=task["project_id"],
        actor_role=actor.role.value,
        action="dependency_added",
        entity_type="task_dependency",
        entity_id=row["id"],
        details={"task_id": task_id, "depends_on_task_id": depends_on_task_id},
        repo=repo,
    )
    return row


def remove_dependency(actor: Actor, dependency_id: str) -> int:
    """Remove a dependency edge (PM only)."""
    repo = get_repo()
    dep = repo.get("task_dependencies", dependency_id)
    if dep is None:
        raise NotFound(f"Dependency '{dependency_id}' not found.")
    task = repo.get("tasks", dep["task_id"])
    if task is None:
        raise NotFound(f"Task '{dep['task_id']}' not found.")
    require(actor, "dependency.edit", entity_project_id=task["project_id"])

    deleted = repo.delete("task_dependencies", {"id": dependency_id})
    _log_activity_raw(
        project_id=task["project_id"],
        actor_role=actor.role.value,
        action="dependency_removed",
        entity_type="task_dependency",
        entity_id=dependency_id,
        details={"task_id": dep["task_id"], "depends_on_task_id": dep["depends_on_task_id"]},
        repo=repo,
    )
    return deleted


def get_downstream_dependencies(actor: Actor, task_id: str) -> list[dict[str, Any]]:
    """Return downstream tasks impacted by task_id via BFS."""
    repo = get_repo()
    task = repo.get("tasks", task_id)
    if task is None:
        raise NotFound(f"Task '{task_id}' not found.")
    require(actor, "dependency.read", entity_project_id=task["project_id"])

    project_tasks = repo.select("tasks", where={"project_id": task["project_id"]})
    task_map = {t["id"]: t for t in project_tasks}
    deps = repo.select("task_dependencies", where={"task_id": ("in", list(task_map.keys()))})

    children: dict[str, list[str]] = {}
    for d in deps:
        children.setdefault(d["depends_on_task_id"], []).append(d["task_id"])

    visited: set[str] = {task_id}
    q = deque([task_id])
    downstream: list[dict[str, Any]] = []
    while q:
        cur = q.popleft()
        for child_id in children.get(cur, []):
            if child_id not in visited:
                visited.add(child_id)
                q.append(child_id)
                if child_id in task_map:
                    downstream.append(task_map[child_id])
    return downstream
