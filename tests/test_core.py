"""Core test suite covering §9 tests 1-11."""
from __future__ import annotations

import inspect
import os
import uuid
from datetime import date, datetime, timezone

import pytest

from agents.clientpulse import (
    ClientPulseAgent,
    ExtractedBrief,
    build_clientpulse_prompt,
    extract_project_brief,
)
from agents.devflow import DevFlowAgent
from config import DB_BADGES, AppConfig
from database.seed import SEED_PROJECT_ID, seed_database
from services import activity, dependencies, llm, projects, risks, tasks, visibility
from services.auth import PERMISSIONS, Actor, Role, require
from services.db import (
    SqliteRepo,
    SupabaseRepo,
    new_uuid,
    reset_temp_repo,
    resolve_db_state,
    set_repo_override,
    utc_now_iso,
)
from services.errors import (
    ConflictError,
    DatabaseUnavailable,
    InvalidTransition,
    PermissionDenied,
    ValidationError,
)


@pytest.fixture()
def repo():
    r = SqliteRepo(":memory:")
    set_repo_override(r, "sqlite_local")
    yield r
    set_repo_override(None)


def _make_approved_project(repo: SqliteRepo, name: str = "Test Project") -> dict:
    pm = Actor(Role.PM, None)
    proj = projects.create_project(pm, name=name, client_name="Acme Corp")
    pm_bound = Actor(Role.PM, proj["id"])
    return projects.transition_project(pm_bound, proj["id"], "approve")


def _run_db_contract(target_repo) -> None:
    pid = new_uuid()
    now = utc_now_iso()
    created = target_repo.insert(
        "projects",
        {
            "id": pid,
            "name": "Contract Project",
            "client_name": "Contract Client",
            "description": "Desc",
            "business_objective": "Obj",
            "requirements": {"scope": ["A"], "clarifications": [{"q": "Q1", "a": ""}]},
            "status": "Active",
            "approval_status": "Approved",
            "approval_reason": None,
            "approved_by_role": "Project Manager",
            "approved_at": now,
            "start_date": "2026-12-01",
            "target_date": "2026-12-30",
            "created_at": now,
            "updated_at": now,
        },
    )
    assert isinstance(uuid.UUID(created["id"]), uuid.UUID)
    assert isinstance(created["requirements"], dict)
    assert created["requirements"]["scope"] == ["A"]
    assert created["start_date"] == "2026-12-01"
    assert datetime.fromisoformat(created["created_at"]).tzinfo is not None

    tid1 = new_uuid()
    tid2 = new_uuid()
    inserted_tasks = target_repo.insert_many(
        "tasks",
        [
            {
                "id": tid1,
                "project_id": pid,
                "milestone_id": None,
                "title": "Task 1",
                "description": "",
                "workstream": "architecture",
                "owner_role": "Architect",
                "priority": "High",
                "status": "To Do",
                "progress": 10,
                "estimated_effort": 4,
                "effort_unit": "hours",
                "start_date": "2026-12-01",
                "due_date": "2026-12-10",
                "acceptance_criteria": ["AC1"],
                "customer_visible": True,
                "blocker_text": None,
                "blocker_at": None,
                "blocker_resolved_at": None,
                "sprint_name": None,
                "created_at": now,
                "updated_at": now,
            },
            {
                "id": tid2,
                "project_id": pid,
                "milestone_id": None,
                "title": "Task 2",
                "description": "",
                "workstream": "auth",
                "owner_role": "Backend Dev",
                "priority": "Medium",
                "status": "To Do",
                "progress": 0,
                "estimated_effort": 6,
                "effort_unit": "hours",
                "start_date": None,
                "due_date": None,
                "acceptance_criteria": [],
                "customer_visible": False,
                "blocker_text": None,
                "blocker_at": None,
                "blocker_resolved_at": None,
                "sprint_name": None,
                "created_at": now,
                "updated_at": now,
            },
        ],
    )
    assert len(inserted_tasks) == 2
    by_id = {t["id"]: t for t in inserted_tasks}
    assert isinstance(by_id[tid1]["customer_visible"], bool) and by_id[tid1]["customer_visible"] is True
    assert isinstance(by_id[tid2]["customer_visible"], bool) and by_id[tid2]["customer_visible"] is False
    assert isinstance(by_id[tid1]["acceptance_criteria"], list) and by_id[tid1]["acceptance_criteria"] == ["AC1"]

    # where with IN
    in_rows = target_repo.select("tasks", where={"id": ("in", [tid1, tid2])})
    assert len(in_rows) == 2
    assert target_repo.select("tasks", where={"id": ("in", [])}) == []

    # FK violation
    with pytest.raises(ValidationError):
        target_repo.insert(
            "milestones",
            {
                "id": new_uuid(),
                "project_id": new_uuid(),
                "name": "Orphan",
                "description": "",
                "due_date": None,
                "status": "Not Started",
                "customer_visible": False,
                "created_at": now,
                "updated_at": now,
            },
        )

    # CHECK violation: bad enum
    with pytest.raises(ValidationError):
        target_repo.insert(
            "projects",
            {
                "id": new_uuid(),
                "name": "Bad Enum",
                "client_name": "C",
                "description": "",
                "business_objective": "",
                "requirements": {},
                "status": "Bogus",
                "approval_status": "Pending",
                "created_at": now,
                "updated_at": now,
            },
        )

    # CHECK violation: progress 150
    with pytest.raises(ValidationError):
        target_repo.update("tasks", tid1, {"progress": 150})

    # CHECK violation: project invariant (Active without Approved)
    with pytest.raises(ValidationError):
        target_repo.insert(
            "projects",
            {
                "id": new_uuid(),
                "name": "Invariant Broken",
                "client_name": "C",
                "description": "",
                "business_objective": "",
                "requirements": {},
                "status": "Active",
                "approval_status": "Pending",
                "created_at": now,
                "updated_at": now,
            },
        )

    # Duplicate dependency -> ConflictError
    target_repo.insert("task_dependencies", {"id": new_uuid(), "task_id": tid2, "depends_on_task_id": tid1})
    with pytest.raises(ConflictError):
        target_repo.insert("task_dependencies", {"id": new_uuid(), "task_id": tid2, "depends_on_task_id": tid1})

    target_repo.delete("projects", {"id": pid})


