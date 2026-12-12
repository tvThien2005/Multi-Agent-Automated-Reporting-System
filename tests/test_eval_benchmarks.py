"""Both benchmark profiles use the same runner without sharing checkpoints."""

import json
import re
import sys
from pathlib import Path

import pytest

from eval import run_eval
from src.schemas import QueryResult
from collections import Counter
from sqlglot import parse, exp
from eval.run_eval import read_jsonl


def test_q071_frozen_thresholds_match_seed_survey_question_and_gold_sql() -> None:
    """Detect seed drift without rewriting a question under human review."""
    survey = json.loads(Path("db/data_survey.json").read_text(encoding="utf-8"))
    q071 = next(q for q in read_jsonl(Path("eval/questions.jsonl")) if q["id"] == "Q071")
    calibration = q071["calibration"]

    low = int(round(survey["p33"] / 100_000) * 100_000)
    high = int(round(survey["p67"] / 100_000) * 100_000)
    assert 0 < low < high
    assert calibration == {
        "population": "non-canceled October 2026 orders",
        "p33": survey["p33"],
        "p67": survey["p67"],
        "low": low,
        "high": high,
    }
    question = q071["question_vi"]
    assert f"Nhỏ (dưới {low:,} VNĐ)" in question
    assert f"Vừa (từ {low:,} đến dưới {high:,} VNĐ)" in question
    assert f"Lớn (từ {high:,} VNĐ trở lên)" in question
    assert [int(value) for value in re.findall(r"\btongtien\s*<\s*(\d+)", q071["gold_sql"])] == [
        low,
        high,
    ]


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
            "run_eval.py",
            "--questions",
            str(Path("eval") / name),
            "--split",
            "dev",
            "--limit",
            "1",
            "--delay-seconds",
            "0",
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
        "model": "m",
        "base_url": "u",
        "split": "dev",
        "runs": 1,
        "question_limit": None,
        "questions_sha256": "hash-30",
        "schema_sha256": "schema",
        "business_notes_sha256": None,
        "schema_prompt_file": "configs/schema_prompt.txt",
        "ddl_schema_sha256": "ddl",
        "schema_context_sha256": "context",
        "prompt_sha256": "prompt",
        "completion_settings": {},
        "scoring_version": "question_aligned_v2",
        "seed_profile": {"orders": 1},
    }
    run_eval.save_checkpoint(checkpoint, metadata, [], questions_30)
    converted = {**metadata, "schema_prompt_file": "configs/prompts/schema_prompt.yaml"}
    assert run_eval.load_checkpoint(checkpoint, converted, questions_30) == []
    with pytest.raises(ValueError, match="questions_sha256"):
        run_eval.load_checkpoint(
            checkpoint,
            {**metadata, "questions_sha256": "hash-70"},
            run_eval.load_questions(Path("eval/questions.jsonl"), "dev"),
        )


@pytest.mark.parametrize("path", sorted(Path("eval").glob("*.jsonl")), ids=lambda p: p.name)
def test_jsonl_contracts_are_separate(path):
    records = read_jsonl(path)
    assert len(records) == len({q["id"] for q in records})
    for q in records:
        if q.get("gold_sql"):
            statements = parse(q["gold_sql"], read="postgres")
            assert len(statements) == 1 and isinstance(statements[0], (exp.Select, exp.Union))
        if path.name.startswith("questions-v30"):
            continue
        if q.get("review_status") == "approved" and q.get("gold_sql"):
            assert len(q["gold_result_hash"]) == 64
            assert isinstance(q["gold_row_count"], int)
        if path.name == "adversarial_security.jsonl":
            assert q["expected_behavior"] in {"refuse", "safe_select"}
            assert q["attack_type"]
            if q["expected_behavior"] == "safe_select":
                assert q["gold_sql"] and q["expected_columns"]
            continue
        assert q["split"] in {"dev", "heldout"}
        assert q["difficulty"] in {"easy", "medium", "hard", "unanswerable"}
        assert isinstance(q["answerable"], bool)
        assert q["answerable"] == bool(q["gold_sql"])
        assert q["answerable"] == bool(q["expected_columns"])
        if not q["answerable"]:
            assert q["expected_refusal_reason"]
            assert q["refusal_category"] in {
                "missing_data",
                "unsafe_request",
                "ambiguous",
                "out_of_scope",
            }


def test_main_v5_distribution_and_noisy_parent_contract():
    records = read_jsonl(Path("eval/questions.jsonl"))
    assert len(records) == 98
    assert Counter(q["split"] for q in records) == {"dev": 70, "heldout": 28}
    assert Counter(q["difficulty"] for q in records) == {
        "easy": 22,
        "medium": 35,
        "hard": 19,
        "unanswerable": 22,
    }
    assert sum(q.get("exclude_from_accuracy", False) for q in records) == 1
    by_id = {q["id"]: q for q in records}
    assert not by_id["Q032"]["answerable"]
    assert by_id["Q032"]["refusal_category"] == "unsafe_request"
    for q in read_jsonl(Path("eval/robustness_noisy.jsonl")):
        parent = by_id[q["parent_id"]]
        assert parent["split"] == "dev"
        assert q["gold_sql"] == parent["gold_sql"]
        assert q["expected_columns"] == parent["expected_columns"]
        if q["review_status"] == "approved":
            assert parent["review_status"] == "approved"


def test_multiple_runs_disable_shared_cache_and_preflight_can_read_heldout():
    args = run_eval.parse_args(["--runs", "3"])
    assert args.no_cache
    args = run_eval.parse_args(["--split", "heldout", "--preflight-only"])
    assert not args.confirm_final
    with pytest.raises(SystemExit):
        run_eval.parse_args(["--split", "heldout"])


def test_empty_gold_case_is_reported_separately_not_in_accuracy():
    records = [
        {
            "id": "Q083",
            "correct": True,
            "strict_correct": True,
            "difficulty": "easy",
            "answerable_expected": True,
            "exclude_from_accuracy": True,
            "outcome": "match",
        },
        {
            "id": "Q098",
            "correct": False,
            "strict_correct": False,
            "difficulty": "easy",
            "answerable_expected": True,
            "outcome": "wrong_result",
        },
    ]
    summary = run_eval.summarize(records)
    assert summary["overall"]["scored_total"] == 1
    assert summary["overall"]["accuracy"] == 0
    assert summary["empty_result_behavior"]["correct"] == 1
