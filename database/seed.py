"""Idempotent database seed script for Project Nexus AI."""
from __future__ import annotations

import sys
import uuid
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from services.activity import _log_activity_raw
from services.auth import Actor, Role
from services.db import Repository, get_repo, set_repo_override, utc_now_iso
from services.risks import calculate_project_risks

SEED_NAMESPACE = uuid.UUID("a3e7f4b2-5d19-4c88-9e21-100000000001")


def _sid(name: str) -> str:
    return str(uuid.uuid5(SEED_NAMESPACE, name))


SEED_PROJECT_ID = _sid("project:northstar-sharepoint")


def seed_database(repo: Repository | None = None) -> dict[str, int]:
    """Seed the Northstar Healthcare demo project idempotently using Role.SYSTEM."""
    active_repo = repo or get_repo()
    prev_override = None
    if repo is not None:
        from services import db as db_mod

        prev_override = db_mod._repo_override
        set_repo_override(repo)

    try:
        existing = active_repo.get("projects", SEED_PROJECT_ID)
        if existing is not None:
            return {
                "projects": active_repo.count("projects"),
                "milestones": active_repo.count("milestones"),
                "tasks": active_repo.count("tasks"),
                "task_dependencies": active_repo.count("task_dependencies"),
                "project_updates": active_repo.count("project_updates"),
                "project_risks": active_repo.count("project_risks"),
            }

        now = utc_now_iso()
        system_actor = Actor(Role.SYSTEM, SEED_PROJECT_ID)

        project_row = {
            "id": SEED_PROJECT_ID,
            "name": "SharePoint Document Management Implementation",
            "client_name": "Northstar Healthcare",
            "description": (
                "Centralized clinical and administrative document repository with role-based permissions, "
                "metadata taxonomy, version history, and audit-ready retention workflows."
            ),
            "business_objective": (
                "Replace fragmented shared drives with a governed, searchable document management hub "
                "supporting compliance audits and faster clinical policy retrieval."
            ),
            "requirements": {
                "scope": [
                    "Information architecture & metadata taxonomy",
                    "Role-based access control & department sites",
                    "Document upload, versioning, and retention tagging",
                    "Enterprise search & audit trail reporting",
                ],
                "features": [
                    "SSO & RBAC permission groups",
                    "Managed metadata & content types",
                    "Bulk document upload & storage migration",
                    "Full-text and metadata search",
                    "Audit log & compliance export",
                ],
                "deliverables": [
                    "Architecture & governance blueprint",
                    "Configured document libraries & permissions",
                    "Search & audit reporting views",
                    "Admin handover guide & UAT sign-off",
                ],
                "constraints": [
                    "HIPAA-aligned access segregation between clinical and HR folders",
                    "Zero downtime during legacy file cutover",
                ],
                "duration_text": "30 days",
                "stakeholders": [
                    "VP of Clinical Operations",
                    "Compliance Officer",
                    "IT Security Lead",
                ],
                "assumptions": [
                    "Client identity provider (Entra ID) is available for SSO testing",
                    "Sample document taxonomy provided by Week 1",
                ],
                "missing_info": [
                    "Exact retention period (years) for archived clinical SOPs",
                ],
                "clarifications": [
                    {
                        "q": "Should external auditors receive time-boxed read-only links or named guest accounts?",
                        "a": "Named guest accounts with 30-day expiry.",
                    },
                    {
                        "q": "What is the required retention period for archived clinical SOP documents?",
                        "a": "",
                    },
                ],
            },
            "status": "Active",
            "approval_status": "Approved",
            "approval_reason": None,
            "approved_by_role": Role.PM.value,
            "approved_at": now,
            "start_date": None,
            "target_date": None,
            "created_at": now,
            "updated_at": now,
        }
        active_repo.insert("projects", project_row)

        m1 = _sid("ms:discovery")
        m2 = _sid("ms:core-build")
        m3 = _sid("ms:search-audit")
        m4 = _sid("ms:uat-handover")

        milestones = [
            {
                "id": m1,
                "project_id": SEED_PROJECT_ID,
                "name": "M1: Discovery & Governance Blueprint",
                "description": "Taxonomy, permissions matrix, and architecture sign-off.",
                "due_date": "2026-12-01",
                "status": "Done",
                "customer_visible": True,
                "created_at": now,
                "updated_at": now,
            },
            {
                "id": m2,
                "project_id": SEED_PROJECT_ID,
                "name": "M2: Core Libraries & Access Controls",
                "description": "Site provisioning, RBAC groups, and upload pipelines.",
                "due_date": "2026-12-08",
                "status": "In Progress",
                "customer_visible": True,
                "created_at": now,
                "updated_at": now,
            },
            {
                "id": m3,
                "project_id": SEED_PROJECT_ID,
                "name": "M3: Search & Compliance Audit",
                "description": "Search refiners, retention labels, and audit export.",
                "due_date": "2026-12-15",
                "status": "Not Started",
                "customer_visible": True,
                "created_at": now,
                "updated_at": now,
            },
            {
                "id": m4,
                "project_id": SEED_PROJECT_ID,
                "name": "M4: Internal Security Hardening & Handover",
                "description": "Penetration checklist and ops runbook.",
                "due_date": "2026-12-22",
                "status": "Not Started",
                "customer_visible": False,
                "created_at": now,
                "updated_at": now,
            },
        ]
        active_repo.insert_many("milestones", milestones)

        t1 = _sid("task:1-architecture")
        t2 = _sid("task:2-auth-rbac")
        t3 = _sid("task:3-upload-storage")
        t4 = _sid("task:4-search")
        t5 = _sid("task:5-audit-export")
        t6 = _sid("task:6-taxonomy-config")
        t7 = _sid("task:7-qa-security")
        t8 = _sid("task:8-handover")

        tasks = [
            {
                "id": t1,
                "project_id": SEED_PROJECT_ID,
                "milestone_id": m1,
                "title": "Finalize SharePoint hub & site architecture",
                "description": "Document hub topology, site collections, and content type hierarchy.",
                "workstream": "architecture",
                "owner_role": "Architect",
                "priority": "High",
                "status": "Done",
                "progress": 100,
                "estimated_effort": 8,
                "effort_unit": "hours",
                "start_date": "2026-11-20",
                "due_date": "2026-11-27",
                "acceptance_criteria": ["Topology diagram approved", "Content types listed"],
                "customer_visible": True,
                "blocker_text": None,
                "blocker_at": None,
                "blocker_resolved_at": None,
                "sprint_name": "Sprint 1",
                "created_at": now,
                "updated_at": now,
            },
            {
                "id": t6,
                "project_id": SEED_PROJECT_ID,
                "milestone_id": m1,
                "title": "Define clinical & HR metadata taxonomy",
                "description": "Create managed metadata term sets for departments and document classes.",
                "workstream": "discovery",
                "owner_role": "Architect",
                "priority": "Medium",
                "status": "Done",
                "progress": 100,
                "estimated_effort": 6,
                "effort_unit": "hours",
                "start_date": "2026-11-21",
                "due_date": "2026-11-28",
                "acceptance_criteria": ["Term store CSV validated", "Department tags mapped"],
                "customer_visible": True,
                "blocker_text": None,
                "blocker_at": None,
                "blocker_resolved_at": None,
                "sprint_name": "Sprint 1",
                "created_at": now,
                "updated_at": now,
            },
            {
                "id": t2,
                "project_id": SEED_PROJECT_ID,
                "milestone_id": m2,
                "title": "Configure SSO & RBAC permission groups",
                "description": "Bind Entra ID security groups to Clinical, HR, and Auditor site permissions.",
                "workstream": "permissions",
                "owner_role": "Backend Dev",
                "priority": "Critical",
                "status": "Blocked",
                "progress": 35,
                "estimated_effort": 10,
                "effort_unit": "hours",
                "start_date": "2026-11-28",
                "due_date": "2026-11-30",
                "acceptance_criteria": ["Least-privilege matrix verified", "Cross-department denial tested"],
                "customer_visible": True,
                "blocker_text": "Waiting on client IT Security to provision Entra ID test security groups.",
                "blocker_at": now,
                "blocker_resolved_at": None,
                "sprint_name": "Sprint 1",
                "created_at": now,
                "updated_at": now,
            },
            {
                "id": t3,
                "project_id": SEED_PROJECT_ID,
                "milestone_id": m2,
                "title": "Build document library upload & versioning pipeline",
                "description": "Configure libraries, major/minor versioning, and bulk ingestion script.",
                "workstream": "upload/storage",
                "owner_role": "Backend Dev",
                "priority": "High",
                "status": "To Do",
                "progress": 0,
                "estimated_effort": 12,
                "effort_unit": "hours",
                "start_date": "2026-12-03",
                "due_date": "2026-12-08",
                "acceptance_criteria": ["500 sample files ingested", "Version history preserved"],
                "customer_visible": True,
                "blocker_text": None,
                "blocker_at": None,
                "blocker_resolved_at": None,
                "sprint_name": "Sprint 1",
                "created_at": now,
                "updated_at": now,
            },
            {
                "id": t4,
                "project_id": SEED_PROJECT_ID,
                "milestone_id": m3,
                "title": "Configure enterprise search schema & refiners",
                "description": "Map crawled properties to managed properties for department and SOP filters.",
                "workstream": "search",
                "owner_role": "Frontend Dev",
                "priority": "High",
                "status": "To Do",
                "progress": 0,
                "estimated_effort": 8,
                "effort_unit": "hours",
                "start_date": "2026-12-09",
                "due_date": "2026-12-13",
                "acceptance_criteria": ["Search returns filtered clinical SOPs under 1s"],
                "customer_visible": True,
                "blocker_text": None,
                "blocker_at": None,
                "blocker_resolved_at": None,
                "sprint_name": "Sprint 2",
                "created_at": now,
                "updated_at": now,
            },
            {
                "id": t5,
                "project_id": SEED_PROJECT_ID,
                "milestone_id": m3,
                "title": "Implement audit trail & compliance export",
                "description": "Enable audit log retention and CSV compliance reporting.",
                "workstream": "audit",
                "owner_role": "Backend Dev",
                "priority": "High",
                "status": "In Progress",
                "progress": 45,
                "estimated_effort": 8,
                "effort_unit": "hours",
                "start_date": "2026-12-01",
                "due_date": None,
                "acceptance_criteria": ["Access/download events logged", "CSV export matches schema"],
                "customer_visible": False,
                "blocker_text": None,
                "blocker_at": None,
                "blocker_resolved_at": None,
                "sprint_name": "Sprint 2",
                "created_at": now,
                "updated_at": now,
            },
            {
                "id": t7,
                "project_id": SEED_PROJECT_ID,
                "milestone_id": m4,
                "title": "Run security & permission boundary QA suite",
                "description": "Verify negative access cases across clinical, HR, and guest roles.",
                "workstream": "QA/security",
                "owner_role": "QA",
                "priority": "High",
                "status": "In Progress",
                "progress": 30,
                "estimated_effort": 8,
                "effort_unit": "hours",
                "start_date": "2026-12-02",
                "due_date": "2026-12-18",
                "acceptance_criteria": ["Zero unauthorized read/write paths"],
                "customer_visible": False,
                "blocker_text": None,
                "blocker_at": None,
                "blocker_resolved_at": None,
                "sprint_name": "Sprint 2",
                "created_at": now,
                "updated_at": now,
            },
            {
                "id": t8,
                "project_id": SEED_PROJECT_ID,
                "milestone_id": m4,
                "title": "Deliver admin runbook & go-live handover",
                "description": "Conduct admin training session and finalize operations playbook.",
                "workstream": "deployment/handover",
                "owner_role": "DevOps",
                "priority": "Medium",
                "status": "To Do",
                "progress": 0,
                "estimated_effort": 6,
                "effort_unit": "hours",
                "start_date": "2026-12-19",
                "due_date": "2026-12-22",
                "acceptance_criteria": ["Runbook signed off by client IT"],
                "customer_visible": False,
                "blocker_text": None,
                "blocker_at": None,
                "blocker_resolved_at": None,
                "sprint_name": "Sprint 2",
                "created_at": now,
                "updated_at": now,
            },
        ]
        active_repo.insert_many("tasks", tasks)

        deps = [
            {"id": _sid("dep:t2-t1"), "task_id": t2, "depends_on_task_id": t1},
            {"id": _sid("dep:t3-t2"), "task_id": t3, "depends_on_task_id": t2},
            {"id": _sid("dep:t4-t3"), "task_id": t4, "depends_on_task_id": t3},
        ]
        active_repo.insert_many("task_dependencies", deps)

        updates = [
            {
                "id": _sid("upd:1"),
                "project_id": SEED_PROJECT_ID,
                "author_role": Role.PM.value,
                "kind": "update",
                "text": "Milestone 1 (Discovery & Governance Blueprint) is complete and signed off.",
                "visibility": "customer",
                "created_at": "2026-11-28T10:00:00+00:00",
            },
            {
                "id": _sid("upd:2"),
                "project_id": SEED_PROJECT_ID,
                "author_role": Role.PM.value,
                "kind": "update",
                "text": "Core library build and identity permission mapping are underway for Milestone 2.",
                "visibility": "customer",
                "created_at": "2026-12-01T14:00:00+00:00",
            },
            {
                "id": _sid("upd:3"),
                "project_id": SEED_PROJECT_ID,
                "author_role": Role.CUSTOMER.value,
                "kind": "customer_message",
                "text": "Confirmed guest auditor access should expire after 30 days.",
                "visibility": "customer",
                "created_at": "2026-12-01T16:00:00+00:00",
            },
            {
                "id": _sid("upd:internal-canary"),
                "project_id": SEED_PROJECT_ID,
                "author_role": Role.TECH.value,
                "kind": "internal_note",
                "text": "INTERNAL-ONLY-TEST-947: Escalate Entra group delay in internal engineering stand-up.",
                "visibility": "internal",
                "created_at": "2026-12-02T08:00:00+00:00",
            },
        ]
        active_repo.insert_many("project_updates", updates)

        calculate_project_risks(system_actor, SEED_PROJECT_ID)
        _log_activity_raw(
            project_id=SEED_PROJECT_ID,
            actor_role=Role.SYSTEM.value,
            action="database_seeded",
            entity_type="project",
            entity_id=SEED_PROJECT_ID,
            details={"seed": "northstar_healthcare"},
            repo=active_repo,
        )
        return {
            "projects": active_repo.count("projects"),
            "milestones": active_repo.count("milestones"),
            "tasks": active_repo.count("tasks"),
            "task_dependencies": active_repo.count("task_dependencies"),
            "project_updates": active_repo.count("project_updates"),
            "project_risks": active_repo.count("project_risks"),
        }
    finally:
        if repo is not None:
            set_repo_override(prev_override)


if __name__ == "__main__":
    counts = seed_database()
    print("Seed complete:", counts)
