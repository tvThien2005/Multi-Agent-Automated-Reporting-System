import json
from pathlib import Path

import pytest

from eval.run_eval import REQUIRED_FIELDS, ensure_split_is_allowed, evaluate_question, load_questions
from src.schemas import QueryResult


QUESTIONS = Path("eval/questions.jsonl")


def test_question_file_is_complete_and_split_before_eval() -> None:
    records = [json.loads(line) for line in QUESTIONS.read_text(encoding="utf-8").splitlines() if line]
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
                return QueryResult(rows=[{"makhuyenmai": "KM1", "tong_sotiengiam": 100}], truncated=False)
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
        question, client=FakeClient(), schema_context="schema", executor=FakeExecutor(), use_cache=False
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
        question, client=FakeClient(), schema_context="schema", executor=FakeExecutor(), use_cache=False
    )
    assert record["correct"] is True
    assert record["strict_correct"] is False
