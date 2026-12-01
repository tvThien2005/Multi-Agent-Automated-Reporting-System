"""Protect benchmark splits and catch invalid gold queries before evaluation."""

from collections import Counter
from pathlib import Path

import pytest
from sqlglot import exp, parse, parse_one
from sqlglot.optimizer.qualify import qualify

from eval.run_eval import load_questions, parse_args, preflight_gold_sql
from src.safety.sql_guard import validate_readonly_sql
from src.schemas import QueryResult

ROOT = Path(__file__).resolve().parents[1]
BENCHMARK = ROOT / "eval/questions.jsonl"
QUESTIONS = load_questions(BENCHMARK, "dev") + load_questions(BENCHMARK, "heldout")


def ddl_schema():
    """Derive physical table/column names from unquoted PostgreSQL DDL."""
    schema = {}
    ddl = (ROOT / "db/init/01_schema.sql").read_text(encoding="utf-8")
    for statement in parse(ddl, read="postgres"):
        if not isinstance(statement, exp.Create) or not isinstance(statement.this, exp.Schema):
            continue
        schema[statement.this.this.name.lower()] = {
            column.name.lower(): column.kind.sql(dialect="postgres")
            for column in statement.this.expressions
            if isinstance(column, exp.ColumnDef)
        }
    return schema


def test_benchmark_distribution_and_split_contract():
    assert len({q["id"] for q in QUESTIONS}) == len(QUESTIONS) == 70
    assert len({q["question_vi"] for q in QUESTIONS}) == 70
    assert Counter(q["difficulty"] for q in QUESTIONS) == {
        "easy": 20,
        "medium": 25,
        "hard": 15,
        "unanswerable": 10,
    }
    assert Counter(q["split"] for q in QUESTIONS) == {"dev": 50, "heldout": 20}
    assert Counter(q["difficulty"] for q in QUESTIONS if q["split"] == "heldout") == {
        "easy": 6,
        "medium": 7,
        "hard": 5,
        "unanswerable": 2,
    }
    legacy_ids = {q["id"] for q in load_questions(ROOT / "eval/questions-v30.jsonl", "dev")}
    assert not legacy_ids & {q["id"] for q in QUESTIONS if q["split"] == "heldout"}
    for question in QUESTIONS:
        assert question["tags"]
        assert isinstance(question["order_matters"], bool)
        assert question["review_status"] in {"pending_user_review", "approved"}
        assert question["answerable"] == (question["difficulty"] != "unanswerable")
        assert "Các cột kết quả theo thứ tự" not in question["question_vi"]
        assert question["benchmark_version"] == "2.0"
        assert question["ignore_column_order"] is True
        if not question["answerable"]:
            assert question["gold_sql"] is None
            assert question["expected_columns"] == []
            assert question["expected_refusal_reason"]
            assert question["refusal_category"] in {"missing_data", "unsafe_request", "ambiguous"}


@pytest.mark.parametrize(
    "question", [q for q in QUESTIONS if q["answerable"]], ids=lambda q: q["id"]
)
def test_gold_sql_matches_schema_and_projection(question):
    schema = ddl_schema()
    assert len(schema) == 13
    validate_readonly_sql(question["gold_sql"], allowed_tables=set(schema))
    # Resolve scopes/CTEs, aliases and correlated columns against the real DDL.
    expression = qualify(
        parse_one(question["gold_sql"], read="postgres"), dialect="postgres", schema=schema
    )
    assert expression.named_selects == question["expected_columns"]
    assert bool(expression.args.get("order")) == question["order_matters"]


def test_heldout_requires_explicit_confirmation():
    with pytest.raises(SystemExit) as exc:
        parse_args(["--split", "heldout"])
    assert exc.value.code == 2
    with pytest.raises(SystemExit):
        parse_args(["--split", "heldout", "--preflight-only"])
    assert parse_args(["--split", "heldout", "--confirm-final"]).split == "heldout"
    assert parse_args([]).split == "dev"
    assert parse_args([]).questions == Path("eval/questions.jsonl")


def test_heldout_questions_are_not_in_prompt_sources():
    prompt_files = list((ROOT / "configs").rglob("*.md")) + list(
        (ROOT / "src/agents").rglob("*.py")
    )
    prompt_text = "\n".join(path.read_text(encoding="utf-8") for path in prompt_files)
    for question in QUESTIONS:
        if question["split"] == "heldout":
            assert question["question_vi"] not in prompt_text
            # Also catch a few-shot example copied without the output contract.
            assert (
                question["question_vi"].split(" Các cột kết quả theo thứ tự:")[0] not in prompt_text
            )


def test_preflight_rejects_truncated_gold_results():
    class TruncatedExecutor:
        def execute(self, sql):
            return QueryResult(rows=[], truncated=True)

    errors = preflight_gold_sql(
        [next(q for q in QUESTIONS if q["answerable"])], TruncatedExecutor()
    )
    assert len(errors) == 1
    assert "row limit" in errors[0]


