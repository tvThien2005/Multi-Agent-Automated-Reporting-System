"""Optional Langfuse tracing; disabled unless explicitly configured."""

from __future__ import annotations

import os
from typing import Any


def trace_completion(
    *,
    agent_name: str | None,
    query_id: str | None,
    model: str,
    latency_seconds: float,
    cached: bool,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
) -> None:
    if os.getenv("LANGFUSE_ENABLED", "false").lower() not in {"1", "true", "yes"}:
        return
    if not (os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY")):
        raise ValueError("LANGFUSE_ENABLED requires LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY")
    try:
        from langfuse import get_client
    except ImportError as exc:
        raise RuntimeError("Install langfuse to enable tracing") from exc
    client: Any = get_client()
    with client.start_as_current_observation(
        name=agent_name or "llm",
        as_type="generation",
        model=model,
        metadata={"query_id": query_id, "latency_seconds": latency_seconds, "cached": cached},
    ) as observation:
        if prompt_tokens is not None or completion_tokens is not None:
            observation.update(
                usage_details={
                    "input": prompt_tokens or 0,
                    "output": completion_tokens or 0,
                }
            )


def trace_agent_result(*, query_id: str | None, attempts: int, status: str) -> None:
    if os.getenv("LANGFUSE_ENABLED", "false").lower() not in {"1", "true", "yes"}:
        return
    if not (os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY")):
        raise ValueError("LANGFUSE_ENABLED requires LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY")
    try:
        from langfuse import get_client
    except ImportError as exc:
        raise RuntimeError("Install langfuse to enable tracing") from exc
    with get_client().start_as_current_observation(
        name="sql_agent",
        as_type="span",
        metadata={"query_id": query_id, "attempts": attempts, "status": status},
    ):
        pass
