"""Agent prompt YAML must preserve the exact messages used by the LLM."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from src.agents.baseline_sql import SYSTEM_PROMPT, read_schema_context
from src.prompts import PROMPT_DIR, load_prompt_text, load_system_prompt


def test_baseline_yaml_prompt_is_loaded_as_a_system_message() -> None:
    prompt = load_system_prompt("baseline_sql_v2")
    assert prompt.strip()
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


def test_v98_compact_prompt_lists_every_physical_column() -> None:
    ddl = Path("db/init/01_schema.sql").read_text(encoding="utf-8")
    prompt = read_schema_context(PROMPT_DIR / "schema_prompt_98.yaml")
    ddl_tables = {}
    for table, body in re.findall(r"(?ms)^CREATE TABLE\s+(\w+)\s*\((.*?)^\);", ddl):
        columns = set()
        for line in body.splitlines():
            match = re.match(r"^\s{4}([A-Za-z]\w*)\s+", line)
            if match and match.group(1).upper() not in {
                "CONSTRAINT",
                "PRIMARY",
                "FOREIGN",
                "UNIQUE",
                "CHECK",
            }:
                columns.add(match.group(1).lower())
        ddl_tables[table] = columns

    prompt_tables = {}
    for table, body in re.findall(r"(?ms)^(\w+)\((.*?)\)", prompt):
        prompt_tables[table] = {
            match.group(1)
            for item in body.split(",")
            if (match := re.match(r"(\w+)", item.strip()))
        }

    assert len(ddl_tables) == 13
    assert sum(map(len, ddl_tables.values())) == 69
    assert prompt_tables == ddl_tables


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
