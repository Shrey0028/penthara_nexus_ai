"""ClientPulse AI — Customer & PM Portal."""
from __future__ import annotations

import streamlit as st

from agents.clientpulse import ClientPulseAgent
from services import projects, visibility
from services.auth import Actor, Role
from services.errors import NexusError
from ui_shared import render_sidebar, render_tool_trace

st.set_page_config(page_title="ClientPulse AI", layout="wide")
st.title("ClientPulse AI")
st.caption("Customer intake, clarifications, and customer-visible status updates.")

actor, _, db_mode = render_sidebar()

if actor.role not in {Role.CUSTOMER, Role.PM}:
    st.info("Not available for this role.")
    st.stop()

if db_mode == "unavailable":
    st.info("Database is unavailable. Reads/writes are paused.")
    st.stop()

agent = ClientPulseAgent()

# 1. New Project Intake
st.subheader("1. New Project Intake")
with st.form("cp_extract_form"):
    raw_request = st.text_area(
        "Paste customer request",
        placeholder="e.g., Build a SharePoint Document Management hub for Northstar Healthcare in 30 days with SSO, permissions, upload, and search.",
        height=110,
    )
    extract_btn = st.form_submit_button("Extract brief")

if extract_btn:
    if not raw_request.strip():
        st.error("Please paste a customer request before extracting.")
    else:
        res = agent.execute_tool(
            Actor(actor.role, None),
            "extract_project_brief",
            {"text": raw_request},
            st.session_state["cp_trace"],
        )
        if res["ok"]:
            st.session_state["extracted_brief"] = res["data"]
            st.success(f"Brief extracted ({res['data'].get('extraction_mode', 'rule-based')}). Review and save below.")
        else:
            st.error(res["error"])

extracted = st.session_state.get("extracted_brief")
if extracted:
    with st.form("cp_save_brief_form"):
        st.markdown("**Review & Edit Extracted Brief**")
        b_name = st.text_input("Project Name", value=extracted.get("project_name", "Not specified"))
        b_client = st.text_input("Client Name", value=extracted.get("client_name", "Not specified"))
        b_desc = st.text_area("Description", value=extracted.get("description", ""))
        b_obj = st.text_input("Business Objective", value=extracted.get("business_objective", "Not specified"))
        b_dur = st.text_input("Duration (text only)", value=extracted.get("duration_text", "Not specified"))
        b_feat = st.text_input("Features (comma-separated)", value=", ".join(extracted.get("features") or []))
        b_scope = st.text_input("Scope (comma-separated)", value=", ".join(extracted.get("scope") or []))
        b_constraints = st.text_input("Constraints (comma-separated)", value=", ".join(extracted.get("constraints") or []))
        b_qs = st.text_area(
            "Clarifying Questions (one per line)",
            value="\n".join(extracted.get("clarifying_questions") or []),
        )
        save_brief_btn = st.form_submit_button("Save project brief (Intake / Pending)")

    if save_brief_btn:
        brief_payload = {
            "project_name": b_name,
            "client_name": b_client,
            "description": b_desc,
            "business_objective": b_obj,
            "duration_text": b_dur,
            "features": [x.strip() for x in b_feat.split(",") if x.strip()],
            "scope": [x.strip() for x in b_scope.split(",") if x.strip()],
            "constraints": [x.strip() for x in b_constraints.split(",") if x.strip()],
            "deliverables": extracted.get("deliverables") or [],
            "stakeholders": extracted.get("stakeholders") or [],
            "assumptions": extracted.get("assumptions") or [],
            "missing_info": extracted.get("missing_info") or [],
            "clarifying_questions": [q.strip() for q in b_qs.splitlines() if q.strip()],
        }
        create_res = agent.execute_tool(
            Actor(actor.role, None),
            "create_project_from_brief",
            {"brief": brief_payload},
            st.session_state["cp_trace"],
        )
        if create_res["ok"]:
            st.session_state["selected_project_id"] = create_res["data"]["id"]
            st.session_state["extracted_brief"] = None
            st.success(f"Saved project '{create_res['data']['name']}' in Intake/Pending state.")
            st.rerun()
        else:
            st.error(create_res["error"])

st.divider()

if not actor.project_id:
    st.info("Select or create a project to view status, clarifications, and customer Q&A.")
    render_tool_trace(st.session_state["cp_trace"])
    st.stop()

try:
    ctx = visibility.build_customer_context(actor, actor.project_id)
    proj_full = projects.get_project(actor, actor.project_id)
except NexusError as exc:
    st.error(str(exc))
    st.stop()

proj_ctx = ctx["project"]
st.subheader(f"2. Project Brief & Approval — {proj_ctx['name']}")
c1, c2, c3 = st.columns(3)
c1.metric("Status", proj_ctx["status"])
c2.metric("Approval", proj_ctx["approval_status"])
c3.metric("Duration", proj_ctx["duration_text"])

if proj_ctx.get("approval_reason"):
    st.warning(f"Approval feedback (PM): {proj_ctx['approval_reason']}")

