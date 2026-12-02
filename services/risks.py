"""Deterministic rule-based risk engine (R1-R6) per §6."""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from services.activity import _log_activity_raw
from services.auth import Actor, require
from services.db import get_repo, new_uuid, utc_now_iso
from services.errors import NotFound, ValidationError

SEVERITY_RANK = {"Critical": 4, "High": 3, "Medium": 2, "Low": 1}
RISK_STATUSES = {"Open", "Mitigating", "Resolved"}

DEFAULT_MITIGATIONS = {
    "R1": "Re-baseline due date or reassign capacity immediately to clear overdue task.",
    "R2": "Escalate blocker to PM/owner and track resolution plan in daily stand-up.",
    "R3": "Check progress daily and split remaining scope or add support before due date.",
    "R4": "Unblock or expedite prerequisite task to protect downstream deliverables.",
    "R5": "Review milestone scope and resolve blocked/overdue prerequisite tasks.",
    "R6": "Assign a target due_date during sprint/milestone planning.",
}


def _parse_date(val: Any) -> date | None:
    if not val:
        return None
    if isinstance(val, date) and not isinstance(val, datetime):
        return val
    if isinstance(val, datetime):
        return val.date()
    return date.fromisoformat(str(val)[:10])


def list_risks(actor: Actor, project_id: str) -> list[dict[str, Any]]:
    """Return project risks (Technical Team / PM only)."""
    require(actor, "risk.read", project_id=project_id)
    repo = get_repo()
    return repo.select("project_risks", where={"project_id": project_id}, order_by="-created_at")


