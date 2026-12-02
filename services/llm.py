"""Groq LLM client wrapper with JSON validation, repair retry, 429 backoff, and safe fallback."""
from __future__ import annotations

import json
import re
import time
from typing import Any, TypeVar

from pydantic import BaseModel

from config import load_config

T = TypeVar("T", bound=BaseModel)

GROQ_BASE_URL = "https://api.groq.com/openai/v1"


def _get_client():
    cfg = load_config()
    if not cfg.groq_api_key:
        return None, cfg
    try:
        from openai import OpenAI

        client = OpenAI(
            api_key=cfg.groq_api_key,
            base_url=GROQ_BASE_URL,
            timeout=20.0,
        )
        return client, cfg
    except Exception:
        return None, cfg


def _extract_json_text(raw: str) -> str:
    text = (raw or "").strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if fence:
        return fence.group(1).strip()
    start_obj = text.find("{")
    start_arr = text.find("[")
    starts = [i for i in (start_obj, start_arr) if i != -1]
    if starts:
        idx = min(starts)
        return text[idx:]
    return text


def _chat_completion_with_retry(client: Any, **kwargs: Any) -> Any | None:
    for attempt in range(2):
        try:
            return client.chat.completions.create(**kwargs)
        except Exception as exc:
            msg = str(exc).lower()
            status = getattr(exc, "status_code", None)
            if attempt == 0 and (status == 429 or "429" in msg or "rate limit" in msg):
                time.sleep(2.0)
                continue
            return None
    return None


def call_json(
    prompt: str,
    schema: type[T],
    *,
    system_prompt: str = "Return strictly valid JSON matching the requested schema.",
) -> T | None:
    """Call Groq to obtain JSON validated by `schema`, retrying once on 429 and once on malformed JSON."""
    client, cfg = _get_client()
    if client is None:
        return None

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": prompt},
    ]
    resp = _chat_completion_with_retry(
        client,
        model=cfg.llm_model,
        messages=messages,
        temperature=0.1,
        response_format={"type": "json_object"},
    )
    if resp is None or not getattr(resp, "choices", None):
        return None

    content = resp.choices[0].message.content or ""
    try:
        parsed = json.loads(_extract_json_text(content))
        return schema.model_validate(parsed)
    except Exception as first_err:
        # Retry once with repair prompt
        repair_messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
            {"role": "assistant", "content": content},
            {
                "role": "user",
                "content": (
                    f"Your previous output failed JSON/schema validation with error: {first_err}. "
                    "Return ONLY a single valid JSON object matching the schema."
                ),
            },
        ]
        repair_resp = _chat_completion_with_retry(
            client,
            model=cfg.llm_model,
            messages=repair_messages,
            temperature=0.0,
            response_format={"type": "json_object"},
        )
        if repair_resp is None or not getattr(repair_resp, "choices", None):
            return None
        repaired_content = repair_resp.choices[0].message.content or ""
        try:
            parsed2 = json.loads(_extract_json_text(repaired_content))
            return schema.model_validate(parsed2)
        except Exception:
            return None


def call_text(prompt: str, *, system_prompt: str = "") -> str | None:
    """Call Groq for plain text output, returning None if unavailable or on error."""
    client, cfg = _get_client()
    if client is None:
        return None
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})
    resp = _chat_completion_with_retry(
        client,
        model=cfg.llm_model,
        messages=messages,
        temperature=0.2,
    )
    if resp is None or not getattr(resp, "choices", None):
        return None
    return (resp.choices[0].message.content or "").strip() or None


def call_chat_with_tools(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
) -> Any | None:
    """Call Groq chat completions with OpenAI-compatible tool definitions."""
    client, cfg = _get_client()
    if client is None:
        return None
    kwargs: dict[str, Any] = {
        "model": cfg.llm_model,
        "messages": messages,
        "temperature": 0.1,
    }
    if tools:
        kwargs["tools"] = tools
        kwargs["tool_choice"] = "auto"
    return _chat_completion_with_retry(client, **kwargs)
