"""Agent prompt YAML must preserve the exact messages used by the LLM."""

from __future__ import annotations

import pytest

from src.agents.baseline_sql import SYSTEM_PROMPT, read_schema_context
from src.prompts import PROMPT_DIR, load_prompt_text, load_system_prompt


@pytest.mark.parametrize("name", ["baseline_sql", "planner"])
def test_yaml_prompt_is_loaded_as_a_system_message(name: str) -> None:
    prompt = load_system_prompt(name)
    assert prompt.strip()
    assert prompt.endswith("\n")
    if name == "baseline_sql":
        assert SYSTEM_PROMPT == prompt


def test_editing_yaml_changes_loaded_prompt(tmp_path) -> None:
    path = tmp_path / "example.yaml"
    path.write_text("system: |\n  Chỉ dẫn ban đầu.\n", encoding="utf-8")
    assert load_system_prompt("example", directory=tmp_path) == "Chỉ dẫn ban đầu.\n"
    path.write_text("system: |\n  Chỉ dẫn đã sửa.\n", encoding="utf-8")
    assert load_system_prompt("example", directory=tmp_path) == "Chỉ dẫn đã sửa.\n"


def test_schema_prompt_yaml_is_decoded_before_use() -> None:
    text = read_schema_context(PROMPT_DIR / "schema_prompt.yaml")
    assert text.startswith("PostgreSQL, tiền tệ VNĐ.")
    assert "13/11/2025 đến 12/11/2026" in text
    assert "ROI khuyến mãi" in text


def test_schema_prompt_rejects_wrong_yaml_key(tmp_path) -> None:
    path = tmp_path / "schema_prompt.yaml"
    path.write_text("system: text\n", encoding="utf-8")
    with pytest.raises(ValueError, match="schema_context prompt"):
        load_prompt_text(path, "schema_context")


@pytest.mark.parametrize("content", ["system: ''\n", "other: text\n", "- text\n"])
def test_loader_rejects_invalid_prompt_files(tmp_path, content: str) -> None:
    (tmp_path / "example.yaml").write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match="system prompt"):
        load_system_prompt("example", directory=tmp_path)


def test_loader_rejects_path_in_prompt_name() -> None:
    with pytest.raises(ValueError, match="simple identifier"):
        load_system_prompt("../planner")
