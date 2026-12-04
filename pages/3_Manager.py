"""Manager Dashboard (PM only)."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from database.seed import seed_database
from services import activity, dependencies, projects, risks, tasks
from services.auth import Role
from services.errors import NexusError
from ui_shared import render_sidebar

st.set_page_config(page_title="Manager Dashboard", layout="wide")
st.title("Manager Dashboard")
st.caption("Project health, lifecycle approvals, milestone status, risk register, customer visibility, and recent activity.")

actor, _, db_mode = render_sidebar()

if actor.role != Role.PM:
    st.info("Not available for this role.")
    st.stop()

if db_mode == "unavailable":
    st.info("Database is unavailable. Reads and writes are paused.")
    st.stop()

if st.button("Seed demo data (idempotent)", key="btn_pm_seed"):
    try:
        counts = seed_database()
        st.success(f"Seed ready: {counts}")
        st.rerun()
    except NexusError as exc:
        st.error(str(exc))

if not actor.project_id:
    st.info("No project selected. Seed demo data above or create a project in ClientPulse AI.")
    st.stop()

try:
    proj = projects.get_project(actor, actor.project_id)
    task_list = tasks.get_tasks(actor, actor.project_id)
    ms_list = projects.list_milestones(actor, actor.project_id)
    dep_list = dependencies.list_dependencies(actor, actor.project_id)
    risk_list = risks.list_risks(actor, actor.project_id)
    cust_updates = projects.list_customer_updates(actor, actor.project_id)
    int_notes = projects.list_internal_notes(actor, actor.project_id)
    act_list = activity.list_activity(actor, actor.project_id, limit=20)
except NexusError as exc:
    st.error(str(exc))
    st.stop()

done_cnt = sum(1 for t in task_list if t["status"] == "Done")
blocked_cnt = sum(1 for t in task_list if t["status"] == "Blocked")
open_risks = sum(1 for r in risk_list if r["status"] != "Resolved")
resolved_risks = sum(1 for r in risk_list if r["status"] == "Resolved")

m1, m2, m3, m4, m5 = st.columns(5)
m1.metric("Project Health / Status", proj["status"])
m2.metric("Approval Status", proj["approval_status"])
m3.metric("Task Progress", f"{done_cnt} / {len(task_list)}")
m4.metric("Risks (Open / Resolved)", f"{open_risks} / {resolved_risks}")
m5.metric("Blocked Tasks", blocked_cnt)

# 1. Lifecycle Controls
st.subheader("1. Project Lifecycle Controls")
st.caption("Approve, reject, hold, resume, reopen, or complete the project. Invalid transitions are blocked.")
with st.form("pm_lifecycle_form"):
    reason_input = st.text_input("Reason (required for Reject / Hold / Reopen Brief / Reopen Completed)")
    c1, c2, c3, c4, c5, c6, c7 = st.columns(7)
    b_app = c1.form_submit_button("Approve")
    b_rej = c2.form_submit_button("Reject")
    b_hold = c3.form_submit_button("Hold")
    b_res = c4.form_submit_button("Resume")
    b_reb = c5.form_submit_button("Reopen Brief")
    b_cmp = c6.form_submit_button("Complete")
    b_rec = c7.form_submit_button("Reopen Completed")

action_map = [
    (b_app, "approve"),
    (b_rej, "reject"),
    (b_hold, "hold"),
    (b_res, "resume"),
    (b_reb, "reopen_brief"),
    (b_cmp, "complete"),
    (b_rec, "reopen_completed"),
]
for clicked, act_name in action_map:
    if clicked:
        try:
            updated_p = projects.transition_project(actor, actor.project_id, act_name, reason=reason_input or None)
            st.success(f"Transition '{act_name}' succeeded -> {updated_p['status']} / {updated_p['approval_status']}.")
            st.rerun()
        except NexusError as exc:
            st.error(str(exc))

# 2. Task Status & Milestone Status
col_c1, col_c2 = st.columns(2)
with col_c1:
    st.subheader("2. Task Progress Breakdown")
    if not task_list:
        st.info("No tasks created yet.")
    else:
        status_order = ["Backlog", "To Do", "In Progress", "Blocked", "In Review", "Done"]
        counts_df = pd.DataFrame(
            {"Count": [sum(1 for t in task_list if t["status"] == s) for s in status_order]},
            index=status_order,
        )
        st.bar_chart(counts_df)

with col_c2:
    st.subheader("3. Milestone Status")
    if not ms_list:
        st.info("No milestones created yet.")
    else:
        st.dataframe(
            [
                {
                    "Milestone": m["name"],
                    "Status": m["status"],
                    "Due Date": m.get("due_date") or "—",
                    "Customer Visible": m["customer_visible"],
                }
                for m in ms_list
            ],
            width="stretch",
        )

# 4. PM-only Task & Dependency Management
st.subheader("4. PM Task & Dependency Edits")
col_e1, col_e2 = st.columns(2)
with col_e1:
    if task_list:
        task_map = {t["id"]: t for t in task_list}
        with st.form("pm_edit_task_form"):
            st.markdown("**Edit Task Metadata**")
            et_id = st.selectbox("Select Task", [t["id"] for t in task_list], format_func=lambda x: task_map[x]["title"])
            et_prio = st.selectbox("Priority", ["Critical", "High", "Medium", "Low"], index=["Critical", "High", "Medium", "Low"].index(task_map[et_id]["priority"]))
            et_owner = st.selectbox(
                "Owner Role",
                ["Frontend Dev", "Backend Dev", "QA", "DevOps", "Architect", "PM"],
                index=["Frontend Dev", "Backend Dev", "QA", "DevOps", "Architect", "PM"].index(task_map[et_id]["owner_role"])
                if task_map[et_id]["owner_role"] in {"Frontend Dev", "Backend Dev", "QA", "DevOps", "Architect", "PM"}
                else 1,
            )
            et_due = st.text_input("Due Date (YYYY-MM-DD or blank)", value=task_map[et_id].get("due_date") or "")
            et_save = st.form_submit_button("Save task edits")
        if et_save:
            try:
                tasks.edit_task(actor, et_id, {"priority": et_prio, "owner_role": et_owner, "due_date": et_due.strip() or None})
                st.success("Task updated.")
                st.rerun()
            except NexusError as exc:
                st.error(str(exc))

with col_e2:
    if len(task_list) >= 2:
        task_map = {t["id"]: t for t in task_list}
        with st.form("pm_add_dep_form"):
            st.markdown("**Add Task Dependency**")
            d_child = st.selectbox("Task", [t["id"] for t in task_list], format_func=lambda x: task_map[x]["title"], key="pm_dep_child")
            d_parent = st.selectbox("Depends on", [t["id"] for t in task_list], format_func=lambda x: task_map[x]["title"], key="pm_dep_parent")
            d_add = st.form_submit_button("Add dependency")
        if d_add:
            try:
                dependencies.add_dependency(actor, d_child, d_parent)
                st.success("Dependency added.")
                st.rerun()
            except NexusError as exc:
                st.error(str(exc))

# 5. Customer Visibility Toggles
st.subheader("5. Customer Visibility Controls")
vc1, vc2 = st.columns(2)
with vc1:
    st.markdown("**Milestones**")
    if not ms_list:
        st.info("No milestones yet.")
    else:
        for ms in ms_list:
            new_vis = st.checkbox(f"{ms['name']} [{ms['status']}]", value=bool(ms["customer_visible"]), key=f"vis_ms_{ms['id']}")
            if new_vis != bool(ms["customer_visible"]):
                try:
                    projects.set_milestone_visibility(actor, ms["id"], new_vis)
                    st.success(f"Updated visibility for {ms['name']}.")
                    st.rerun()
                except NexusError as exc:
                    st.error(str(exc))
with vc2:
    st.markdown("**Tasks**")
    if not task_list:
        st.info("No tasks yet.")
    else:
        for t in task_list:
            new_vis = st.checkbox(f"{t['title']} [{t['status']}]", value=bool(t["customer_visible"]), key=f"vis_t_{t['id']}")
            if new_vis != bool(t["customer_visible"]):
                try:
                    tasks.set_task_visibility(actor, t["id"], new_vis)
                    st.success(f"Updated visibility for {t['title']}.")
                    st.rerun()
                except NexusError as exc:
                    st.error(str(exc))

# 6. Risk Register
st.subheader("6. Risk Register")
st.caption("Rule-based detection — not a predictive model.")
if st.button("Recalculate risks", key="btn_pm_risks"):
    try:
        risks.calculate_project_risks(actor, actor.project_id)
        st.success("Risks recalculated.")
        st.rerun()
    except NexusError as exc:
        st.error(str(exc))
if not risk_list:
    st.info("No risk entries recorded.")
else:
    st.dataframe(
        [{"Rule": r["rule_code"], "Severity": r["severity"], "Status": r["status"], "Title": r["title"], "Evidence": r["evidence"]} for r in risk_list],
        width="stretch",
    )

# 7. Pending Clarifications
st.subheader("7. Pending Clarifications")
clars = (proj.get("requirements") or {}).get("clarifications") or []
pending_clars = [c for c in clars if not str(c.get("a", "")).strip()]
if not pending_clars:
    st.info("No pending clarifications.")
else:
    for c in pending_clars:
        st.warning(f"Pending: {c['q']}")

# 8. Updates & Internal Notes
st.subheader("8. Updates and Internal Notes")
tab_cust, tab_int = st.tabs(["Customer-visible updates", "Internal notes"])
with tab_cust:
    with st.form("pm_pub_update_form"):
        pub_text = st.text_area("Publish a customer-visible update")
        pub_btn = st.form_submit_button("Publish customer update")
    if pub_btn:
        try:
            projects.publish_customer_update(actor, actor.project_id, pub_text)
            st.success("Customer update published.")
            st.rerun()
        except NexusError as exc:
            st.error(str(exc))
    if not cust_updates:
        st.info("No customer-visible updates yet.")
    else:
        st.dataframe(cust_updates, width="stretch")

with tab_int:
    with st.form("pm_add_int_note_form"):
        int_text = st.text_area("Add internal note")
        int_btn = st.form_submit_button("Save internal note")
    if int_btn:
        try:
            projects.add_internal_note(actor, actor.project_id, int_text)
            st.success("Internal note saved.")
            st.rerun()
        except NexusError as exc:
            st.error(str(exc))
    if not int_notes:
        st.info("No internal notes yet.")
    else:
        st.dataframe(int_notes, width="stretch")

# 9. Recent Activity
st.subheader("9. Recent Activity")
if not act_list:
    st.info("No activity logged for this project yet.")
else:
    st.dataframe(
        [
            {
                "Time (UTC)": a["created_at"],
                "Role": a["actor_role"],
                "Action": a["action"],
                "Entity": f"{a['entity_type']}:{a['entity_id'][:8]}",
                "Details": str(a.get("details", {})),
            }
            for a in act_list
        ],
        width="stretch",
    )
