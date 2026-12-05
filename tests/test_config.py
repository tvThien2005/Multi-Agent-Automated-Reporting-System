import pytest

from src.config import get_model_config, get_safety_config


def test_safety_config_loads() -> None:
    config = get_safety_config()
    assert config.statement_timeout_ms == 10_000
    assert "pg_sleep" in config.blocked_functions


def test_model_config_requires_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BASELINE_API_KEY", "")
    with pytest.raises(ValueError, match="Required environment variable"):
        get_model_config()


def test_agent_model_routing(monkeypatch: pytest.MonkeyPatch) -> None:
    for env_name in ("PLANNER_API_KEY", "ANALYTICS_API_KEY", "WRITER_API_KEY"):
        monkeypatch.setenv(env_name, "test-key")

    planner = get_model_config("planner")
    analyst = get_model_config("analyst")
    writer = get_model_config("writer")

    assert planner.base_url == "https://api.groq.com/openai/v1"
    assert planner.model == "openai/gpt-oss-120b"
    assert analyst.base_url == "https://generativelanguage.googleapis.com/v1beta/openai"
    assert analyst.model == "gemini-3.6-flash"
    assert writer.base_url == "https://generativelanguage.googleapis.com/v1beta/openai"
    assert writer.model == "gemini-4-hydrogen"
