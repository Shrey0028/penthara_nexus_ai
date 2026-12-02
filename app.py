"""Project Nexus AI — Overview & Navigation."""
from __future__ import annotations

import streamlit as st

from services import activity, projects, risks, tasks, visibility
from services.auth import Role
from services.errors import NexusError
from ui_shared import render_sidebar

st.set_page_config(page_title="Project Nexus AI", layout="wide")

st.title("Project Nexus AI")
st.caption("From customer requirements to technical delivery.")

actor, projs, db_mode = render_sidebar()

if db_mode == "unavailable":
    st.info("Database is unavailable. Use the sidebar option to start a temporary local demo database, or restore Supabase connectivity.")
    st.stop()

if not actor.project_id:
    st.info("No project selected. Go to **ClientPulse** to submit a new customer intake request, or **Manager** to seed demo data.")
    st.stop()

try:
    proj = projects.get_project(actor, actor.project_id)
except NexusError as exc:
    st.error(str(exc))
    st.stop()

st.subheader(f"{proj['name']} — {proj['client_name']}")

if actor.role == Role.CUSTOMER:
    try:
        ctx = visibility.build_customer_context(actor, actor.project_id)
    except NexusError as exc:
        st.error(str(exc))
        st.stop()
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Project Status", ctx["project"]["status"])
    c2.metric("Approval Status", ctx["project"]["approval_status"])
    c3.metric("Visible Milestones", len(ctx["milestones"]))
    c4.metric("Visible Updates", len(ctx["updates"]))
    if ctx["project"].get("approval_reason") and ctx["project"]["approval_status"] == "Rejected":
        st.warning(f"Approval feedback: {ctx['project']['approval_reason']}")
    st.info("Use **ClientPulse** in the sidebar to submit/edit project briefs, answer clarifications, or ask status questions.")
else:
    try:
        t_list = tasks.get_tasks(actor, actor.project_id)
        r_list = risks.list_risks(actor, actor.project_id)
        act_list = activity.list_activity(actor, actor.project_id, limit=15)
    except NexusError as exc:
        st.error(str(exc))
        st.stop()

    done_cnt = sum(1 for t in t_list if t["status"] == "Done")
    blocked_cnt = sum(1 for t in t_list if t["status"] == "Blocked")
    open_risks = sum(1 for r in r_list if r["status"] != "Resolved")

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Status / Approval", f"{proj['status']} / {proj['approval_status']}")
    c2.metric("Tasks Done", f"{done_cnt} / {len(t_list)}")
    c3.metric("Open Risks", open_risks)
    c4.metric("Blocked Tasks", blocked_cnt)

    st.subheader("Recent Activity")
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
