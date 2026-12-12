import io
import json
import urllib.error

import pytest

from pydantic import BaseModel

from src.llm.client import LLMClient, LLMRequestError, _retry_after, rate_limit_details


class Answer(BaseModel):
    answer: str


def test_cache_and_structured_output(tmp_path) -> None:
    calls = []

    def transport(_: dict) -> str:
        calls.append(1)
        return '{"answer":"ok"}'

    client = LLMClient(
        base_url="https://example.test",
        api_key="key",
        model="model",
        cache_directory=tmp_path,
        transport=transport,
    )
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

    client = LLMClient(
        base_url="https://example.test",
        api_key="key",
        model="model",
        cache_directory=tmp_path,
        transport=transport,
    )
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
        base_url="https://example.test",
        api_key="key",
        model="model",
        cache_directory=tmp_path,
        transport=transport,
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
        base_url="https://example.test",
        api_key="key",
        model="model",
        cache_directory=tmp_path,
        transport=transport,
    )
    with pytest.raises(LLMRequestError, match="rate limited"):
        client.complete([{"role": "user", "content": "x"}], retries=3, use_cache=False)
    assert len(attempts) == 4


def test_retry_after_prefers_header_then_groq_message() -> None:
    assert _retry_after({"Retry-After": "12"}, "Please try again in 34.2s") == 12
    assert _retry_after({}, "Please try again in 34.2s") == 34.2


def test_http_request_identifies_app_and_keeps_credentials_in_auth_header(tmp_path, monkeypatch):
    def urlopen(request, **kwargs):
        assert request.get_header("User-agent") == "VietReport/0.1"
        assert request.get_header("Authorization") == "Bearer secret-key"
        assert "secret-key" not in request.full_url
        return io.BytesIO(json.dumps({"choices": [{"message": {"content": "OK"}}]}).encode())

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    client = LLMClient(
        base_url="https://example.test", api_key="secret-key", model="m", cache_directory=tmp_path
    )
    assert client.complete([], use_cache=False)[0] == "OK"


def test_http_forbidden_redacts_credentials_and_is_not_retried(tmp_path, monkeypatch):
    calls = []

    def urlopen(request, **kwargs):
        calls.append(request)
        raise urllib.error.HTTPError(
            request.full_url,
            403,
            "Forbidden",
            {},
            io.BytesIO(b'{"error":{"message":"blocked: secret-key; error code: 1010"}}'),
        )

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    client = LLMClient(
        base_url="https://example.test", api_key="secret-key", model="m", cache_directory=tmp_path
    )
    with pytest.raises(LLMRequestError) as exc:
        client.complete([], use_cache=False, retries=3)
    assert exc.value.status_code == 403
    assert "1010" in str(exc.value)
    assert "secret-key" not in str(exc.value)
    assert len(calls) == 1


def test_provider_cooldown_and_daily_limit_parsing():
    assert rate_limit_details("tokens per minute (TPM). Please try again in 20.4525s.") == (
        20.4525,
        False,
    )
    assert rate_limit_details("tokens per day (TPD). Please try again in 1h2m3s.") == (3723.0, True)
    assert rate_limit_details("Please try again in 20s.", {"Retry-After": "25"}) == (25.0, False)


def test_http_rate_limit_carries_cooldown(tmp_path, monkeypatch):
    def urlopen(request, **kwargs):
        raise urllib.error.HTTPError(
            request.full_url,
            429,
            "Too Many Requests",
            {"Retry-After": "21"},
            io.BytesIO(b'{"error":{"message":"tokens per minute: Please try again in 20.4525s."}}'),
        )

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    client = LLMClient(
        base_url="https://example.test", api_key="key", model="m", cache_directory=tmp_path
    )
    with pytest.raises(LLMRequestError) as exc:
        client.complete([], use_cache=False, retries=0)
    assert exc.value.status_code == 429
    assert exc.value.retry_after_seconds == 21
