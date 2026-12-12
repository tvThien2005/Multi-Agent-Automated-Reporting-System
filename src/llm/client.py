"""OpenAI-compatible LLM client with retry, caching and structured parsing."""

from __future__ import annotations

import json
import random
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel

from src.llm.cache import FileCache
from src.llm.tracing import trace_completion


T = TypeVar("T", bound=BaseModel)
Message = dict[str, str]
Transport = Callable[[dict[str, Any]], str | tuple[str, dict[str, Any]]]


@dataclass(frozen=True)
class CompletionMetadata:
    cached: bool
    latency_seconds: float
    attempts: int = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


def _retry_after(headers: Any, body: str) -> float | None:
    """Prefer the provider header; Groq also reports seconds in its 429 body."""
    header = headers.get("Retry-After") if headers else None
    if header:
        try:
            return max(0.0, float(header))
        except ValueError:
            pass
    match = re.search(r"Please try again in (\d+(?:\.\d+)?)s", body, re.IGNORECASE)
    return float(match.group(1)) if match else None


class LLMRequestError(RuntimeError):
    """Provider/connection failure, distinct from an incorrect model answer."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retry_after_seconds: float | None = None,
        retry_after: float | None = None,
        daily_limit: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after_seconds = (
            retry_after_seconds if retry_after_seconds is not None else retry_after
        )
        self.daily_limit = daily_limit

    @property
    def retry_after(self) -> float | None:
        """Compatibility with the original baseline transport API."""
        return self.retry_after_seconds


def rate_limit_details(message: str, headers=None) -> tuple[float | None, bool]:
    """Read provider cooldown, including Groq's 'try again in 20.4525s'."""
    daily = bool(re.search(r"tokens per day|requests per day|\bTPD\b|\bRPD\b|daily", message, re.I))
    delay = None
    header = headers.get("Retry-After") if headers else None
    if header:
        try:
            delay = max(0.0, float(header))
        except ValueError:
            from datetime import datetime, timezone
            from email.utils import parsedate_to_datetime

            try:
                delay = max(
                    0.0,
                    (parsedate_to_datetime(header) - datetime.now(timezone.utc)).total_seconds(),
                )
            except (ValueError, TypeError, OverflowError):
                pass
    match = re.search(r"try again in\s+([\d.hms\s]+)", message, re.I)
    if match:
        units = {"h": 3600, "m": 60, "s": 1}
        parts = re.findall(r"(\d+(?:\.\d+)?)\s*([hms])", match[1])
        if parts:
            body_delay = sum(float(n) * units[u] for n, u in parts)
            delay = max(delay or 0, body_delay)
    return delay, daily


class LLMClient:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: int = 60,
        cache_directory: Path = Path("eval/cache"),
        transport: Transport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.cache = FileCache(cache_directory)
        self.transport = transport or self._http_transport

    def _http_transport(self, payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "User-Agent": "VietReport/0.1",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read(4096).decode("utf-8", errors="replace")
            try:
                error = json.loads(body).get("error", {})
                detail = error.get("message", body) if isinstance(error, dict) else body
            except (ValueError, AttributeError):
                detail = body
            delay, daily = rate_limit_details(str(detail), exc.headers)
            safe_detail = " ".join(str(detail).replace(self.api_key, "[REDACTED]").split())[:600]
            raise LLMRequestError(
                f"LLM provider returned HTTP {exc.code}: {safe_detail}",
                status_code=exc.code,
                retry_after_seconds=delay,
                daily_limit=daily,
            ) from exc
        return data["choices"][0]["message"]["content"], data.get("usage", {})

    def complete(
        self,
        messages: list[Message],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1200,
        retries: int = 2,
        use_cache: bool = True,
        json_mode: bool = False,
        response_format: dict[str, Any] | None = None,
        reasoning_effort: str | None = None,
        max_retry_wait_seconds: float = 60.0,
        agent_name: str | None = None,
        query_id: str | None = None,
    ) -> tuple[str, CompletionMetadata]:
        payload: dict[str, Any] = {
            "model": self.model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": messages,
        }
        if response_format is not None:
            payload["response_format"] = response_format
        elif json_mode:
            payload["response_format"] = {"type": "json_object"}
        if reasoning_effort is not None:
            payload["reasoning_effort"] = reasoning_effort
        key = {"url": self.base_url, **payload}
        if use_cache and (cached := self.cache.get(key)) is not None:
            trace_completion(
                agent_name=agent_name,
                query_id=query_id,
                model=self.model,
                latency_seconds=0.0,
                cached=True,
            )
            return cached, CompletionMetadata(cached=True, latency_seconds=0.0)
        started = time.perf_counter()
        for attempt in range(retries + 1):
            try:
                response = self.transport(payload)
                content, usage = response if isinstance(response, tuple) else (response, {})
                if use_cache:
                    self.cache.put(key, content)
                trace_completion(
                    agent_name=agent_name,
                    query_id=query_id,
                    model=self.model,
                    latency_seconds=time.perf_counter() - started,
                    cached=False,
                    prompt_tokens=usage.get("prompt_tokens"),
                    completion_tokens=usage.get("completion_tokens"),
                )
                return content, CompletionMetadata(
                    cached=False,
                    latency_seconds=time.perf_counter() - started,
                    attempts=attempt + 1,
                    prompt_tokens=usage.get("prompt_tokens"),
                    completion_tokens=usage.get("completion_tokens"),
                )
            except (LLMRequestError, urllib.error.URLError, RuntimeError) as exc:
                retryable = not isinstance(exc, LLMRequestError) or exc.status_code in {
                    429,
                    500,
                    502,
                    503,
                    504,
                }
                backoff = (2**attempt) + random.uniform(0, 0.2)
                wait = (
                    max(backoff, exc.retry_after_seconds + 1.0)
                    if isinstance(exc, LLMRequestError) and exc.retry_after_seconds is not None
                    else backoff
                )
                if (
                    attempt >= retries
                    or not retryable
                    or (isinstance(exc, LLMRequestError) and exc.daily_limit)
                    or wait > max_retry_wait_seconds
                ):
                    if isinstance(exc, LLMRequestError):
                        raise
                    safe_error = str(exc).replace(self.api_key, "[REDACTED]")
                    raise LLMRequestError(f"LLM request failed: {safe_error}") from exc
                time.sleep(wait)
        raise AssertionError("unreachable")

    def complete_structured(self, model_type: type[T], messages: list[Message], **kwargs: Any) -> T:
        content, _ = self.complete(messages, json_mode=True, **kwargs)
        return model_type.model_validate_json(content)
