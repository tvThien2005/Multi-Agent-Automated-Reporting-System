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


T = TypeVar("T", bound=BaseModel)
Message = dict[str, str]
Transport = Callable[[dict[str, Any]], str]


@dataclass(frozen=True)
class CompletionMetadata:
    cached: bool
    latency_seconds: float


class LLMRequestError(RuntimeError):
    """Provider/connection failure, distinct from an incorrect model answer."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retry_after_seconds: float | None = None,
        daily_limit: bool = False,
    ) -> None:
        self.status_code = status_code
        self.retry_after_seconds = retry_after_seconds
        self.daily_limit = daily_limit
        super().__init__(message)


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

    def _http_transport(self, payload: dict[str, Any]) -> str:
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
            detail = exc.read(4096).decode("utf-8", errors="replace")
            # Keep the useful provider error, never credentials or a full HTML page.
            try:
                error = json.loads(detail).get("error", {})
                detail = error.get("message", detail) if isinstance(error, dict) else str(error)
            except (ValueError, AttributeError):
                pass
            delay, daily = rate_limit_details(str(detail), exc.headers)
            detail = " ".join(str(detail).replace(self.api_key, "[REDACTED]").split())[:600]
            raise LLMRequestError(
                f"LLM request failed: HTTP {exc.code} {exc.reason}; {detail}",
                status_code=exc.code,
                retry_after_seconds=delay,
                daily_limit=daily,
            ) from exc
        return data["choices"][0]["message"]["content"]

    def complete(
        self,
        messages: list[Message],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1200,
        retries: int = 2,
        use_cache: bool = True,
        json_mode: bool = False,
    ) -> tuple[str, CompletionMetadata]:
        payload: dict[str, Any] = {
            "model": self.model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": messages,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        key = {"url": self.base_url, **payload}
        if use_cache and (cached := self.cache.get(key)) is not None:
            return cached, CompletionMetadata(cached=True, latency_seconds=0.0)
        started = time.perf_counter()
        for attempt in range(retries + 1):
            try:
                content = self.transport(payload)
                if use_cache:
                    self.cache.put(key, content)
                return content, CompletionMetadata(
                    cached=False, latency_seconds=time.perf_counter() - started
                )
            except (urllib.error.HTTPError, urllib.error.URLError, RuntimeError) as exc:
                status = (
                    exc.status_code
                    if isinstance(exc, LLMRequestError)
                    else (exc.code if isinstance(exc, urllib.error.HTTPError) else None)
                )
                retryable = status is None or status in {429, 500, 502, 503, 504}
                if attempt >= retries or not retryable:
                    if isinstance(exc, LLMRequestError):
                        raise
                    safe_error = str(exc).replace(self.api_key, "[REDACTED]")
                    raise LLMRequestError(
                        f"LLM request failed: {safe_error}", status_code=status
                    ) from exc
                time.sleep((2**attempt) + random.uniform(0, 0.2))
        raise AssertionError("unreachable")

    def complete_structured(self, model_type: type[T], messages: list[Message], **kwargs: Any) -> T:
        content, _ = self.complete(messages, json_mode=True, **kwargs)
        return model_type.model_validate_json(content)
