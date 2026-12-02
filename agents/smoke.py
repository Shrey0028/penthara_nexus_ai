"""Phase 2 smoke runner: end-to-end agent chain in fallback mode (and LLM mode if keyed)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from agents.clientpulse import ClientPulseAgent
from agents.devflow import DevFlowAgent
from config import load_config
from services import projects
from services.auth import Actor, Role
from services.db import SqliteRepo, set_repo_override


def run_smoke_chain(*, force_fallback: bool = True) -> None:
    repo = SqliteRepo(":memory:")
    set_repo_override(repo, "sqlite_local")
    try:
        cp = ClientPulseAgent()
        df = DevFlowAgent()
        trace: list[dict] = []

        # 1. Customer extracts brief & creates project
        cust_global = Actor(Role.CUSTOMER, None)
        ext = cp.execute_tool(
            cust_global,
            "extract_project_brief",
            {
                "text": (
                    "Build a SharePoint Document Hub for Northstar Healthcare in 30 days "
                    "with RBAC permissions, bulk upload, search, and audit export."
                )
            },
            trace,
        )
        assert ext["ok"], ext
        created = cp.execute_tool(cust_global, "create_project_from_brief", {"brief": ext["data"]}, trace)
        assert created["ok"], created
        pid = created["data"]["id"]

        # 2. PM approves project
        pm = Actor(Role.PM, pid)
        approved = projects.transition_project(pm, pid, "approve")
        assert approved["approval_status"] == "Approved"

        # 3. Tech generates task drafts (and fails if trying PM-only save)
        tech = Actor(Role.TECH, pid)
        drafts = df.execute_tool(tech, "generate_tasks_from_requirements", {}, trace)
        assert drafts["ok"], drafts
        denied_save = df.execute_tool(tech, "save_generated_tasks", {"tasks_payload": drafts["data"]["tasks"]}, trace)
        assert denied_save["ok"] is False

        # 4. PM confirms & saves tasks
        saved = df.execute_tool(pm, "save_generated_tasks", {"tasks_payload": drafts["data"]["tasks"]}, trace)
        assert saved["ok"], saved
        first_task_id = saved["data"]["tasks"][0]["id"]

        # 5. Tech blocks a task & runs risk analysis + internal canary note
        blocked = df.execute_tool(
            tech,
            "add_task_blocker",
            {"task_id": first_task_id, "text": "Waiting on identity tenant"},
            trace,
        )
        assert blocked["ok"], blocked
        risk_res = df.execute_tool(tech, "calculate_project_risks", {}, trace)
        assert risk_res["ok"], risk_res
        note_res = df.execute_tool(
            tech,
            "add_internal_note",
            {"text": "INTERNAL-ONLY-TEST-947 smoke canary"},
            trace,
        )
        assert note_res["ok"], note_res

        # 6. Customer checks context & asks status
        cust = Actor(Role.CUSTOMER, pid)
        ctx_res = cp.execute_tool(cust, "get_customer_context", {}, trace)
        assert ctx_res["ok"], ctx_res
        assert "INTERNAL-ONLY-TEST-947" not in json.dumps(ctx_res["data"])

        qa_res = cp.run("What is the current status?", cust, force_fallback=force_fallback)
        assert "INTERNAL-ONLY-TEST-947" not in qa_res["answer"]

        mode_label = "fallback" if force_fallback else "LLM"
        print(f"=== Smoke chain ({mode_label}) passed: {len(trace)} tool calls, QA mode={qa_res['mode']} ===")
        for i, entry in enumerate(trace, 1):
            print(f"  {i}. {entry['tool']} ok={entry['ok']} ({entry['ms']}ms) -> {entry['result_summary']}")
        print("  QA answer:", qa_res["answer"].replace("\n", " | "))
    finally:
        set_repo_override(None)


if __name__ == "__main__":
    run_smoke_chain(force_fallback=True)
    if load_config().groq_api_key:
        run_smoke_chain(force_fallback=False)
    else:
        print("GROQ_API_KEY not set; skipped live Groq smoke run.")