def update_risk(
    actor: Actor,
    risk_id: str,
    *,
    mitigation: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    """Update risk mitigation wording or status."""
    repo = get_repo()
    risk = repo.get("project_risks", risk_id)
    if risk is None:
        raise NotFound(f"Risk '{risk_id}' not found.")
    require(actor, "risk.calculate", entity_project_id=risk["project_id"])

    changes: dict[str, Any] = {"updated_at": utc_now_iso()}
    if mitigation is not None:
        changes["mitigation"] = str(mitigation).strip()
    if status is not None:
        if status not in RISK_STATUSES:
            raise ValidationError(f"Invalid risk status '{status}'.")
        changes["status"] = status
    return repo.update("project_risks", risk_id, changes)


def calculate_project_risks(
    actor: Actor,
    project_id: str,
    *,
    today: date | None = None,
) -> list[dict[str, Any]]:
    """Evaluate R1-R6 deterministically, deduplicate per task, update existing Open rows, auto-resolve cleared risks."""
    require(actor, "risk.calculate", project_id=project_id)
    repo = get_repo()
    proj = repo.get("projects", project_id)
    if proj is None:
        raise NotFound(f"Project '{project_id}' not found.")

    ref_today = today or datetime.now(timezone.utc).date()
    now = utc_now_iso()

    tasks = repo.select("tasks", where={"project_id": project_id})
    milestones = repo.select("milestones", where={"project_id": project_id})
    task_map = {t["id"]: t for t in tasks}
    deps = (
        repo.select("task_dependencies", where={"task_id": ("in", list(task_map.keys()))})
        if tasks
        else []
    )
    downstream_map: dict[str, list[str]] = {}
    prereq_map: dict[str, list[str]] = {}
    for d in deps:
        downstream_map.setdefault(d["depends_on_task_id"], []).append(d["task_id"])
        prereq_map.setdefault(d["task_id"], []).append(d["depends_on_task_id"])

    # Evaluate task-level rules R1, R2, R3, R4, R6
    task_findings: dict[str, list[tuple[str, str, str]]] = {}
    for t in tasks:
        if t["status"] == "Done":
            continue
        tid = t["id"]
        due = _parse_date(t.get("due_date"))
        prio = t.get("priority", "Medium")
        findings: list[tuple[str, str, str]] = []

        is_overdue = due is not None and due < ref_today
        is_blocked = t["status"] == "Blocked"

        # R1: overdue and not Done
        if is_overdue:
            sev = "Critical" if prio in {"Critical", "High"} else "High"
            findings.append(("R1", sev, f"R1: Overdue (due {due.isoformat()} < {ref_today.isoformat()}, priority {prio})"))

        # R2: Blocked
        if is_blocked:
            btxt = t.get("blocker_text") or "No blocker reason recorded"
            findings.append(("R2", "High", f"R2: Task Blocked ({btxt})"))

        # R3: High/Critical, due <= 3 days, progress < 70
        if prio in {"High", "Critical"} and due is not None:
            days_left = (due - ref_today).days
            if 0 <= days_left <= 3 and int(t.get("progress", 0)) < 70:
                findings.append(
                    ("R3", "Medium", f"R3: {prio} task due in {days_left} day(s) ({due.isoformat()}) with progress {t.get('progress', 0)}% < 70%")
                )

        # R4: Overdue/blocked prerequisite with >= 1 downstream task
        downstream_ids = downstream_map.get(tid, [])
        if (is_overdue or is_blocked) and len(downstream_ids) >= 1:
            ds_titles = ", ".join(task_map[d]["title"] for d in downstream_ids if d in task_map)
            findings.append(
                ("R4", "High", f"R4: Prerequisite is {'Blocked' if is_blocked else 'Overdue'} impacting {len(downstream_ids)} downstream task(s): {ds_titles}")
            )

        # R6: High/Critical task with no due_date
        if prio in {"High", "Critical"} and due is None:
            findings.append(("R6", "Low", f"R6: {prio} priority task has no due_date set (planning risk)"))

        if findings:
            task_findings[tid] = findings

    # Evaluate R5 at milestone level
    milestone_findings: dict[str, str] = {}
    for ms in milestones:
        ms_id = ms["id"]
        ms_tasks = [t for t in tasks if t.get("milestone_id") == ms_id]
        ms_due = _parse_date(ms.get("due_date"))
        reasons: list[str] = []
        for t in ms_tasks:
            tdue = _parse_date(t.get("due_date"))
            if t["status"] == "Blocked":
                reasons.append(f"task '{t['title']}' is Blocked")
            elif t["status"] != "Done" and tdue is not None and tdue < ref_today:
                reasons.append(f"task '{t['title']}' is overdue ({tdue.isoformat()})")
            elif t["status"] != "Done" and ms_due is not None and ms_due < ref_today:
                reasons.append(f"task '{t['title']}' incomplete past milestone due date ({ms_due.isoformat()})")
            # Also check incomplete/blocked/overdue prerequisite tasks of tasks in this milestone
            for pid in prereq_map.get(t["id"], []):
                pt = task_map.get(pid)
                if pt and pt["status"] != "Done":
                    pdue = _parse_date(pt.get("due_date"))
                    if pt["status"] == "Blocked":
                        reasons.append(f"prerequisite '{pt['title']}' for '{t['title']}' is Blocked")
                    elif pdue is not None and pdue < ref_today:
                        reasons.append(f"prerequisite '{pt['title']}' for '{t['title']}' is overdue")
                    else:
                        reasons.append(f"prerequisite '{pt['title']}' for '{t['title']}' is incomplete ({pt['status']})")
        if reasons and ms["status"] != "Done":
            milestone_findings[ms_id] = f"R5: Milestone '{ms['name']}' at risk because " + "; ".join(dict.fromkeys(reasons))
            if ms["status"] != "At Risk":
                repo.update("milestones", ms_id, {"status": "At Risk", "updated_at": now})

    # Reconcile existing risks (dedup + update Open/Mitigating + auto-resolve cleared)
    existing_risks = repo.select("project_risks", where={"project_id": project_id})
    existing_task_risks: dict[str, list[dict[str, Any]]] = {}
    existing_ms_risks: dict[str, list[dict[str, Any]]] = {}
    for r in existing_risks:
        if r.get("task_id"):
            existing_task_risks.setdefault(r["task_id"], []).append(r)
        elif r.get("milestone_id"):
            existing_ms_risks.setdefault(r["milestone_id"], []).append(r)

    # Reconcile task risks (one risk row per task)
    all_task_ids = set(task_findings.keys()) | set(existing_task_risks.keys())
    for tid in all_task_ids:
        findings = task_findings.get(tid)
        rows = existing_task_risks.get(tid, [])
        active_rows = [r for r in rows if r["status"] in {"Open", "Mitigating"}]
        if not findings:
            for r in active_rows:
                repo.update("project_risks", r["id"], {"status": "Resolved", "updated_at": now})
            continue

        # Sort findings by severity desc, then rule_code asc
        findings_sorted = sorted(findings, key=lambda x: (-SEVERITY_RANK[x[1]], x[0]))
        top_code, top_sev, _ = findings_sorted[0]
        other_codes = [f[0] for f in findings_sorted[1:]]
        evidence = " | ".join(f[2] for f in findings_sorted)
        if other_codes:
            evidence = f"Triggered: {', '.join([top_code] + other_codes)} — " + evidence
        t_title = task_map[tid]["title"]
        title = f"{top_code}: {t_title}"

        # Prefer matching active row (rule_code + task_id, or any active row for this task to preserve 1 row/task)
        primary = next((r for r in active_rows if r["rule_code"] == top_code), active_rows[0] if active_rows else None)
        if primary is not None:
            repo.update(
                "project_risks",
                primary["id"],
                {
                    "title": title,
                    "severity": top_sev,
                    "rule_code": top_code,
                    "evidence": evidence,
                    "mitigation": primary.get("mitigation") or DEFAULT_MITIGATIONS[top_code],
                    "updated_at": now,
                },
            )
            for extra in active_rows:
                if extra["id"] != primary["id"]:
                    repo.update("project_risks", extra["id"], {"status": "Resolved", "updated_at": now})
        else:
            repo.insert(
                "project_risks",
                {
                    "id": new_uuid(),
                    "project_id": project_id,
                    "task_id": tid,
                    "milestone_id": task_map[tid].get("milestone_id"),
                    "title": title,
                    "severity": top_sev,
                    "rule_code": top_code,
                    "evidence": evidence,
                    "mitigation": DEFAULT_MITIGATIONS[top_code],
                    "status": "Open",
                    "created_at": now,
                    "updated_at": now,
                },
            )

    # Reconcile milestone R5 risks
    all_ms_ids = set(milestone_findings.keys()) | set(existing_ms_risks.keys())
    ms_map = {m["id"]: m for m in milestones}
    for ms_id in all_ms_ids:
        ev = milestone_findings.get(ms_id)
        rows = existing_ms_risks.get(ms_id, [])
        active_rows = [r for r in rows if r["status"] in {"Open", "Mitigating"}]
        if not ev:
            for r in active_rows:
                repo.update("project_risks", r["id"], {"status": "Resolved", "updated_at": now})
            continue
        title = f"R5: Milestone At Risk — {ms_map[ms_id]['name']}"
        if active_rows:
            primary = active_rows[0]
            repo.update(
                "project_risks",
                primary["id"],
                {
                    "title": title,
                    "severity": "Medium",
                    "rule_code": "R5",
                    "evidence": ev,
                    "mitigation": primary.get("mitigation") or DEFAULT_MITIGATIONS["R5"],
                    "updated_at": now,
                },
            )
            for extra in active_rows[1:]:
                repo.update("project_risks", extra["id"], {"status": "Resolved", "updated_at": now})
        else:
            repo.insert(
                "project_risks",
                {
                    "id": new_uuid(),
                    "project_id": project_id,
                    "task_id": None,
                    "milestone_id": ms_id,
                    "title": title,
                    "severity": "Medium",
                    "rule_code": "R5",
                    "evidence": ev,
                    "mitigation": DEFAULT_MITIGATIONS["R5"],
                    "status": "Open",
                    "created_at": now,
                    "updated_at": now,
                },
            )

    final_risks = repo.select("project_risks", where={"project_id": project_id}, order_by="-created_at")
    _log_activity_raw(
        project_id=project_id,
        actor_role=actor.role.value,
        action="risks_calculated",
        entity_type="project_risk",
        entity_id=project_id,
        details={
            "open_count": sum(1 for r in final_risks if r["status"] != "Resolved"),
            "resolved_count": sum(1 for r in final_risks if r["status"] == "Resolved"),
        },
        repo=repo,
    )
    return final_risks
