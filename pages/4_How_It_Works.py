"""How It Works — Honest architecture and capability overview."""
from __future__ import annotations

import streamlit as st

from ui_shared import HONEST_LIMITATION, render_sidebar

st.set_page_config(page_title="How It Works — Project Nexus AI", layout="wide")
st.title("How It Works")
st.caption("An honest overview of what Project Nexus AI does, how the two agents share data, and where AI vs. deterministic rules are used.")

render_sidebar()

st.subheader("1. The Two Agents")
col1, col2 = st.columns(2)
with col1:
    st.markdown("**ClientPulse AI** (Customer & Project Manager)")
    st.write(
        "- User-triggered assistant for project intake, structured brief extraction, "
        "clarification answers, and customer-visible status Q&A.\n"
        "- Reads **only** customer-visible data via `services/visibility.py` (`build_customer_context`).\n"
        "- Never sees internal engineering notes, task blocker text, risk rows, or activity logs."
    )
with col2:
    st.markdown("**DevFlow AI** (Technical Team & Project Manager)")
    st.write(
        "- User-triggered assistant for technical task breakdown, dependency inspection, "
        "blocker impact analysis, rule-based risk detection, sprint packing, and stand-up summaries.\n"
        "- Technical Team can generate task drafts, update task status, flag blockers, and add internal notes.\n"
        "- Only the Project Manager can approve briefs, confirm & save generated tasks, or publish customer updates."
    )

st.divider()

st.subheader("2. Shared Database & Visibility Boundaries")
st.write(
    "Both agents operate on one shared database (Supabase Postgres when configured, or local SQLite). "
    "All reads and writes go through service-layer functions that enforce role and project-binding checks (`services/auth.py`). "
    "Customer-facing prompts are built **after** filtering to customer-visible records so private notes and internal blockers cannot leak."
)

st.divider()

st.subheader("3. LLM Operations vs. Deterministic Logic")
c_llm, c_det = st.columns(2)
with c_llm:
    st.markdown("**Uses LLM (Groq) when `GROQ_API_KEY` is configured**")
    st.write(
        "- Extracting structured brief fields from unstructured customer text.\n"
        "- Drafting 8–14 technical work-package tasks from approved requirements.\n"
        "- Formatting natural-language customer status Q&A, update drafts, and stand-up summaries."
    )
with c_det:
    st.markdown("**Always Deterministic / Rule-Based (Never LLM)**")
    st.write(
        "- Role & project-binding authorization (`PERMISSIONS`).\n"
        "- Project lifecycle transitions and task status rules.\n"
        "- Dependency graph validation and cycle detection.\n"
        "- Risk detection (rules R1–R6, not a predictive model).\n"
        "- Sprint capacity packing and customer-visibility filtering."
    )

st.divider()

st.subheader("4. When the LLM Is Unavailable")
st.write(
    "If `GROQ_API_KEY` is not set, or if a Groq request times out or returns invalid JSON, "
    "the app automatically switches to **Rule-based fallback mode**. "
    "Every agent response displays whether it came from `LLM mode (Groq)` or `Rule-based fallback mode`."
)

st.divider()

st.subheader("5. Demo Authentication Limitation")
st.info(HONEST_LIMITATION)
