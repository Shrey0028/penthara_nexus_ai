"""Shared Streamlit UI helpers: sidebar, role switcher, project selector, badges, and trace viewer."""
from __future__ import annotations

from typing import Any

import streamlit as st

from config import load_config
from services import projects
from services.auth import Actor, Role
from services.db import resolve_db_state
from services.errors import NexusError

HONEST_LIMITATION = (
    "Demo role switcher — not production authentication. Any code running in this app can construct an Actor, "
    "so this proves the authorization design, not real security. Production would use Supabase Auth + Row Level Security "
    "with per-user policies."
)


def init_session_defaults() -> None:
    if "active_role" not in st.session_state:
        st.session_state["active_role"] = Role.CUSTOMER.value
    if "selected_project_id" not in st.session_state:
        st.session_state["selected_project_id"] = None
    if "use_temp_demo" not in st.session_state:
        st.session_state["use_temp_demo"] = False
    if "cp_chat_history" not in st.session_state:
        st.session_state["cp_chat_history"] = []
    if "cp_trace" not in st.session_state:
        st.session_state["cp_trace"] = []
    if "df_trace" not in st.session_state:
        st.session_state["df_trace"] = []
    if "extracted_brief" not in st.session_state:
        st.session_state["extracted_brief"] = None
    if "draft_tasks" not in st.session_state:
        st.session_state["draft_tasks"] = None
    if "draft_tasks_label" not in st.session_state:
        st.session_state["draft_tasks_label"] = ""
    if "cp_update_draft" not in st.session_state:
        st.session_state["cp_update_draft"] = ""


def _reset_role_context() -> None:
    st.session_state["cp_chat_history"] = []
    st.session_state["cp_trace"] = []
    st.session_state["df_trace"] = []
    st.session_state["cp_update_draft"] = ""


def render_sidebar() -> tuple[Actor, list[dict[str, Any]], str]:
    """Render shared sidebar with DB/LLM badges, demo role switcher, and project selector."""
    init_session_defaults()
    cfg = load_config()
    _, db_mode, db_badge = resolve_db_state(use_temp_demo=bool(st.session_state["use_temp_demo"]), cfg=cfg)

    with st.sidebar:
        st.subheader("System Mode")
        if db_mode == "unavailable":
            st.error(db_badge)
            if st.button("Use temporary local demo database", key="btn_use_temp_demo"):
                st.session_state["use_temp_demo"] = True
                st.rerun()
        elif db_mode == "sqlite_temp":
            st.warning(db_badge)
        elif db_mode == "supabase":
            st.success(db_badge)
        else:
            st.info(db_badge)

        st.caption(f"LLM: {cfg.llm_badge}")
        st.divider()

        st.subheader("Demo role switcher — not real authentication")
        role_options = [Role.CUSTOMER.value, Role.TECH.value, Role.PM.value]
        current_role_val = st.session_state["active_role"]
        if current_role_val not in role_options:
            current_role_val = Role.CUSTOMER.value

        chosen_role = st.selectbox(
            "Active Role",
            options=role_options,
            index=role_options.index(current_role_val),
            key="role_selectbox",
        )
        if chosen_role != st.session_state["active_role"]:
            st.session_state["active_role"] = chosen_role
            _reset_role_context()
            st.rerun()

        role_enum = Role(chosen_role)
        # List projects using current role (project.list is allowed for all 3 UI roles)
        projs: list[dict[str, Any]] = []
        if db_mode != "unavailable":
            try:
                projs = projects.list_projects(Actor(role_enum, None))
            except NexusError as exc:
                st.error(str(exc))

        selected_id = st.session_state.get("selected_project_id")
        if projs:
            id_list = [p["id"] for p in projs]
            if selected_id not in id_list:
                selected_id = id_list[0]
                st.session_state["selected_project_id"] = selected_id
            labels = {p["id"]: f"{p['name']} ({p['client_name']}) [{p['status']}/{p['approval_status']}]" for p in projs}
            new_pid = st.selectbox(
                "Active Project",
                options=id_list,
                index=id_list.index(selected_id),
                format_func=lambda pid: labels.get(pid, pid),
                key="project_selectbox",
            )
            if new_pid != st.session_state["selected_project_id"]:
                st.session_state["selected_project_id"] = new_pid
                _reset_role_context()
                st.rerun()
        else:
            st.session_state["selected_project_id"] = None
            st.info("No projects in database yet.")

        st.divider()
        st.caption(HONEST_LIMITATION)

    if db_mode == "unavailable":
        st.error(db_badge)
    elif db_mode == "sqlite_temp":
        st.warning(db_badge)

    actor = Actor(role_enum, st.session_state.get("selected_project_id"))
    return actor, projs, db_mode


def render_tool_trace(trace: list[dict[str, Any]]) -> None:
    """Render the Agent actions expander with tool trace records."""
    with st.expander("Agent actions", expanded=False):
        if not trace:
            st.info("No agent tool calls recorded yet in this session.")
            return
        for idx, item in enumerate(trace, 1):
            status_tag = "OK" if item.get("ok") else "FAILED"
            st.markdown(f"**{idx}. `{item.get('tool')}`** — {status_tag} ({item.get('ms', 0)} ms)")
            st.caption(f"Args: {item.get('args')} | Result: {item.get('result_summary')}")
