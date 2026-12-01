import urllib.error

import pytest

from pydantic import BaseModel

from src.llm.client import LLMClient, LLMRequestError, _retry_after


class Answer(BaseModel):
    answer: str


def test_cache_and_structured_output(tmp_path) -> None:
    calls = []

    def transport(_: dict) -> str:
        calls.append(1)
        return '{"answer":"ok"}'

    client = LLMClient(base_url="https://example.test", api_key="key", model="model", cache_directory=tmp_path, transport=transport)
    assert client.complete_structured(Answer, [{"role": "user", "content": "x"}]).answer == "ok"
    assert client.complete_structured(Answer, [{"role": "user", "content": "x"}]).answer == "ok"
    assert len(calls) == 1


def test_retries_transient_failure(tmp_path) -> None:
    attempts = []

    def transport(_: dict) -> str:
        attempts.append(1)
        if len(attempts) == 1:
            raise urllib.error.URLError("offline")
        return "done"

    client = LLMClient(base_url="https://example.test", api_key="key", model="model", cache_directory=tmp_path, transport=transport)
    content, _ = client.complete([{"role": "user", "content": "x"}], retries=1, use_cache=False)
    assert content == "done"
    assert len(attempts) == 2


def test_fails_immediately_for_provider_access_error(tmp_path) -> None:
    def transport(_: dict) -> str:
        raise LLMRequestError("forbidden", status_code=403)

    client = LLMClient(
        base_url="https://example.test",
        api_key="key",
        model="model",
        cache_directory=tmp_path,
        transport=transport,
    )
    with pytest.raises(RuntimeError, match="forbidden"):
        client.complete([{"role": "user", "content": "x"}], retries=2, use_cache=False)


def test_rate_limit_waits_and_retries_at_most_three_times(tmp_path, monkeypatch) -> None:
    attempts = []
    waits = []

    def transport(_: dict) -> str:
        attempts.append(1)
        if len(attempts) < 4:
            raise LLMRequestError("rate limited", status_code=429, retry_after=34.2)
        return "ok"

    monkeypatch.setattr("src.llm.client.time.sleep", waits.append)
    client = LLMClient(
        base_url="https://example.test", api_key="key", model="model",
        cache_directory=tmp_path, transport=transport,
    )
    content, metadata = client.complete(
        [{"role": "user", "content": "x"}], retries=3, use_cache=False
    )
    assert content == "ok"
    assert metadata.attempts == 4
    assert len(waits) == 3
    assert all(wait >= 35.2 for wait in waits)


def test_rate_limit_exhaustion_stops_after_four_attempts(tmp_path, monkeypatch) -> None:
    attempts = []

    def transport(_: dict) -> str:
        attempts.append(1)
        raise LLMRequestError("rate limited", status_code=429, retry_after=1)

    monkeypatch.setattr("src.llm.client.time.sleep", lambda _: None)
    client = LLMClient(
        base_url="https://example.test", api_key="key", model="model",
        cache_directory=tmp_path, transport=transport,
    )
    with pytest.raises(LLMRequestError, match="rate limited"):
        client.complete([{"role": "user", "content": "x"}], retries=3, use_cache=False)
    assert len(attempts) == 4


def test_retry_after_prefers_header_then_groq_message() -> None:
    assert _retry_after({"Retry-After": "12"}, "Please try again in 34.2s") == 12
    assert _retry_after({}, "Please try again in 34.2s") == 34.2
