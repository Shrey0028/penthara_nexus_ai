"""Configuration, environment/secrets lookup, and DB/LLM mode detection."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv(override=False)
except Exception:
    pass


ROOT_DIR = Path(__file__).resolve().parent
DEFAULT_SQLITE_PATH = str(ROOT_DIR / "nexus_local.db")
DEFAULT_LLM_MODEL = "llama-3.3-70b-versatile"

DB_BADGES = {
    "supabase": "DB: Supabase (persistent)",
    "unavailable": "DB: Supabase UNAVAILABLE — writes disabled, nothing is being saved",
    "sqlite_local": "DB: SQLite local file (persists on this machine only; NOT durable on Streamlit Cloud)",
    "sqlite_temp": "DB: TEMPORARY local demo — data will be lost, NOT saved to Supabase",
}

LLM_BADGES = {
    "groq": "LLM mode (Groq)",
    "fallback": "Rule-based fallback mode",
}


def get_setting(key: str, default: str | None = None) -> str | None:
    """Read a setting from environment variables first, then Streamlit secrets."""
    import sys

    val = os.environ.get(key)
    if val is not None and str(val).strip() != "":
        return str(val).strip()
    if "streamlit" in sys.modules:
        try:
            import streamlit as st

            if hasattr(st, "runtime") and st.runtime.exists() and key in st.secrets:
                sval = st.secrets[key]
                if sval is not None and str(sval).strip() != "":
                    return str(sval).strip()
        except Exception:
            pass
    return default


@dataclass(frozen=True)
class AppConfig:
    supabase_url: str | None
    supabase_key: str | None
    sqlite_path: str
    groq_api_key: str | None
    llm_model: str

    @property
    def supabase_configured(self) -> bool:
        return bool(self.supabase_url and self.supabase_key)

    @property
    def llm_mode(self) -> str:
        return "groq" if self.groq_api_key else "fallback"

    @property
    def llm_badge(self) -> str:
        return LLM_BADGES[self.llm_mode]


def load_config() -> AppConfig:
    """Load current runtime configuration without caching secrets."""
    return AppConfig(
        supabase_url=get_setting("SUPABASE_URL"),
        supabase_key=get_setting("SUPABASE_KEY"),
        sqlite_path=get_setting("SQLITE_PATH", DEFAULT_SQLITE_PATH) or DEFAULT_SQLITE_PATH,
        groq_api_key=get_setting("GROQ_API_KEY"),
        llm_model=get_setting("LLM_MODEL", DEFAULT_LLM_MODEL) or DEFAULT_LLM_MODEL,
    )
