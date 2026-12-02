"""Both benchmark profiles use the same runner without sharing checkpoints."""

import json
import sys
from pathlib import Path

import pytest

from eval import run_eval
from src.schemas import QueryResult


def test_v30_and_v70_profiles_and_resume_are_isolated(monkeypatch, tmp_path) -> None:
    prompts = []

    class FakeExecutor:
        @classmethod
        def from_environment(cls, *, allowed_tables):
            assert len(allowed_tables) == 13
            return cls()

        def execute(self, sql):
            if "MIN(ngaydat)" in sql:
                rows = [{"orders": 20000, "start_date": "2025-11-13", "end_date": "2026-11-12"}]
            else:
                rows = [{"sokhachhang": 3000}]
            return QueryResult(rows=rows, truncated=False)

    class FakeClient:
        model = "test-model"
        base_url = "https://example.test"
        temperature = 0.0
        max_tokens = 1200
        last_metadata = None

        @classmethod
        def from_config(cls, agent_name):
            assert agent_name == "baseline_sql"
            return cls()

        def complete_once(self, *, schema_context, question_vi, use_cache):
            prompts.append(schema_context)
            return '{"answerable":true,"sql":"SELECT 42","reason":null}'

    monkeypatch.setattr(run_eval, "ReadOnlyExecutor", FakeExecutor)
    monkeypatch.setattr(run_eval, "OpenAICompatibleClient", FakeClient)
    for name, expected_schema in (
        ("questions-v30-eval.jsonl", "configs/prompts/schema_prompt.yaml"),
        ("questions.jsonl", "db/init/01_schema.sql"),
    ):
        output = tmp_path / f"{name}.result.json"
        base_args = [
            "run_eval.py", "--questions", str(Path("eval") / name),
            "--split", "dev", "--limit", "1", "--delay-seconds", "0",
        ]
        monkeypatch.setattr(sys, "argv", [*base_args, "--output", str(output)])
        assert run_eval.main() == 0
        result = json.loads(output.read_text(encoding="utf-8"))
        assert result["status"] == "completed"
        assert result["summary"]["overall"]["correct"] == 1
        assert Path(result["schema_prompt_file"]) == Path(expected_schema)
        if name == "questions.jsonl":
            assert Path(result["business_notes_file"]) == Path("configs/business_notes.md")
        else:
            assert result["business_notes_file"] is None
        assert result["records"][0]["id"] == "Q001"
        monkeypatch.setattr(sys, "argv", [*base_args, "--resume", str(output)])
        assert run_eval.main() == 0
    assert len(prompts) == 2
    assert "khu_vuc(id, tenkhuvuc)" in prompts[0]
    assert "CREATE TABLE khu_vuc" in prompts[1]


def test_checkpoint_accepts_prompt_migration_but_rejects_other_benchmark(tmp_path) -> None:
    questions_30 = run_eval.load_questions(Path("eval/questions-v30-eval.jsonl"), "dev")
    checkpoint = tmp_path / "checkpoint.json"
    metadata = {
        "model": "m", "base_url": "u", "split": "dev", "runs": 1,
        "question_limit": None, "questions_sha256": "hash-30",
        "schema_sha256": "schema", "business_notes_sha256": None,
        "schema_prompt_file": "configs/schema_prompt.txt",
        "ddl_schema_sha256": "ddl", "schema_context_sha256": "context",
        "prompt_sha256": "prompt", "completion_settings": {},
        "scoring_version": "question_aligned_v2", "seed_profile": {"orders": 1},
    }
    run_eval.save_checkpoint(checkpoint, metadata, [], questions_30)
    converted = {**metadata, "schema_prompt_file": "configs/prompts/schema_prompt.yaml"}
    assert run_eval.load_checkpoint(checkpoint, converted, questions_30) == []
    with pytest.raises(ValueError, match="questions_sha256"):
        run_eval.load_checkpoint(
            checkpoint, {**metadata, "questions_sha256": "hash-70"},
            run_eval.load_questions(Path("eval/questions.jsonl"), "dev"),
        )
