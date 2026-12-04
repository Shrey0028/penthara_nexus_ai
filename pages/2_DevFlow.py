"""DevFlow AI — Technical Team & PM Workspace."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from agents.devflow import DevFlowAgent
from services import dependencies, projects, risks, tasks
from services.auth import Role
from services.errors import NexusError
from ui_shared import render_sidebar, render_tool_trace

st.set_page_config(page_title="DevFlow AI", layout="wide")
st.title("DevFlow AI")
st.caption("Create and manage technical tasks, dependencies, blockers, rule-based risks, sprint plans, and stand-up summaries.")

actor, _, db_mode = render_sidebar()

if actor.role not in {Role.TECH, Role.PM}:
    st.info("Not available for this role.")
    st.stop()

if db_mode == "unavailable":
    st.info("Database is unavailable. Reads and writes are paused.")
    st.stop()

if not actor.project_id:
    st.info("Select a project in the sidebar to open DevFlow AI.")
    st.stop()

try:
    proj = projects.get_project(actor, actor.project_id)
except NexusError as exc:
    st.error(str(exc))
    st.stop()

if proj["approval_status"] != "Approved":
    st.warning(f"Project approval status is '{proj['approval_status']}'. Generated tasks are DRAFT only and cannot be saved until PM approves.")
elif proj["status"] == "On Hold":
    st.warning("Project is On Hold. Task generation and moving tasks to In Progress are blocked.")
elif proj["status"] == "Completed":
    st.info("Project is Completed (read-only).")

agent = DevFlowAgent()

# 1. Create and Manage Technical Tasks
st.subheader("1. Create and Manage Technical Tasks")
st.caption("Generate work-package drafts from approved requirements, review them in the table, and let the PM confirm & save.")

if st.button("Generate task drafts", key="btn_df_generate"):
    res = agent.execute_tool(actor, "generate_tasks_from_requirements", {}, st.session_state["df_trace"])
    if res["ok"]:
        st.session_state["draft_tasks"] = res["data"]["tasks"]
        st.session_state["draft_tasks_label"] = res["data"]["label"]
        st.success(f"Generated {len(res['data']['tasks'])} task drafts.")
    else:
        st.error(res["error"])

if st.session_state.get("draft_tasks"):
    st.info(st.session_state.get("draft_tasks_label", "DRAFT"))
    draft_df = pd.DataFrame(
        [
            {
                "draft_key": t.get("draft_key", f"T{i+1}"),
                "title": t.get("title", ""),
                "workstream": t.get("workstream", "architecture"),
                "owner_role": t.get("owner_role", "Backend Dev"),
                "priority": t.get("priority", "Medium"),
                "estimated_effort": float(t.get("estimated_effort", 8)),
                "depends_on": ", ".join(t.get("depends_on") or []),
                "acceptance_criteria": "; ".join(t.get("acceptance_criteria") or []),
                "description": t.get("description", ""),
            }
            for i, t in enumerate(st.session_state["draft_tasks"])
        ]
    )
    edited_df = st.data_editor(draft_df, num_rows="dynamic", width="stretch", key="df_draft_editor")

    is_pm = actor.role == Role.PM
    can_save = is_pm and proj["approval_status"] == "Approved" and proj["status"] == "Active"
    if not is_pm:
        st.caption("Confirm & save is disabled for Technical Team (PM-only action).")
    elif not can_save:
        st.caption(f"Confirm & save requires project to be Active & Approved (currently {proj['status']}/{proj['approval_status']}).")

    if st.button("Confirm & save tasks (PM only)", disabled=not can_save, key="btn_df_confirm_save"):
        payload = []
        for idx, row in edited_df.iterrows():
            payload.append(
                {
                    "draft_key": str(row.get("draft_key") or f"T{idx+1}").strip(),
                    "title": str(row.get("title") or "").strip(),
                    "workstream": str(row.get("workstream") or "architecture").strip(),
                    "owner_role": str(row.get("owner_role") or "Backend Dev").strip(),
                    "priority": str(row.get("priority") or "Medium").strip(),
                    "estimated_effort": float(row.get("estimated_effort") or 0),
                    "depends_on": [x.strip() for x in str(row.get("depends_on") or "").split(",") if x.strip()],
                    "acceptance_criteria": [x.strip() for x in str(row.get("acceptance_criteria") or "").split(";") if x.strip()],
                    "description": str(row.get("description") or "").strip(),
                }
            )
        save_res = agent.execute_tool(actor, "save_generated_tasks", {"tasks_payload": payload}, st.session_state["df_trace"])
        if save_res["ok"]:
            st.session_state["draft_tasks"] = None
            st.success(f"Saved {len(save_res['data']['tasks'])} tasks and {len(save_res['data']['dependencies'])} dependencies.")
            st.rerun()
        else:
            st.error(save_res["error"])

st.divider()

try:
    task_list = tasks.get_tasks(actor, actor.project_id)
    dep_list = dependencies.list_dependencies(actor, actor.project_id)
    risk_list = risks.list_risks(actor, actor.project_id)
    internal_notes = projects.list_internal_notes(actor, actor.project_id)
except NexusError as exc:
    st.error(str(exc))
    st.stop()

task_by_id = {t["id"]: t for t in task_list}

# 2. Task List and Task Status
st.subheader("2. Task List and Task Status")
st.caption("View saved tasks and update execution status. Moving to In Progress checks prerequisite tasks first.")

if not task_list:
    st.info("No saved tasks yet.")
else:
    st.dataframe(
        [
            {
                "Title": t["title"],
                "Workstream": t["workstream"],
                "Owner Role": t["owner_role"],
                "Priority": t["priority"],
                "Status": t["status"],
                "Progress %": t["progress"],
                "Effort": f"{t['estimated_effort']} {t['effort_unit']}",
                "Due Date": t.get("due_date") or "—",
                "Customer Visible": t["customer_visible"],
                "Blocker": t.get("blocker_text") or "",
            }
            for t in task_list
        ],
        width="stretch",
    )

    with st.form("df_update_status_form"):
        st.markdown("**Update Task Status**")
        sel_tid = st.selectbox(
            "Task",
            options=[t["id"] for t in task_list],
            format_func=lambda tid: f"{task_by_id[tid]['title']} [{task_by_id[tid]['status']}]",
        )
        new_status = st.selectbox("New Status", ["Backlog", "To Do", "In Progress", "Blocked", "In Review", "Done"])
        new_prog = st.slider("Progress %", 0, 100, int(task_by_id[sel_tid]["progress"]))
        status_note = st.text_input("Note / Blocker text (required for Blocked)")
        pm_override = st.checkbox("PM override incomplete prerequisites", value=False, disabled=(actor.role != Role.PM))
        upd_btn = st.form_submit_button("Update status")
    if upd_btn:
        try:
            res = tasks.update_task_status(
                actor,
                sel_tid,
                new_status,
                progress=new_prog,
                note=status_note or None,
                blocker_text=status_note or None,
                override=pm_override,
            )
            if not res.get("moved", True):
                st.warning(res.get("warning", "Task status was not moved."))
            else:
                if res.get("warning"):
                    st.warning(res["warning"])
                st.success(f"Updated '{res['task']['title']}' to {res['task']['status']}.")
                st.rerun()
        except NexusError as exc:
            st.error(str(exc))

st.divider()

# 3. Dependencies
st.subheader("3. Dependencies")
st.caption("Prerequisite links between tasks and downstream impact traversal (BFS).")

if not dep_list:
    st.info("No task dependencies defined.")
else:
    for d in dep_list:
        t_child = task_by_id.get(d["task_id"], {}).get("title", d["task_id"])
        t_par = task_by_id.get(d["depends_on_task_id"], {}).get("title", d["depends_on_task_id"])
        st.write(f"- **{t_child}** depends on **{t_par}**")

if task_list:
    inspect_tid = st.selectbox(
        "Inspect downstream impact for task",
        options=[t["id"] for t in task_list],
        format_func=lambda tid: task_by_id[tid]["title"],
        key="df_downstream_sel",
    )
    if st.button("Check downstream dependencies", key="btn_df_downstream"):
        ds_res = agent.execute_tool(actor, "get_downstream_dependencies", {"task_id": inspect_tid}, st.session_state["df_trace"])
        if ds_res["ok"]:
            if not ds_res["data"]:
                st.info("No downstream tasks depend on this task.")
            else:
                st.warning("Downstream tasks: " + ", ".join(x["title"] for x in ds_res["data"]))
        else:
            st.error(ds_res["error"])

st.divider()

# 4. Blockers & Internal Notes
st.subheader("4. Blockers and Internal Notes")
st.caption("Flag blocked tasks to see downstream impact, and record internal-only engineering notes (never visible to customers).")

col_b1, col_b2 = st.columns(2)
with col_b1:
    if task_list:
        with st.form("df_block_form"):
            st.markdown("**Flag Task Blocked**")
            blk_tid = st.selectbox(
                "Task to Block",
                options=[t["id"] for t in task_list],
                format_func=lambda tid: f"{task_by_id[tid]['title']} [{task_by_id[tid]['status']}]",
                key="blk_task_sel",
            )
            blk_text = st.text_input("Blocker reason")
            blk_btn = st.form_submit_button("Mark Blocked")
        if blk_btn:
            res = agent.execute_tool(
                actor,
                "add_task_blocker",
                {"task_id": blk_tid, "text": blk_text},
                st.session_state["df_trace"],
            )
            if res["ok"]:
                ds = res["data"]["downstream_tasks"]
                ms = res["data"]["affected_milestones"]
                st.success(
                    f"Task marked Blocked. Downstream tasks affected: {len(ds)}; Milestones affected: {len(ms)}."
                )
                if ds:
                    st.warning("Downstream impacted tasks: " + ", ".join(d["title"] for d in ds))
                st.rerun()
            else:
                st.error(res["error"])

with col_b2:
    with st.form("df_internal_note_form"):
        st.markdown("**Add Internal Note**")
        note_task = st.selectbox(
            "Related task (optional)",
            options=[""] + [t["id"] for t in task_list],
            format_func=lambda tid: "Project-wide note" if tid == "" else task_by_id[tid]["title"],
        )
        note_txt = st.text_area("Internal note", height=80)
        note_btn = st.form_submit_button("Add internal note")
    if note_btn:
        res = agent.execute_tool(
            actor,
            "add_internal_note",
            {"text": note_txt, "task_id": note_task or None},
            st.session_state["df_trace"],
        )
        if res["ok"]:
            st.success("Internal note saved.")
            st.rerun()
        else:
            st.error(res["error"])

if not internal_notes:
    st.info("No internal notes yet.")
else:
    st.dataframe(
        [{"Time": n["created_at"], "Role": n["author_role"], "Note": n["text"]} for n in internal_notes],
        width="stretch",
    )

st.divider()

# 5. Risk Register
st.subheader("5. Risk Register")
st.caption("Rule-based detection (R1–R6) — not a predictive model. Evaluates overdue tasks, blockers, due-soon low progress, and missing dates.")

if st.button("Run risk analysis", key="btn_df_risks"):
    r_res = agent.execute_tool(actor, "calculate_project_risks", {}, st.session_state["df_trace"])
    if r_res["ok"]:
        st.success(f"Risk analysis complete ({len(r_res['data'])} record(s)).")
        st.rerun()
    else:
        st.error(r_res["error"])

if not risk_list:
    st.info("No risks calculated yet.")
else:
    st.dataframe(
        [
            {
                "Rule": r["rule_code"],
                "Severity": r["severity"],
                "Status": r["status"],
                "Title": r["title"],
                "Evidence": r["evidence"],
                "Mitigation": r["mitigation"],
            }
            for r in risk_list
        ],
        width="stretch",
    )

st.divider()

# 6. Sprint Planning & 7. Stand-up Summary
col_s1, col_s2 = st.columns(2)
with col_s1:
    st.subheader("6. Sprint Planning")
    st.caption("Deterministic priority-and-dependency packing within hour capacity.")
    cap = st.number_input("Sprint capacity (hours)", min_value=1, max_value=500, value=40, step=4)
    if st.button("Generate sprint plan", key="btn_df_sprint"):
        s_res = agent.execute_tool(actor, "generate_sprint_plan", {"capacity": float(cap)}, st.session_state["df_trace"])
        if s_res["ok"]:
            plan = s_res["data"]
            st.success(f"Packed {len(plan['selected_tasks'])} task(s) ({plan['used_effort']}/{plan['capacity']}h).")
            for w in plan["warnings"]:
                st.warning(w)
            if plan["selected_tasks"]:
                st.dataframe(
                    [{"Title": t["title"], "Priority": t["priority"], "Status": t["status"], "Effort": t["estimated_effort"]} for t in plan["selected_tasks"]],
                    width="stretch",
                )
            else:
                st.info("No open tasks fit within capacity.")
        else:
            st.error(s_res["error"])

with col_s2:
    st.subheader("7. Stand-up Summary")
    st.caption("Current task snapshot generated from saved tasks, risks, and internal notes.")
    if st.button("Generate daily stand-up", key="btn_df_standup"):
        st_res = agent.execute_tool(actor, "generate_daily_standup", {}, st.session_state["df_trace"])
        if st_res["ok"]:
            st.markdown(st_res["data"]["standup"])
            st.caption(f"Response source: {st_res['data']['mode']}")
        else:
            st.error(st_res["error"])

render_tool_trace(st.session_state["df_trace"])