# 1. DB contract
def test_1_db_contract_sqlite(repo):
    _run_db_contract(repo)


def test_1_db_contract_supabase():
    if os.environ.get("RUN_SUPABASE_TESTS") != "1":
        pytest.skip("RUN_SUPABASE_TESTS!=1; skipping live Supabase contract test")
    url = os.environ["SUPABASE_URL"]
    key = os.environ["SUPABASE_KEY"]
    sb = SupabaseRepo(url, key)
    _run_db_contract(sb)


# 2. Risk rules R1-R6, dedup, auto-resolve
def test_2_risk_rules_dedup_and_autoresolve(repo):
    proj = _make_approved_project(repo)
    pid = proj["id"]
    pm = Actor(Role.PM, pid)
    today = date(2026, 12, 2)

    ms = projects.create_milestone(pm, pid, name="M1", due_date="2026-12-10", customer_visible=True)
    saved = tasks.save_generated_tasks(
        pm,
        pid,
        [
            {
                "draft_key": "T1",
                "title": "Overdue High Prereq",
                "priority": "High",
                "status": "In Progress",
                "progress": 20,
                "due_date": "2026-11-30",
                "milestone_id": ms["id"],
            },
            {
                "draft_key": "T2",
                "title": "Blocked Task",
                "priority": "Medium",
                "status": "To Do",
                "due_date": "2026-12-15",
                "depends_on": ["T1"],
                "milestone_id": ms["id"],
            },
            {
                "draft_key": "T3",
                "title": "Due Soon Low Progress",
                "priority": "Critical",
                "status": "To Do",
                "progress": 10,
                "due_date": "2026-12-04",
            },
            {
                "draft_key": "T4",
                "title": "No Due Date High",
                "priority": "High",
                "status": "To Do",
                "due_date": None,
            },
        ],
    )
    t_map = {t["title"]: t for t in saved["tasks"]}
    tasks.block_task(pm, t_map["Blocked Task"]["id"], "Waiting for vendor token")

    found = risks.calculate_project_risks(pm, pid, today=today)
    open_risks = [r for r in found if r["status"] == "Open"]

    # T1 triggers R1 (Critical) + R4 (High) -> deduped to 1 row with Critical and both codes in evidence
    r_t1 = [r for r in open_risks if r["task_id"] == t_map["Overdue High Prereq"]["id"]]
    assert len(r_t1) == 1
    assert r_t1[0]["severity"] == "Critical"
    assert r_t1[0]["rule_code"] == "R1"
    assert "R4" in r_t1[0]["evidence"]

    # T2 triggers R2 (High)
    r_t2 = [r for r in open_risks if r["task_id"] == t_map["Blocked Task"]["id"]]
    assert len(r_t2) == 1
    assert r_t2[0]["rule_code"] == "R2" and r_t2[0]["severity"] == "High"

    # T3 triggers R3 (Medium)
    r_t3 = [r for r in open_risks if r["task_id"] == t_map["Due Soon Low Progress"]["id"]]
    assert len(r_t3) == 1
    assert r_t3[0]["rule_code"] == "R3" and r_t3[0]["severity"] == "Medium"

    # T4 triggers R6 (Low)
    r_t4 = [r for r in open_risks if r["task_id"] == t_map["No Due Date High"]["id"]]
    assert len(r_t4) == 1
    assert r_t4[0]["rule_code"] == "R6" and r_t4[0]["severity"] == "Low"

    # R5 milestone At Risk
    r_ms = [r for r in open_risks if r["milestone_id"] == ms["id"] and r["task_id"] is None]
    assert len(r_ms) == 1 and r_ms[0]["rule_code"] == "R5" and r_ms[0]["severity"] == "Medium"
    assert repo.get("milestones", ms["id"])["status"] == "At Risk"

    # Re-run does not duplicate
    found_again = risks.calculate_project_risks(pm, pid, today=today)
    assert len(found_again) == len(found)

    # Clear R6 by assigning due_date far in future -> auto-resolved
    tasks.edit_task(pm, t_map["No Due Date High"]["id"], {"due_date": "2026-12-30"})
    after = risks.calculate_project_risks(pm, pid, today=today)
    r_t4_after = [r for r in after if r["task_id"] == t_map["No Due Date High"]["id"]]
    assert len(r_t4_after) == 1 and r_t4_after[0]["status"] == "Resolved"


