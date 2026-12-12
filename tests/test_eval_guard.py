import json
from pathlib import Path

import pytest

from eval import prepare_questions
from eval.run_eval import (
    REQUIRED_FIELDS,
    ensure_split_is_allowed,
    evaluate_question,
    load_questions,
)
from src.schemas import QueryResult


QUESTIONS = Path("eval/questions-v30-eval.jsonl")
QUESTIONS_70 = Path("eval/questions.jsonl")


def test_question_file_is_complete_and_split_before_eval() -> None:
    records = [
        json.loads(line) for line in QUESTIONS.read_text(encoding="utf-8").splitlines() if line
    ]
    assert len(records) == 30
    assert {record["split"] for record in records} == {"dev", "heldout"}
    assert sum(record["split"] == "heldout" for record in records) == 6
    assert all(REQUIRED_FIELDS <= record.keys() for record in records)
    assert all(record["gold_sql"] is not None for record in records if record["answerable"])
    assert all(record["gold_sql"] is None for record in records if not record["answerable"])


def test_heldout_requires_explicit_confirmation() -> None:
    with pytest.raises(PermissionError, match="confirm-final"):
        ensure_split_is_allowed("heldout", confirm_final=False)
    ensure_split_is_allowed("heldout", confirm_final=True)


def test_loader_only_returns_requested_split() -> None:
    dev = load_questions(QUESTIONS, "dev")
    heldout = load_questions(QUESTIONS, "heldout")
    assert len(dev) == 24
    assert len(heldout) == 6
    assert all(question["split"] == "dev" for question in dev)
    assert all(question["split"] == "heldout" for question in heldout)


def test_v70_has_independent_dev_and_heldout_splits() -> None:
    dev = load_questions(QUESTIONS_70, "dev")
    heldout = load_questions(QUESTIONS_70, "heldout")
    assert len(dev) == 70
    assert len(heldout) == 28
    assert all(question["benchmark_version"] == "2.0" for question in dev + heldout)


def test_main_benchmark_counts_and_locked_questions() -> None:
    from collections import Counter

    questions = load_questions(QUESTIONS_70, "dev") + load_questions(QUESTIONS_70, "heldout")
    assert Counter(q["difficulty"] for q in questions) == {
        "easy": 22,
        "medium": 35,
        "hard": 19,
        "unanswerable": 22,
    }
    by_id = {q["id"]: q for q in questions}
    assert by_id["Q083"]["exclude_from_accuracy"] is True
    assert not by_id["Q098"].get("exclude_from_accuracy", False)
    assert len(load_questions(Path("eval/adversarial_security.jsonl"), "dev")) == 13
    assert len(load_questions(Path("eval/robustness_noisy.jsonl"), "dev")) == 18


def test_heldout_questions_are_absent_from_prompts() -> None:
    import re

    prompt_text = " ".join(
        path.read_text(encoding="utf-8")
        for path in Path("configs/prompts").rglob("*")
        if path.is_file()
    )

    def normalize(text):
        return re.sub(r"\s+", " ", text).strip().casefold()

    prompt_text = normalize(prompt_text)
    for question in load_questions(QUESTIONS_70, "heldout"):
        assert normalize(question["question_vi"]) not in prompt_text, question["id"]


def test_regenerating_v30_keeps_its_scoring_rules_and_v70_separate(monkeypatch, tmp_path) -> None:
    output = tmp_path / "questions-v30-eval.jsonl"
    monkeypatch.setattr(prepare_questions, "OUTPUT", output)
    prepare_questions.main()
    generated = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
    checked_in = [json.loads(line) for line in QUESTIONS.read_text(encoding="utf-8").splitlines()]
    assert generated == checked_in


def test_medium_scoring_contract_matches_question_wording() -> None:
    dev = {question["id"]: question for question in load_questions(QUESTIONS, "dev")}
    assert all(not dev[qid]["order_matters"] for qid in ("Q013", "Q014", "Q016", "Q019", "Q021"))
    assert all(dev[qid]["legacy_order_matters"] for qid in ("Q013", "Q014", "Q016", "Q019", "Q021"))
    assert dev["Q018"]["score_columns"] == ["makhuyenmai", "tongsotiengiam"]
    assert dev["Q019"]["score_columns"] == ["phuongthuc", "tongtienthanhtoanthanhcong"]
    assert dev["Q013"]["allow_extra_columns"] is True


def test_evaluator_records_question_aligned_and_strict_scores() -> None:
    question = next(q for q in load_questions(QUESTIONS, "dev") if q["id"] == "Q018")

    class FakeClient:
        last_metadata = None

        def complete_once(self, **kwargs):
            return '{"answerable":true,"sql":"SELECT 1","reason":null}'

    class FakeExecutor:
        def execute(self, sql):
            if sql == "SELECT 1":
                return QueryResult(
                    rows=[{"makhuyenmai": "KM1", "tong_sotiengiam": 100}], truncated=False
                )
            return QueryResult(
                rows=[
                    {
                        "khuyenmaiid": 5,
                        "makhuyenmai": "KM1",
                        "sodonsudung": 3,
                        "tongsotiengiam": 100,
                    }
                ],
                truncated=False,
            )

    record = evaluate_question(
        question,
        client=FakeClient(),
        schema_context="schema",
        executor=FakeExecutor(),
        use_cache=False,
    )
    assert record["correct"] is True
    assert record["strict_correct"] is False
    assert record["outcome"] == "match"


def test_evaluator_keeps_previous_order_rule_in_strict_score() -> None:
    question = next(q for q in load_questions(QUESTIONS, "dev") if q["id"] == "Q014")

    class FakeClient:
        last_metadata = None

        def complete_once(self, **kwargs):
            return '{"answerable":true,"sql":"SELECT 1","reason":null}'

    class FakeExecutor:
        def execute(self, sql):
            rows = (
                [{"category": "B", "sales": 20}, {"category": "A", "sales": 10}]
                if sql == "SELECT 1"
                else [{"category": "A", "sales": 10}, {"category": "B", "sales": 20}]
            )
            return QueryResult(rows=rows, truncated=False)

    record = evaluate_question(
        question,
        client=FakeClient(),
        schema_context="schema",
        executor=FakeExecutor(),
        use_cache=False,
    )
    assert record["correct"] is True
    assert record["strict_correct"] is False
