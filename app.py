"""Project Nexus AI — Overview."""
from __future__ import annotations

import streamlit as st

from services import projects, risks, tasks, visibility
from services.auth import Role
from services.errors import NexusError
from ui_shared import render_sidebar

st.set_page_config(page_title="Overview — Project Nexus AI", layout="wide")

st.title("Overview")
st.caption("Project Nexus AI — From customer requirements to technical delivery.")

actor, projs, db_mode = render_sidebar()

if db_mode == "unavailable":
    st.info("Database is unavailable. Use the sidebar option to start a temporary local demo database, or restore Supabase connectivity.")
    st.stop()

if not actor.project_id:
    st.info("No project selected. Open **ClientPulse AI** to submit a project brief, or **Manager Dashboard** to seed demo data.")
    col1, col2 = st.columns(2)
    with col1:
        st.page_link("pages/1_ClientPulse.py", label="Open ClientPulse AI", use_container_width=True)
    with col2:
        st.page_link("pages/4_How_It_Works.py", label="How It Works", use_container_width=True)
    st.stop()

try:
    proj = projects.get_project(actor, actor.project_id)
except NexusError as exc:
    st.error(str(exc))
    st.stop()

st.subheader(f"{proj['name']} — {proj['client_name']}")
st.caption(proj.get("business_objective") or proj.get("description") or "Active project workspace.")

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
    c4.metric("Pending Clarifications", len(ctx["pending_clarifications"]))

    if ctx["project"].get("approval_reason") and ctx["project"]["approval_status"] == "Rejected":
        st.warning(f"Approval feedback: {ctx['project']['approval_reason']}")

    col_left, col_right = st.columns(2)
    with col_left:
        st.markdown("#### Pending Clarifications")
        if not ctx["pending_clarifications"]:
            st.info("No pending clarification questions.")
        else:
            for item in ctx["pending_clarifications"]:
                st.write(f"- {item['q']}")
    with col_right:
        st.markdown("#### Latest Project Updates")
        published = [u for u in ctx["updates"] if u.get("visibility") == "customer" or u.get("kind") in {"update", "customer_message", "customer_reply"}]
        if not published:
            st.info("No customer-visible updates yet.")
        else:
            for u in published[:4]:
                st.write(f"- **{u['author_role']}**: {u['text']}")

    st.divider()
    st.markdown("#### Shortcuts")
    s1, s2 = st.columns(2)
    with s1:
        st.page_link("pages/1_ClientPulse.py", label="Go to ClientPulse AI (Briefs, Clarifications & Q&A)")
    with s2:
        st.page_link("pages/4_How_It_Works.py", label="How It Works")
else:
    try:
        t_list = tasks.get_tasks(actor, actor.project_id)
        r_list = risks.list_risks(actor, actor.project_id)
        cust_updates = projects.list_customer_updates(actor, actor.project_id)
    except NexusError as exc:
        st.error(str(exc))
        st.stop()

    done_cnt = sum(1 for t in t_list if t["status"] == "Done")
    blocked_cnt = sum(1 for t in t_list if t["status"] == "Blocked")
    open_risks = sum(1 for r in r_list if r["status"] != "Resolved")
    clars = (proj.get("requirements") or {}).get("clarifications") or []
    pending_clars = [c for c in clars if not str(c.get("a", "")).strip()]

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Status / Approval", f"{proj['status']} / {proj['approval_status']}")
    c2.metric("Task Completion", f"{done_cnt} / {len(t_list)}")
    c3.metric("Open Risks", open_risks)
    c4.metric("Blocked Tasks", blocked_cnt)

    col_left, col_right = st.columns(2)
    with col_left:
        st.markdown("#### Pending Customer Clarifications")
        if not pending_clars:
            st.info("No pending clarification questions.")
        else:
            for c in pending_clars:
                st.write(f"- {c['q']}")
    with col_right:
        st.markdown("#### Latest Customer-Visible Updates")
        if not cust_updates:
            st.info("No customer-visible updates yet.")
        else:
            for u in cust_updates[:4]:
                st.write(f"- **{u['author_role']}**: {u['text']}")

    st.divider()
    st.markdown("#### Shortcuts")
    s1, s2, s3 = st.columns(3)
    with s1:
        if actor.role == Role.PM:
            st.page_link("pages/1_ClientPulse.py", label="Go to ClientPulse AI")
        else:
            st.caption("ClientPulse AI is for Customer & PM roles.")
    with s2:
        st.page_link("pages/2_DevFlow.py", label="Go to DevFlow AI")
    with s3:
        if actor.role == Role.PM:
            st.page_link("pages/3_Manager.py", label="Go to Manager Dashboard")
        else:
            st.page_link("pages/4_How_It_Works.py", label="How It Works")