# 3. Dependencies
def test_3_dependencies_traversal_and_rejections(repo):
    proj = _make_approved_project(repo)
    pid = proj["id"]
    pm = Actor(Role.PM, pid)
    saved = tasks.save_generated_tasks(
        pm,
        pid,
        [{"title": "A"}, {"title": "B"}, {"title": "C"}],
    )
    a, b, c = saved["tasks"]

    dependencies.add_dependency(pm, b["id"], a["id"])
    dependencies.add_dependency(pm, c["id"], b["id"])

    downstream = dependencies.get_downstream_dependencies(pm, a["id"])
    assert [t["id"] for t in downstream] == [b["id"], c["id"]]

    # Self-dep
    with pytest.raises(ValidationError):
        dependencies.add_dependency(pm, a["id"], a["id"])
    # Duplicate
    with pytest.raises(ConflictError):
        dependencies.add_dependency(pm, b["id"], a["id"])
    # Cycle: A depends on C (C -> B -> A -> C)
    with pytest.raises(ValidationError):
        dependencies.add_dependency(pm, a["id"], c["id"])


# 4. Task rules
def test_4_task_status_rules_and_override(repo):
    proj = _make_approved_project(repo)
    pid = proj["id"]
    pm = Actor(Role.PM, pid)
    tech = Actor(Role.TECH, pid)
    saved = tasks.save_generated_tasks(
        pm,
        pid,
        [
            {"draft_key": "P", "title": "Prereq", "status": "To Do"},
            {"draft_key": "D", "title": "Dependent", "status": "Backlog", "depends_on": ["P"]},
        ],
    )
    prereq, dep = saved["tasks"]

    # Invalid move: Backlog -> In Progress directly
    with pytest.raises(InvalidTransition):
        tasks.update_task_status(tech, dep["id"], "In Progress")

    # Valid: Backlog -> To Do
    res = tasks.update_task_status(tech, dep["id"], "To Do")
    assert res["moved"] is True

    # Blocked requires text
    with pytest.raises(ValidationError):
        tasks.update_task_status(tech, prereq["id"], "Blocked", note="   ")

    # Prerequisite warning when Prereq not Done
    warn_res = tasks.update_task_status(tech, dep["id"], "In Progress")
    assert warn_res["moved"] is False
    assert "Prereq" in warn_res["warning"]
    assert repo.get("tasks", dep["id"])["status"] == "To Do"

    # Tech cannot pass override=True
    with pytest.raises(PermissionDenied):
        tasks.update_task_status(tech, dep["id"], "In Progress", override=True)

    # PM can override=True and it logs
    ov_res = tasks.update_task_status(pm, dep["id"], "In Progress", override=True)
    assert ov_res["moved"] is True
    assert ov_res["task"]["status"] == "In Progress"
    assert "override" in ov_res["warning"].lower()

    # Done forces progress = 100
    tasks.update_task_status(tech, prereq["id"], "In Progress", progress=30)
    tasks.update_task_status(tech, prereq["id"], "In Review", progress=80)
    done_res = tasks.update_task_status(tech, prereq["id"], "Done", progress=50)
    assert done_res["task"]["progress"] == 100

    # Reopen Done is PM-only
    with pytest.raises(PermissionDenied):
        tasks.update_task_status(tech, prereq["id"], "In Progress")
    reopened = tasks.update_task_status(pm, prereq["id"], "In Progress")
    assert reopened["task"]["status"] == "In Progress"