if proj_ctx["approval_status"] in {"Pending", "Rejected"}:
    with st.form("cp_edit_existing_brief"):
        ed_name = st.text_input("Project Name", value=proj_ctx["name"])
        ed_desc = st.text_area("Description", value=proj_ctx.get("description", ""))
        ed_obj = st.text_input("Business Objective", value=proj_ctx.get("business_objective", ""))
        ed_dur = st.text_input("Duration (text)", value=proj_ctx.get("duration_text", "Not specified"))
        save_ed = st.form_submit_button("Update brief")
    if save_ed:
        try:
            reqs = dict(proj_full.get("requirements") or {})
            reqs["duration_text"] = ed_dur
            projects.edit_brief(
                actor,
                actor.project_id,
                {"name": ed_name, "description": ed_desc, "business_objective": ed_obj, "requirements": reqs},
            )
            st.success("Brief updated.")
            st.rerun()
        except NexusError as exc:
            st.error(str(exc))

if proj_ctx["approval_status"] == "Rejected":
    if st.button("Resubmit brief for PM approval", key="btn_resubmit"):
        try:
            projects.transition_project(actor, actor.project_id, "resubmit")
            st.success("Project resubmitted for approval (Pending).")
            st.rerun()
        except NexusError as exc:
            st.error(str(exc))

# 3. Clarifications
st.subheader("3. Clarifications")
all_clars = (proj_full.get("requirements") or {}).get("clarifications") or []
if not all_clars:
    st.info("No clarification questions on this project.")
else:
    for idx, item in enumerate(all_clars):
        q_text = item.get("q", "")
        a_text = item.get("a", "")
        with st.form(f"clar_form_{idx}"):
            st.write(f"**Q{idx + 1}:** {q_text}")
            ans_input = st.text_input("Your answer", value=a_text, key=f"clar_ans_{idx}")
            save_clar = st.form_submit_button("Save answer")
        if save_clar:
            res = agent.execute_tool(
                actor,
                "save_clarification",
                {"question": q_text, "answer": ans_input},
                st.session_state["cp_trace"],
            )
            if res["ok"]:
                st.success("Clarification saved.")
                st.rerun()
            else:
                st.error(res["error"])

# 4. Customer-visible Milestones & Tasks
st.subheader("4. Customer-Visible Progress")
if ctx["milestones"]:
    st.dataframe(ctx["milestones"], width="stretch")
else:
    st.info("No customer-visible milestones yet.")

if ctx["tasks"]:
    st.dataframe(ctx["tasks"], width="stretch")
else:
    st.info("No customer-visible tasks yet.")

# 5. Status Q&A Chat
st.subheader("5. Status Q&A (ClientPulse AI)")
with st.form("cp_qa_form"):
    user_q = st.text_input("Ask about project status, milestones, or next steps", placeholder="What's the current status?")
    ask_btn = st.form_submit_button("Ask ClientPulse AI")

if ask_btn:
    if not user_q.strip():
        st.error("Please enter a question.")
    else:
        run_res = agent.run(user_q.strip(), actor)
        st.session_state["cp_trace"].extend(run_res["tool_trace"])
        # Ensure Q&A is logged to customer message history even if LLM answered directly without calling save_customer_message
        saved_in_trace = any(t.get("tool") == "save_customer_message" and t.get("ok") for t in run_res["tool_trace"])
        if not saved_in_trace:
            agent.execute_tool(
                actor,
                "save_customer_message",
                {"msg": user_q.strip(), "reply": run_res["answer"]},
                st.session_state["cp_trace"],
            )
        st.session_state["cp_chat_history"].append(
            {"q": user_q.strip(), "a": run_res["answer"], "mode": run_res["mode"]}
        )
        st.rerun()

for turn in reversed(st.session_state["cp_chat_history"]):
    with st.chat_message("user"):
        st.write(turn["q"])
    with st.chat_message("assistant"):
        st.write(turn["a"])
        st.caption(f"Mode: {turn['mode']}")

# 6. Customer Update Draft (never auto-stored)
st.subheader("6. Customer Update Draft")
if st.button("Request customer update draft", key="btn_cp_draft"):
    d_res = agent.execute_tool(actor, "generate_customer_update", {}, st.session_state["cp_trace"])
    if d_res["ok"]:
        st.session_state["cp_update_draft"] = d_res["data"]["draft"]
        st.info("Draft generated (not saved to project updates until published by PM).")
    else:
        st.error(d_res["error"])

if st.session_state.get("cp_update_draft"):
    edited_draft = st.text_area(
        "Update draft (preview — not stored)",
        value=st.session_state["cp_update_draft"],
        height=130,
        disabled=(actor.role != Role.PM),
    )
    if actor.role == Role.PM:
        if st.button("Publish update (PM only)", key="btn_cp_publish"):
            try:
                projects.publish_customer_update(actor, actor.project_id, edited_draft)
                st.session_state["cp_update_draft"] = ""
                st.success("Customer update published.")
                st.rerun()
            except NexusError as exc:
                st.error(str(exc))

# 7. Customer-visible Message & Update History
st.subheader("7. Published Updates & Customer Messages")
if not ctx["updates"]:
    st.info("No customer-visible updates or messages yet.")
else:
    st.dataframe(ctx["updates"], width="stretch")

render_tool_trace(st.session_state["cp_trace"])
