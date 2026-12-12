import hashlib
import json
import sys
from pathlib import Path

from eval import run_eval
from src.agents.baseline_sql import read_schema_context
from src.schemas import QueryResult


def test_eval_sends_configured_schema_prompt_and_keeps_ddl_allowlist(monkeypatch, tmp_path) -> None:
    questions = tmp_path / "questions.jsonl"
    questions.write_text(
        json.dumps(
            {
                "id": "test-1",
                "question_vi": "Có bao nhiêu lượt truy cập website?",
                "difficulty": "unanswerable",
                "answerable": False,
                "gold_sql": None,
                "split": "dev",
                "tags": [],
                "order_matters": False,
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    output = tmp_path / "result.json"
    observed = {}

    class FakeExecutor:
        @classmethod
        def from_environment(cls, *, allowed_tables):
            observed["allowed_tables"] = allowed_tables
            return cls()

        def execute(self, sql):
            return QueryResult(
                rows=[{"orders": 20000, "start_date": "2025-11-13", "end_date": "2026-11-12"}],
                truncated=False,
            )

    class FakeClient:
        model = "test-model"
        base_url = "https://example.test"
        last_metadata = None

        @classmethod
        def from_config(cls, agent_name):
            return cls()

        def complete_once(self, *, schema_context, question_vi, use_cache):
            observed["schema_context"] = schema_context
            observed["question_vi"] = question_vi
            return '{"answerable":false,"sql":null,"reason":"Thiếu dữ liệu traffic"}'

    monkeypatch.setattr(run_eval, "ReadOnlyExecutor", FakeExecutor)
    monkeypatch.setattr(run_eval, "OpenAICompatibleClient", FakeClient)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_eval.py",
            "--questions",
            str(questions),
            "--benchmark-profile",
            "v30",
            "--output",
            str(output),
            "--delay-seconds",
            "0",
        ],
    )

    assert run_eval.main() == 0
    assert observed["schema_context"] == read_schema_context(
        Path("configs/prompts/schema_prompt.yaml")
    )
    assert "13/11/2025 đến 12/11/2026" in observed["schema_context"]
    assert "lượt truy cập website" in observed["schema_context"]
    assert "ROI khuyến mãi" in observed["schema_context"]
    assert len(observed["allowed_tables"]) == 13
    assert "don_hang" in observed["allowed_tables"]
    result = json.loads(output.read_text(encoding="utf-8"))
    assert Path(result["schema_prompt_file"]) == Path("configs/prompts/schema_prompt.yaml")
    assert (
        result["schema_sha256"]
        == hashlib.sha256(observed["schema_context"].encode("utf-8")).hexdigest()
    )
    assert Path(result["ddl_schema_file"]) == Path("db/init/01_schema.sql")
    assert result["summary"]["overall"]["correct"] == 1