# 5. Brief schema & malformed LLM fallback
def test_5_brief_schema_and_malformed_llm_fallback(repo, monkeypatch):
    brief_missing = ExtractedBrief.model_validate({"project_name": "Demo"})
    assert brief_missing.client_name == "Not specified"
    assert brief_missing.duration_text == "Not specified"
    assert brief_missing.description == "Not specified"
    assert brief_missing.features == []

    class FakeChoice:
        def __init__(self, content):
            self.message = type("Msg", (), {"content": content})()

    class FakeCompletions:
        def create(self, **kwargs):
            return type("Resp", (), {"choices": [FakeChoice("{not valid json!!!")]})()

    class FakeClient:
        chat = type("Chat", (), {"completions": FakeCompletions()})()

    monkeypatch.setattr(llm, "_get_client", lambda: (FakeClient(), AppConfig(None, None, ":memory:", "fake-key", "m")))
    cust = Actor(Role.CUSTOMER, None)
    out = extract_project_brief(cust, "Need an intranet portal for Acme Corp in 30 days with SSO and search.")
    assert out["extraction_mode"] == "Rule-based fallback"
    assert out["duration_text"] == "30 days"
    assert out["project_name"] != "Not specified"


# 6. Privacy canary (visibility context + built ClientPulse prompt)
def test_6_privacy_canary_context(repo):
    seed_database(repo)
    cust = Actor(Role.CUSTOMER, SEED_PROJECT_ID)
    ctx = visibility.build_customer_context(cust, SEED_PROJECT_ID)
    serialized = str(ctx)
    assert "INTERNAL-ONLY-TEST-947" not in serialized
    assert "Entra ID test security groups" not in serialized
    assert len(ctx["tasks"]) > 0
    for t in ctx["tasks"]:
        assert set(t.keys()) == {"id", "title", "status", "progress", "due_date"}

    prompt, _ = build_clientpulse_prompt(cust, "What is the current status?")
    assert "INTERNAL-ONLY-TEST-947" not in prompt
    assert "Entra ID test security groups" not in prompt


