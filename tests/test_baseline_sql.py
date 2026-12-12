import pytest

from src.agents.baseline_sql import (
    SQL_RESPONSE_FORMAT,
    BaselineResponseError,
    OpenAICompatibleClient,
    parse_baseline_answer,
)


def test_parses_answerable_structured_response() -> None:
    result = parse_baseline_answer('{"answerable": true, "sql": "SELECT 1", "reason": null}')
    assert result.answerable is True
    assert result.sql == "SELECT 1"


def test_parses_refusal_structured_response() -> None:
    result = parse_baseline_answer('{"answerable": false, "sql": null, "reason": "Thiếu dữ liệu"}')
    assert result.answerable is False
    assert result.reason == "Thiếu dữ liệu"


def test_rejects_sql_on_refusal() -> None:
    with pytest.raises(BaselineResponseError, match="must not contain SQL"):
        parse_baseline_answer('{"answerable": false, "sql": "SELECT 1", "reason": "x"}')


def test_baseline_requests_strict_json_schema(tmp_path) -> None:
    client = OpenAICompatibleClient(
        api_key="test",
        base_url="https://example.test",
        model="openai/gpt-oss-120b",
        system_prompt="review prompt",
    )
    client.client.cache.directory = tmp_path
    payloads = []

    def transport(payload: dict) -> str:
        payloads.append(payload)
        return '{"answerable":true,"sql":"SELECT 1","reason":null}'

    client.client.transport = transport
    client.complete_once(schema_context="test schema", question_vi="test question")
    assert payloads[0]["response_format"] == SQL_RESPONSE_FORMAT
    assert payloads[0]["reasoning_effort"] == "low"
    assert payloads[0]["messages"][0]["content"] == "review prompt"
    assert client.last_metadata.attempts == 1
