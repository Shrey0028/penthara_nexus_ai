# Project Nexus AI — From customer requirements to technical delivery
Two-agent delivery workspace sharing one database: **ClientPulse AI** (customer intake, brief extraction, clarifications, customer-visible Q&A & update drafts) and **DevFlow AI** (task breakdown, dependencies, blockers, sprint planning, stand-up, and a rule-based risk engine, not a predictive model).

## Run locally
1. `python -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt`
2. `cp .env.example .env` (optional: `SUPABASE_URL`, `SUPABASE_KEY`, `SQLITE_PATH`, `GROQ_API_KEY`, `LLM_MODEL`)
3. `python database/seed.py && streamlit run app.py`

## Security note
Demo role switcher — not production authentication. Any code running in this app can construct an `Actor`, so this proves the authorization design, not real security. Production would use Supabase Auth + Row Level Security with per-user policies.