# 7. Seed idempotency
def test_7_seed_idempotency(repo):
    c1 = seed_database(repo)
    c2 = seed_database(repo)
    assert c1 == c2
    assert c1["projects"] == 1
    assert c1["tasks"] == 8
    assert 3 <= c1["milestones"] <= 4


# 8. Lifecycle §4.2
def test_8_project_lifecycle_all_transitions_and_guards(repo):
    cust = Actor(Role.CUSTOMER, None)
    proj = projects.create_project(cust, name="Lifecycle", client_name="Northstar")
    pid = proj["id"]
    cust_p = Actor(Role.CUSTOMER, pid)
    pm = Actor(Role.PM, pid)
    tech = Actor(Role.TECH, pid)

    # Cannot jump directly to hold/complete from Intake/Pending
    for bad_act in ("hold", "resume", "complete", "reopen_brief", "reopen_completed", "resubmit"):
        with pytest.raises(InvalidTransition):
            projects.transition_project(pm, pid, bad_act, reason="test")

    # Reject requires reason
    with pytest.raises(ValidationError):
        projects.transition_project(pm, pid, "reject", reason="  ")
    rejected = projects.transition_project(pm, pid, "reject", reason="Need security details")
    assert (rejected["status"], rejected["approval_status"]) == ("Intake", "Rejected")

    # Cannot resubmit before editing brief
    with pytest.raises(InvalidTransition):
        projects.transition_project(cust_p, pid, "resubmit")

    projects.edit_brief(cust_p, pid, {"description": "Added HIPAA security details"})
    resub = projects.transition_project(cust_p, pid, "resubmit")
    assert (resub["status"], resub["approval_status"]) == ("Intake", "Pending")

    approved = projects.transition_project(pm, pid, "approve")
    assert (approved["status"], approved["approval_status"]) == ("Active", "Approved")

    # Brief edit blocked when Approved
    with pytest.raises(InvalidTransition):
        projects.edit_brief(cust_p, pid, {"description": "Unauthorized edit"})

    # Add task, check complete blocked while open
    saved = tasks.save_generated_tasks(pm, pid, [{"title": "Only Task", "status": "To Do"}])
    tid = saved["tasks"][0]["id"]
    with pytest.raises(InvalidTransition) as exc_info:
        projects.transition_project(pm, pid, "complete")
    assert "Only Task" in str(exc_info.value)

    # Hold blocks task generation and In Progress
    held = projects.transition_project(pm, pid, "hold", reason="Client budget pause")
    assert (held["status"], held["approval_status"]) == ("On Hold", "Approved")
    with pytest.raises(InvalidTransition):
        tasks.save_generated_tasks(pm, pid, [{"title": "Blocked Gen"}])
    with pytest.raises(InvalidTransition):
        tasks.update_task_status(tech, tid, "In Progress")
    # Notes & blockers still allowed on On Hold
    projects.add_internal_note(tech, pid, "Note while on hold")
    tasks.block_task(tech, tid, "On hold dependency")

    # Reopen brief from On Hold -> On Hold / Pending, then approve -> Active / Approved
    reopened_brief = projects.transition_project(pm, pid, "reopen_brief", reason="Scope change")
    assert (reopened_brief["status"], reopened_brief["approval_status"]) == ("On Hold", "Pending")
    with pytest.raises(InvalidTransition):
        tasks.save_generated_tasks(pm, pid, [{"title": "Still Pending"}])
    reapproved = projects.transition_project(pm, pid, "approve")
    assert (reapproved["status"], reapproved["approval_status"]) == ("Active", "Approved")

    # Hold -> Resume
    projects.transition_project(pm, pid, "hold", reason="Short pause")
    resumed = projects.transition_project(pm, pid, "resume")
    assert (resumed["status"], resumed["approval_status"]) == ("Active", "Approved")

    # Finish task -> complete -> read-only -> reopen_completed
    tasks.update_task_status(tech, tid, "In Progress")
    tasks.update_task_status(tech, tid, "In Review")
    tasks.update_task_status(tech, tid, "Done")
    completed = projects.transition_project(pm, pid, "complete")
    assert (completed["status"], completed["approval_status"]) == ("Completed", "Approved")

    with pytest.raises(InvalidTransition):
        tasks.update_task_status(pm, tid, "In Progress")
    with pytest.raises(InvalidTransition):
        projects.add_internal_note(pm, pid, "Cannot write when completed")

    reopened_comp = projects.transition_project(pm, pid, "reopen_completed", reason="Follow-up fix")
    assert (reopened_comp["status"], reopened_comp["approval_status"]) == ("Active", "Approved")