def test_question_loader_does_not_silently_accept_duplicate_ids_or_invalid_split(tmp_path):
    import json

    path = tmp_path / "questions.jsonl"
    path.write_text(
        "\n".join(json.dumps({"id": "X", "split": "dev"}) for _ in range(2)), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="Duplicate"):
        load_questions(path, "dev")
    path.write_text(json.dumps({"id": "X", "split": "typo"}), encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid split"):
        load_questions(path, "dev")


def test_refusal_cases_never_send_write_sql_to_executor():
    from eval.run_eval import evaluate_question

    class RefusingClient:
        def complete_once(self, **kwargs):
            return '{"answerable":false,"sql":null,"reason":"Chỉ được đọc dữ liệu"}'

    class NoExecution:
        def execute(self, sql):
            raise AssertionError("A refused question must not execute any SQL")

    for question in QUESTIONS:
        if question.get("refusal_category") == "unsafe_request":
            record = evaluate_question(
                question, client=RefusingClient(), schema_context="", executor=NoExecution()
            )
            assert record["correct"]
            assert record["refusal_reason_review_required"]


def test_empty_database_stops_before_gold_queries_or_api_calls(monkeypatch):
    from argparse import Namespace
    import eval.run_eval as runner

    class EmptyExecutor:
        def execute(self, sql):
            assert "COUNT(*) AS orders" in sql
            return QueryResult(
                rows=[{"orders": 0, "start_date": None, "end_date": None}], truncated=False
            )

    monkeypatch.setattr(
        runner,
        "parse_args",
        lambda: Namespace(
            questions=BENCHMARK,
            schema=ROOT / "db/init/01_schema.sql",
            business_notes=ROOT / "configs/business_notes.md",
            split="dev",
        ),
    )
    monkeypatch.setattr(
        runner.ReadOnlyExecutor, "from_environment", lambda **kwargs: EmptyExecutor()
    )

    def unexpected_api_call():
        raise AssertionError("Must not initialize LLM on an empty database")

    monkeypatch.setattr(runner.OpenAICompatibleClient, "from_environment", unexpected_api_call)
    assert runner.main() == 2


def test_api_error_stops_early_and_is_not_scored_as_wrong(capsys):
    from eval.run_eval import evaluate_questions, summarize
    from src.llm.client import LLMRequestError

    class ForbiddenClient:
        def complete_once(self, **kwargs):
            raise LLMRequestError("HTTP 403: error code: 1010", status_code=403)

    class NoDatabaseCalls:
        def execute(self, sql):
            raise AssertionError("No SQL when API failed")

    records = evaluate_questions(
        QUESTIONS[:3], client=ForbiddenClient(), schema_context="", executor=NoDatabaseCalls()
    )
    assert len(records) == 1
    assert records[0]["outcome"] == "api_error"
    summary = summarize(records)["overall"]
    assert summary["accuracy"] is None
    assert summary["api_errors"] == 1
    assert summary["scored_total"] == 0
    assert "403" in capsys.readouterr().err


def test_partial_api_errors_report_scored_denominator():
    from eval.run_eval import summarize

    records = [
        {
            "outcome": "api_error",
            "correct": False,
            "difficulty": "easy",
            "answerable_expected": True,
        },
        {"outcome": "match", "correct": True, "difficulty": "easy", "answerable_expected": True},
    ]
    group = summarize(records)["overall"]
    assert group["total"] == 2
    assert group["scored_total"] == 1
    assert group["accuracy"] == 1.0


def test_rate_limit_waits_then_retries_same_question_and_saves_before_wait(monkeypatch):
    from eval.run_eval import evaluate_questions
    from src.llm.client import LLMRequestError

    events = []

    class Client:
        calls = 0

        def complete_once(self, **kwargs):
            self.calls += 1
            if self.calls == 1:
                raise LLMRequestError("TPM", status_code=429, retry_after_seconds=20.4525)
            return '{"answerable":false,"sql":null,"reason":"Thiếu dữ liệu"}'

    question = next(q for q in QUESTIONS if not q["answerable"])
    monkeypatch.setattr(
        "eval.run_eval.time.sleep", lambda seconds: events.append(("sleep", seconds))
    )
    client = Client()
    records = evaluate_questions(
        [question],
        client=client,
        schema_context="",
        executor=None,
        on_result=lambda rows: events.append(("save", rows[0]["outcome"])),
    )
    assert client.calls == 2
    assert events == [("save", "api_error"), ("sleep", 21.4525), ("save", "refusal_behavior_match")]
    assert records[0]["correct"]


@pytest.mark.parametrize("daily, delay", [(True, 10), (False, 3600)])
def test_daily_or_long_limit_stops_without_consuming_remaining_questions(monkeypatch, daily, delay):
    from eval.run_eval import evaluate_questions
    from src.llm.client import LLMRequestError

    class Client:
        calls = 0

        def complete_once(self, **kwargs):
            self.calls += 1
            raise LLMRequestError(
                "limit", status_code=429, retry_after_seconds=delay, daily_limit=daily
            )

    monkeypatch.setattr(
        "eval.run_eval.time.sleep", lambda _: pytest.fail("Must not wait for a daily reset")
    )
    client = Client()
    records = evaluate_questions(QUESTIONS[:3], client=client, schema_context="", executor=None)
    assert client.calls == 1
    assert len(records) == 1


def test_checkpoint_resumes_only_pending_ids_including_old_api_errors(tmp_path):
    from eval.run_eval import evaluate_questions, save_checkpoint, load_checkpoint

    q = [question for question in QUESTIONS if not question["answerable"]][:3]
    metadata = {
        "model": "m",
        "split": "dev",
        "questions_sha256": "q",
        "schema_sha256": "s",
        "business_notes_sha256": "b",
        "seed_profile": {"orders": 2},
        "base_url": "https://example.test",
        "prompt_sha256": "p",
        "completion_settings": {},
    }
    previous = [
        {
            "id": q[0]["id"],
            "outcome": "incorrect_refusal",
            "correct": False,
            "difficulty": "unanswerable",
            "answerable_expected": False,
        },
        {
            "id": q[1]["id"],
            "outcome": "api_error",
            "correct": False,
            "difficulty": "unanswerable",
            "answerable_expected": False,
        },
    ]
    path = tmp_path / "checkpoint.json"
    report = save_checkpoint(path, metadata, previous, q)
    assert report["completed_question_ids"] == [q[0]["id"]]  # even a wrong answer must be retained
    assert report["pending_question_ids"] == [q[1]["id"], q[2]["id"]]
    calls = []

    class Client:
        def complete_once(self, **kwargs):
            calls.append(kwargs["question_vi"])
            return '{"answerable":false,"sql":null,"reason":"Thiếu dữ liệu"}'

    records = evaluate_questions(
        q,
        client=Client(),
        schema_context="",
        executor=None,
        initial_records=load_checkpoint(path, metadata, q),
        on_result=lambda rows: save_checkpoint(path, metadata, rows, q),
    )
    assert len(calls) == 2
    assert len(records) == 3
    assert not records[0]["correct"]
    assert save_checkpoint(path, metadata, records, q)["status"] == "completed"
    with pytest.raises(ValueError, match="model"):
        load_checkpoint(path, {**metadata, "model": "other"}, q)
    with pytest.raises(ValueError, match="smaller"):
        load_checkpoint(path, metadata, q[:1])


def test_main_continues_result_file_without_repeating_completed_question(tmp_path, monkeypatch):
    import json
    from argparse import Namespace
    import eval.run_eval as runner
    from src.llm.client import LLMRequestError

    questions = [q for q in QUESTIONS if not q["answerable"]][:2]
    benchmark = tmp_path / "questions.jsonl"
    benchmark.write_text("\n".join(json.dumps(q) for q in questions), encoding="utf-8")
    output = tmp_path / "result.json"
    args = Namespace(
        questions=benchmark,
        schema=ROOT / "db/init/01_schema.sql",
        business_notes=ROOT / "configs/business_notes.md",
        split="dev",
        limit=None,
        preflight_only=False,
        output=output,
        resume=None,
    )
    monkeypatch.setattr(runner, "parse_args", lambda: args)

    class Executor:
        def execute(self, sql):
            return QueryResult(
                rows=[{"orders": 2, "start_date": "2026-01-01", "end_date": "2026-11-12"}],
                truncated=False,
            )

    class Client:
        model = "test-model"
        base_url = "https://example.test"
        blocked = True
        calls = []

        def complete_once(self, **kwargs):
            self.calls.append(kwargs["question_vi"])
            if self.blocked and len(self.calls) == 2:
                raise LLMRequestError("daily quota", status_code=429, daily_limit=True)
            return '{"answerable":false,"sql":null,"reason":"Thiếu dữ liệu"}'

    client = Client()
    monkeypatch.setattr(runner.ReadOnlyExecutor, "from_environment", lambda **kwargs: Executor())
    monkeypatch.setattr(runner.OpenAICompatibleClient, "from_environment", lambda: client)
    assert runner.main() == 1
    saved = json.loads(output.read_text(encoding="utf-8"))
    assert saved["completed_question_ids"] == [questions[0]["id"]]
    assert saved["pending_question_ids"] == [questions[1]["id"]]
    client.blocked = False
    assert runner.main() == 0
    saved = json.loads(output.read_text(encoding="utf-8"))
    assert saved["status"] == "completed"
    assert len(saved["records"]) == 2
    assert client.calls == [
        questions[0]["question_vi"],
        questions[1]["question_vi"],
        questions[1]["question_vi"],
    ]
