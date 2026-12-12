"""One-shot Text-to-SQL baseline.

This module produces one model completion per question. Transport requests may
be retried on rate limits; SQL is never repaired with another model call.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.llm.client import CompletionMetadata, LLMClient
from src.prompts import load_prompt_text, load_system_prompt


SYSTEM_PROMPT = load_system_prompt("baseline_sql_v2")

SQL_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "text_to_sql_answer",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "answerable": {"type": "boolean"},
                "sql": {"type": ["string", "null"]},
                "reason": {"type": ["string", "null"]},
            },
            "required": ["answerable", "sql", "reason"],
            "additionalProperties": False,
        },
    },
}


@dataclass(frozen=True)
class BaselineAnswer:
    answerable: bool
    sql: str | None
    reason: str | None
    raw_content: str


class BaselineResponseError(ValueError):
    """The model response was not the required JSON contract."""


class OpenAICompatibleClient:
    """Minimal Chat Completions client for Groq/OpenAI-compatible providers."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        temperature: float = 0.0,
        max_tokens: int = 1200,
        timeout_seconds: int = 60,
        system_prompt: str = SYSTEM_PROMPT,
    ) -> None:
        if not api_key:
            raise ValueError("BASELINE_API_KEY is required.")
        if not base_url:
            raise ValueError("BASELINE_BASE_URL is required.")
        if not model:
            raise ValueError("BASELINE_MODEL is required.")
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout_seconds = timeout_seconds
        self.system_prompt = system_prompt
        self.client = LLMClient(
            base_url=self.base_url,
            api_key=self.api_key,
            model=self.model,
            timeout_seconds=self.timeout_seconds,
        )
        self.last_metadata: CompletionMetadata | None = None

    @classmethod
    def from_config(cls, agent_name: str = "baseline_sql") -> "OpenAICompatibleClient":
        from src.config import get_model_config

        model = get_model_config(agent_name)
        return cls(
            api_key=model.api_key,
            base_url=model.base_url,
            model=model.model,
            temperature=model.temperature,
            max_tokens=model.max_tokens,
            timeout_seconds=model.timeout_seconds,
        )

    def complete_once(
        self, *, schema_context: str, question_vi: str, use_cache: bool = True
    ) -> str:
        """Make the baseline's sole LLM request for one question."""
        content, self.last_metadata = self.client.complete(
            [
                {"role": "system", "content": self.system_prompt},
                {
                    "role": "user",
                    "content": f"Schema PostgreSQL:\n{schema_context}\n\nCâu hỏi: {question_vi}",
                },
            ],
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            retries=3,
            use_cache=use_cache,
            response_format=SQL_RESPONSE_FORMAT,
            reasoning_effort="low",
            agent_name="baseline_sql",
        )
        return content


def read_schema_context(schema_file: Path) -> str:
    """Read the schema context selected for the baseline LLM prompt."""
    if schema_file.suffix in {".yaml", ".yml"}:
        return load_prompt_text(schema_file, "schema_context")
    return schema_file.read_text(encoding="utf-8")


def parse_baseline_answer(raw_content: str) -> BaselineAnswer:
    """Validate the single structured response returned by the provider."""
    candidate = raw_content.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", candidate, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        candidate = fenced.group(1)
    try:
        data: dict[str, Any] = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise BaselineResponseError("Model did not return valid JSON.") from exc

    answerable = data.get("answerable")
    sql = data.get("sql")
    reason = data.get("reason")
    if not isinstance(answerable, bool):
        raise BaselineResponseError("Field 'answerable' must be boolean.")
    if sql is not None and not isinstance(sql, str):
        raise BaselineResponseError("Field 'sql' must be a string or null.")
    if reason is not None and not isinstance(reason, str):
        raise BaselineResponseError("Field 'reason' must be a string or null.")
    if answerable and not sql:
        raise BaselineResponseError("An answerable result requires SQL.")
    if not answerable and sql is not None:
        raise BaselineResponseError("A refusal must not contain SQL.")
    if not answerable and not reason:
        raise BaselineResponseError("A refusal requires a reason.")
    return BaselineAnswer(answerable=answerable, sql=sql, reason=reason, raw_content=raw_content)