# 9. Authorization matrix + cross-project isolation + missing actor + denial log
def test_9_authorization_matrix_and_isolation(repo):
    # Table-driven PERMISSIONS verification against §8.2
    expected_customer = {
        "project.create", "project.list", "project.read_summary", "brief.edit",
        "clarification.answer", "message.send", "update.draft", "context.customer",
        "update.read_customer", "project.resubmit",
    }
    expected_tech = {
        "project.list", "project.read_summary", "update.read_customer",
        "task.read", "dependency.read", "risk.read", "risk.calculate",
        "sprint.plan", "standup.generate", "activity.read",
        "note.read_internal", "note.add_internal", "task.generate_draft",
        "task.update_status", "task.block",
    }
    expected_pm = set(PERMISSIONS.keys())

    pid = new_uuid()
    for action, allowed_roles in PERMISSIONS.items():
        for role, expected_set in [
            (Role.CUSTOMER, expected_customer),
            (Role.TECH, expected_tech),
            (Role.PM, expected_pm),
        ]:
            actor = Actor(role, pid)
            if action in expected_set:
                require(actor, action, project_id=pid)
            else:
                with pytest.raises(PermissionDenied):
                    require(actor, action, project_id=pid)

    # Real service calls with two projects A and B
    p_a = _make_approved_project(repo, "Project A")
    p_b = _make_approved_project(repo, "Project B")
    pm_b = Actor(Role.PM, p_b["id"])
    b_tasks = tasks.save_generated_tasks(pm_b, p_b["id"], [{"title": "Secret B Task"}])
    b_task_id = b_tasks["tasks"][0]["id"]

    cust_a = Actor(Role.CUSTOMER, p_a["id"])
    tech_a = Actor(Role.TECH, p_a["id"])
    pm_a = Actor(Role.PM, p_a["id"])

    # Customer denied on internal reads/writes
    for fn in (
        lambda: tasks.get_tasks(cust_a, p_a["id"]),
        lambda: risks.list_risks(cust_a, p_a["id"]),
        lambda: projects.list_internal_notes(cust_a, p_a["id"]),
        lambda: activity.list_activity(cust_a, p_a["id"]),
    ):
        with pytest.raises(PermissionDenied):
            fn()

    # Tech denied on PM-only calls
    with pytest.raises(PermissionDenied):
        projects.transition_project(tech_a, p_a["id"], "hold", reason="nope")
    with pytest.raises(PermissionDenied):
        tasks.save_generated_tasks(tech_a, p_a["id"], [{"title": "Illegal"}])

    # Cross-project isolation: actor bound to A cannot touch task of B
    with pytest.raises(PermissionDenied):
        tasks.get_task(pm_a, b_task_id)
    with pytest.raises(PermissionDenied):
        tasks.update_task_status(tech_a, b_task_id, "In Progress")

    # Denial writes an activity log row
    denials = repo.select("activity_logs", where={"action": "permission_denied"})
    assert len(denials) >= 5

    # Every public service function requires `actor` as first arg without default
    for mod in (projects, tasks, dependencies, risks, visibility, activity):
        for fname, fn in inspect.getmembers(mod, inspect.isfunction):
            if fname.startswith("_") or fn.__module__ != mod.__name__:
                continue
            if fname in {"normalize_requirements", "validate_dependency_graph"}:
                continue
            sig = inspect.signature(fn)
            params = list(sig.parameters.values())
            assert params and params[0].name == "actor", f"{mod.__name__}.{fname} must take actor first"
            assert params[0].default is inspect.Parameter.empty, f"{mod.__name__}.{fname} actor must have no default"
            with pytest.raises(TypeError):
                fn()  # type: ignore[call-arg]


# 10. Agent executor
def test_10_agent_executor_security_and_traces(repo):
    seed_database(repo)
    p_other = _make_approved_project(repo, "Other Project")

    cp = ClientPulseAgent()
    df = DevFlowAgent()

    cust = Actor(Role.CUSTOMER, SEED_PROJECT_ID)
    tech = Actor(Role.TECH, SEED_PROJECT_ID)

    # Empty registries for disallowed roles
    assert cp.get_role_tools(tech) == []
    assert df.get_role_tools(cust) == []

    # JSON schemas never expose actor/role/project_id
    for schema in cp.get_tool_schemas(cust) + df.get_tool_schemas(tech):
        props = schema["function"]["parameters"]["properties"]
        assert "actor" not in props
        assert "role" not in props
        assert "project_id" not in props

    # Model-supplied role/project_id args are ignored (bound to SEED_PROJECT_ID, not p_other)
    trace: list[dict] = []
    res = cp.execute_tool(
        cust,
        "get_customer_context",
        {"role": "Project Manager", "project_id": p_other["id"], "actor": "fake"},
        trace,
    )
    assert res["ok"] is True
    assert res["data"]["project"]["id"] == SEED_PROJECT_ID
    ignored_logs = repo.select("activity_logs", where={"action": "ignored_model_args"})
    assert len(ignored_logs) >= 1

    # Service errors surface as {ok: False} in trace without crashing
    err_res = df.execute_tool(
        tech,
        "add_task_blocker",
        {"task_id": "nonexistent-task-id", "text": "Blocked"},
        trace,
    )
    assert err_res["ok"] is False
    assert trace[-1]["ok"] is False
    assert "NotFound" in trace[-1]["result_summary"]

    # Tech calling PM-only save_generated_tasks fails cleanly in trace
    denied = df.execute_tool(tech, "save_generated_tasks", {"tasks_payload": [{"title": "X"}]}, trace)
    assert denied["ok"] is False
    assert trace[-1]["ok"] is False


# 11. DB unavailable & explicit temp demo switch
def test_11_db_unavailable_and_temp_demo(monkeypatch):
    set_repo_override(None)
    reset_temp_repo()

    class BrokenSupabase:
        def __init__(self, url, key):
            pass

        def health_check(self):
            raise DatabaseUnavailable("Connection refused")

    cfg = AppConfig(
        supabase_url="https://example.supabase.co",
        supabase_key="service-key",
        sqlite_path=":memory:",
        groq_api_key=None,
        llm_model="llama-3.3-70b-versatile",
    )

    repo_unavail, mode, badge = resolve_db_state(use_temp_demo=False, cfg=cfg, supabase_factory=BrokenSupabase)
    assert mode == "unavailable"
    assert "UNAVAILABLE" in badge
    assert badge == DB_BADGES["unavailable"]
    assert repo_unavail.select("projects") == []
    with pytest.raises(DatabaseUnavailable):
        repo_unavail.insert("projects", {"id": new_uuid(), "name": "X"})

    repo_temp, mode_t, badge_t = resolve_db_state(use_temp_demo=True, cfg=cfg, supabase_factory=BrokenSupabase, auto_seed=True)
    assert mode_t == "sqlite_temp"
    assert "TEMPORARY" in badge_t
    assert badge_t == DB_BADGES["sqlite_temp"]
    assert repo_temp.count("projects") >= 1
    reset_temp_repo()
