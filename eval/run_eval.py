"""Run either Text-to-SQL benchmark with resumable, reproducible checkpoints."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Any

# Allow both `python eval/run_eval.py` and `python -m eval.run_eval`.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv  # noqa: E402

from src.agents.baseline_sql import (  # noqa: E402
    BaselineResponseError,
    OpenAICompatibleClient,
    SYSTEM_PROMPT,
    parse_baseline_answer,
    read_schema_context,
)
from src.eval.compare import results_match  # noqa: E402
from src.llm.client import LLMRequestError  # noqa: E402
from src.safety.executor import ReadOnlyExecutor  # noqa: E402


REQUIRED_FIELDS = {"id", "question_vi", "difficulty", "answerable", "gold_sql", "split", "tags", "order_matters"}
VALID_SPLITS = {"dev", "heldout"}


def ensure_split_is_allowed(split: str, confirm_final: bool) -> None:
    if split not in VALID_SPLITS:
        raise ValueError(f"Unknown split '{split}'. Choose one of {sorted(VALID_SPLITS)}.")
    if split == "heldout" and not confirm_final:
        raise PermissionError("Held-out evaluation requires --split heldout --confirm-final.")


def load_questions(path: Path, split: str) -> list[dict[str, Any]]:
    questions: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            question = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON at {path}:{line_number}") from exc
        if not isinstance(question, dict):
            raise ValueError(f"Question must be an object at {path}:{line_number}")
        missing = REQUIRED_FIELDS - question.keys()
        if missing:
            raise ValueError(f"Missing {sorted(missing)} at {path}:{line_number}")
        if not isinstance(question["id"], str) or not question["id"].strip():
            raise ValueError(f"Invalid question ID at {path}:{line_number}")
        if question["id"] in seen:
            raise ValueError(f"Duplicate question ID: {question['id']}")
        seen.add(question["id"])
        if question["split"] not in VALID_SPLITS:
            raise ValueError(f"Invalid split for {question['id']}: {question['split']}")
        if not isinstance(question["order_matters"], bool):
            raise ValueError(f"Invalid order_matters at {path}:{line_number}")
        if not isinstance(question.get("ignore_column_order", False), bool):
            raise ValueError(f"Invalid ignore_column_order at {path}:{line_number}")
        if question["answerable"] and not question["gold_sql"]:
            raise ValueError(f"Missing gold_sql for {question['id']}")
        if not question["answerable"] and question["gold_sql"] is not None:
            raise ValueError(f"Unexpected gold_sql for {question['id']}")
        score_columns = question.get("score_columns")
        if score_columns is not None and (
            not isinstance(score_columns, list)
            or not score_columns
            or any(not isinstance(column, str) or not column for column in score_columns)
            or len(score_columns) != len({column.lower() for column in score_columns})
        ):
            raise ValueError(f"Invalid score_columns at {path}:{line_number}")
        if not isinstance(question.get("allow_extra_columns", False), bool):
            raise ValueError(f"Invalid allow_extra_columns at {path}:{line_number}")
        if not isinstance(question.get("legacy_order_matters", question["order_matters"]), bool):
            raise ValueError(f"Invalid legacy_order_matters at {path}:{line_number}")
        expected_columns = question.get("expected_columns")
        if expected_columns is not None and (
            not isinstance(expected_columns, list)
            or (question["answerable"] and not expected_columns)
            or any(not isinstance(column, str) or not column for column in expected_columns)
        ):
            raise ValueError(f"Invalid expected_columns at {path}:{line_number}")
        question_split = question["split"]
        if question_split == split:
            questions.append(question)
    return questions


def table_names_from_schema(schema_context: str) -> set[str]:
    import re

    return set(
        re.findall(
            r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([A-Za-z_][A-Za-z0-9_]*)",
            schema_context,
            re.I,
        )
    )


def evaluate_question(
    question: dict[str, Any],
    *,
    client: OpenAICompatibleClient,
    schema_context: str,
    executor: ReadOnlyExecutor,
    use_cache: bool,
) -> dict[str, Any]:
    started = perf_counter()
    record: dict[str, Any] = {
        "id": question["id"],
        "difficulty": question["difficulty"],
        "answerable_expected": question["answerable"],
        "correct": False,
        "strict_correct": False,
        "refusal_category": question.get("refusal_category"),
    }
    try:
        raw_response = client.complete_once(
            schema_context=schema_context,
            question_vi=question["question_vi"],
            use_cache=use_cache,
        )
        answer = parse_baseline_answer(raw_response)
        if client.last_metadata is not None:
            record["request_attempts"] = client.last_metadata.attempts
            record["cache_hit"] = client.last_metadata.cached
        record.update({"answerable_predicted": answer.answerable, "sql": answer.sql, "reason": answer.reason})
        if not question["answerable"]:
            record["correct"] = not answer.answerable
            record["strict_correct"] = record["correct"]
            record["outcome"] = "correct_refusal" if record["correct"] else "incorrect_refusal"
            record["refusal_reason_review_required"] = True
        elif not answer.answerable:
            record["outcome"] = "unexpected_refusal"
        else:
            gold_result = executor.execute(question["gold_sql"])
            agent_result = executor.execute(answer.sql or "")
            if gold_result.truncated or agent_result.truncated:
                record["outcome"] = "truncated_result"
            else:
                record["strict_correct"] = results_match(
                    gold_result.rows,
                    agent_result.rows,
                    order_matters=question.get("legacy_order_matters", question["order_matters"]),
                    ignore_column_order=question.get("ignore_column_order", False),
                )
                record["correct"] = results_match(
                    gold_result.rows,
                    agent_result.rows,
                    order_matters=question.get("order_matters", False),
                    ignore_column_order=question.get("ignore_column_order", False),
                    score_columns=question.get("score_columns"),
                    allow_extra_columns=question.get("allow_extra_columns", False),
                )
                record["outcome"] = "match" if record["correct"] else "wrong_result"
    except BaselineResponseError as exc:
        record.update({"outcome": "invalid_model_response", "error": str(exc)})
    except LLMRequestError as exc:
        err_msg = str(exc)
        if exc.status_code == 400 and (
            "Failed to generate JSON" in err_msg
            or "Failed to validate JSON" in err_msg
        ):
            record.update({"outcome": "invalid_model_response", "error": err_msg})
        else:
            record.update(
                {
                    "outcome": "api_error",
                    "error": err_msg,
                    "http_status": exc.status_code,
                    "retry_after_seconds": exc.retry_after_seconds,
                    "daily_limit": exc.daily_limit,
                }
            )
    except Exception as exc:  # Preserve an error per question; evaluation continues.
        record.update({"outcome": "execution_error", "error": f"{type(exc).__name__}: {exc}"})
    record["latency_seconds"] = round(perf_counter() - started, 3)
    return record


def preflight_gold_sql(questions: list[dict[str, Any]], executor: ReadOnlyExecutor) -> list[str]:
    """Run every answerable gold query before spending any LLM calls."""
    errors: list[str] = []
    for question in questions:
        if not question["answerable"]:
            continue
        try:
            gold_result = executor.execute(question["gold_sql"])
            if gold_result.truncated:
                errors.append(f"{question['id']}: gold result exceeds the executor row limit")
            expected_columns = question.get("expected_columns")
            if expected_columns and gold_result.rows:
                if list(gold_result.rows[0]) != expected_columns:
                    errors.append(f"{question['id']}: expected_columns differ from gold SQL output")
            score_columns = question.get("score_columns")
            if score_columns and gold_result.rows:
                available = {column.lower() for column in gold_result.rows[0]}
                if any(column.lower() not in available for column in score_columns):
                    errors.append(f"{question['id']}: score_columns not found in gold SQL output")
        except Exception as exc:
            errors.append(f"{question['id']}: {type(exc).__name__}: {exc}")
    return errors


def summarize(records: list[dict[str, Any]], *, field: str = "correct") -> dict[str, Any]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    grouped["overall"] = records
    grouped["sql_execution"] = [r for r in records if r["answerable_expected"]]
    grouped["refusal_behavior"] = [r for r in records if not r["answerable_expected"]]
    for record in records:
        grouped[record["difficulty"]].append(record)
        if record.get("refusal_category"):
            grouped["refusal_" + record["refusal_category"]].append(record)
    summary = {}
    for name, group in grouped.items():
        scored = [r for r in group if r.get("outcome") != "api_error"]
        summary[name] = {
            "total": len(group),
            "scored_total": len(scored),
            "api_errors": len(group) - len(scored),
            "correct": sum(record.get(field, False) for record in scored),
            "accuracy": (
                round(sum(record.get(field, False) for record in scored) / len(scored), 4)
                if scored else None
            ),
        }
    return summary


def is_evaluated(record):
    # Wrong SQL or invalid structured output is still an evaluated answer; do
    # not spend tokens repeatedly until a model gets it right.
    return record.get("outcome") not in {None, "api_error"} and not (
        record.get("outcome") == "execution_error"
        and "LLM request failed" in record.get("error", "")
    )


def evaluate_questions(
    questions,
    *,
    client,
    schema_context,
    executor,
    initial_records=(),
    on_result=None,
    runs=1,
    delay_seconds=55.0,
    use_cache=True,
):
    tasks = [(run, question) for run in range(1, runs + 1) for question in questions]
    by_key = {(r.get("run", 1), r["id"]): r for r in initial_records}

    def current():
        return [by_key[(run, q["id"])] for run, q in tasks if (run, q["id"]) in by_key]

    for index, (run, question) in enumerate(tasks, start=1):
        key = (run, question["id"])
        previous = by_key.get(key)
        if previous and is_evaluated(previous):
            print(f"[{index}/{len(tasks)}] {question['id']}: skipped (already evaluated)", flush=True)
            continue
        record = evaluate_question(
            question, client=client, schema_context=schema_context,
            executor=executor, use_cache=use_cache,
        )
        record["run"] = run
        by_key[key] = record
        if on_result:
            on_result(current())
        print(f"[{index}/{len(tasks)}] {question['id']}: {record['outcome']}", flush=True)
        if record.get("error"):
            print(record["error"], file=sys.stderr, flush=True)
        if record.get("outcome") == "api_error":
            print("API unavailable; progress saved for resume.", file=sys.stderr)
            break
        if delay_seconds and any(
            not is_evaluated(by_key.get((next_run, next_q["id"]), {}))
            for next_run, next_q in tasks[index:]
        ):
            time.sleep(delay_seconds)
    return current()


def save_checkpoint(path, metadata, records, questions, *, interrupted=False):
    tasks = [
        (run, q["id"])
        for run in range(1, metadata["runs"] + 1)
        for q in questions
    ]
    completed_keys = {(r.get("run", 1), r["id"]) for r in records if is_evaluated(r)}
    def label(task):
        return task[1] if metadata["runs"] == 1 else f"run{task[0]}:{task[1]}"
    completed = [label(task) for task in tasks if task in completed_keys]
    pending = [label(task) for task in tasks if task not in completed_keys]
    api_errors = sum(not is_evaluated(r) for r in records)
    result = {
        **metadata,
        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "completed" if not pending else ("interrupted" if interrupted else "incomplete"),
        "requested_questions": len(tasks),
        "attempted_questions": len(records),
        "unattempted_questions": len(tasks) - len(records),
        "api_errors": api_errors,
        "completed_question_ids": completed,
        "pending_question_ids": pending,
        "summary": summarize(records),
        "strict_summary": summarize(records, field="strict_correct"),
        "records": records,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return result


def load_checkpoint(path, metadata, questions):
    saved = json.loads(path.read_text(encoding="utf-8"))
    for key in (
        "model",
        "base_url",
        "config",
        "split",
        "runs",
        "question_limit",
        "questions_sha256",
        "schema_sha256",
        "business_notes_sha256",
        "ddl_schema_sha256",
        "schema_context_sha256",
        "prompt_sha256",
        "completion_settings",
        "scoring_version",
        "seed_profile",
    ):
        if saved.get(key) != metadata.get(key):
            raise ValueError(f"Cannot resume: {key} differs from {path}. Use a new --output file.")
    allowed = {q["id"] for q in questions}
    records = saved["records"]
    if any(r["id"] not in allowed for r in records):
        raise ValueError(
            "Cannot resume into a smaller question subset; remove --limit or use a new --output."
        )
    keys = [(r.get("run", 1), r["id"]) for r in records]
    if len(set(keys)) != len(keys):
        raise ValueError(f"Duplicate record/run pairs in {path}")
    if any(run < 1 or run > metadata["runs"] for run, _ in keys):
        raise ValueError(f"Invalid run number in {path}")
    # Normalize old API errors so summaries do not count them as model mistakes.
    return [{**r, "outcome": "api_error"} if not is_evaluated(r) else r for r in records]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--schema", type=Path,
        help="Schema context for the LLM; defaults by benchmark (compact for v30, DDL for v70).",
    )
    parser.add_argument(
        "--business-notes", type=Path,
        help="Additional business notes; defaults to configs/business_notes.md for v70.",
    )
    parser.add_argument(
        "--ddl-schema", type=Path, default=Path("db/init/01_schema.sql"),
        help="DDL used to derive the SQL guard table allowlist.",
    )
    parser.add_argument("--questions", type=Path, default=Path("eval/questions.jsonl"))
    parser.add_argument("--split", default="dev", help="Dataset split to evaluate (default: dev).")
    parser.add_argument("--confirm-final", action="store_true", help="Required when evaluating locked heldout data.")
    parser.add_argument("--config", default="baseline_sql", help="Model agent profile in configs/models.yaml.")
    parser.add_argument("--runs", type=int, default=1, help="Repeated complete evaluation runs (default: 1).")
    parser.add_argument("--limit", type=int, help="First N development questions for a smoke run.")
    parser.add_argument(
        "--delay-seconds", type=float, default=55.0,
        help="Wait between questions to respect Groq TPM (default: 55 seconds).",
    )
    parser.add_argument("--no-cache", action="store_true", help="Disable the on-disk LLM response cache.")
    parser.add_argument(
        "--preflight-only",
        action="store_true",
        help="Validate all gold SQL against the database, without calling the LLM.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Checkpoint JSON; default is eval/results/baseline_<split>.json.",
    )
    parser.add_argument(
        "--resume", type=Path, help="Continue an existing result JSON; skip evaluated IDs."
    )
    args = parser.parse_args(argv)
    if args.split == "heldout" and not args.confirm_final:
        parser.error("Held-out questions are reserved for final evaluation; add --confirm-final.")
    if args.limit is not None and (args.limit <= 0 or args.split != "dev"):
        parser.error("--limit must be positive and may only be used with --split dev.")
    if args.runs < 1 or args.delay_seconds < 0:
        parser.error("--runs must be positive and --delay-seconds cannot be negative.")
    return args


def main() -> int:
    args = parse_args()
    load_dotenv()
    questions = load_questions(args.questions, args.split)
    if args.limit is not None:
        questions = questions[: args.limit]
    if not questions:
        print(f"No questions in split '{args.split}'.", file=sys.stderr)
        return 2

    is_v70 = all(q.get("benchmark_version") == "2.0" for q in questions)
    schema_path = args.schema or Path(
        "db/init/01_schema.sql" if is_v70 else "configs/prompts/schema_prompt.yaml"
    )
    notes_path = args.business_notes or (
        Path("configs/business_notes.md") if is_v70 else None
    )
    schema_source = read_schema_context(schema_path)
    schema_context = schema_source
    if notes_path is not None:
        schema_context += "\nBusiness notes:\n" + notes_path.read_text(encoding="utf-8")
    ddl_schema = read_schema_context(args.ddl_schema)
    executor = ReadOnlyExecutor.from_environment(
        allowed_tables=table_names_from_schema(ddl_schema)
    )
    try:
        seed_profile = executor.execute(
            "SELECT COUNT(*) AS orders, MIN(ngaydat) AS start_date, "
            "MAX(ngaydat) AS end_date FROM don_hang"
        ).rows[0]
    except Exception as exc:
        print(f"Cannot read PostgreSQL seed profile: {exc}", file=sys.stderr)
        return 2
    if not seed_profile["orders"]:
        print("Database has no orders; seed it before evaluation.", file=sys.stderr)
        return 2
    gold_errors = preflight_gold_sql(questions, executor)
    if gold_errors:
        print("Gold SQL preflight failed; no LLM calls were made:", file=sys.stderr)
        print("\n".join(gold_errors), file=sys.stderr)
        return 2
    if args.preflight_only:
        print(f"Gold SQL preflight passed for {len(questions)} questions; no LLM calls were made.")
        return 0

    client = OpenAICompatibleClient.from_config(args.config)
    questions_hash = hashlib.sha256(args.questions.read_bytes()).hexdigest()
    if is_v70:
        benchmark = "v70"
    elif args.questions.name == "questions-v30-eval.jsonl":
        benchmark = "v30"
    else:
        benchmark = f"{args.questions.stem}_{questions_hash[:8]}"
    suffix = f"_limit{args.limit}" if args.limit is not None else ""
    if args.runs > 1:
        suffix += f"_runs{args.runs}"
    default_output = Path("eval/results") / f"baseline_{benchmark}_{args.split}{suffix}.json"
    output = args.output or args.resume or default_output
    metadata = {
        "run_at_utc": datetime.now(timezone.utc).isoformat(),
        "benchmark": benchmark,
        "benchmark_versions": sorted({q.get("benchmark_version", "legacy") for q in questions}),
        "provisional": any(q.get("review_status") != "approved" for q in questions),
        "benchmark_review_status": sorted(
            {q.get("review_status", "unspecified") for q in questions}
        ),
        "question_limit": args.limit,
        "questions_file": str(args.questions),
        "questions_sha256": questions_hash,
        "schema_prompt_file": str(schema_path),
        "schema_sha256": hashlib.sha256(
            schema_source.encode("utf-8")
            if schema_path.suffix in {".yaml", ".yml"}
            else schema_path.read_bytes()
        ).hexdigest(),
        "business_notes_file": str(notes_path) if notes_path else None,
        "business_notes_sha256": (
            hashlib.sha256(notes_path.read_bytes()).hexdigest() if notes_path else None
        ),
        "ddl_schema_file": str(args.ddl_schema),
        "ddl_schema_sha256": hashlib.sha256(args.ddl_schema.read_bytes()).hexdigest(),
        "schema_context_sha256": hashlib.sha256(schema_context.encode("utf-8")).hexdigest(),
        "split": args.split,
        "config": args.config,
        "runs": args.runs,
        "cache_enabled": not args.no_cache,
        "model": client.model,
        "base_url": client.base_url,
        "prompt_sha256": hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest(),
        "completion_settings": {
            "temperature": getattr(client, "temperature", 0.0),
            "max_tokens": getattr(client, "max_tokens", 1200),
            "response_format": "json_schema",
            "reasoning_effort": "low",
            "max_transport_retries": 3,
        },
        "seed_profile": seed_profile,
        "delay_seconds": args.delay_seconds,
        "scoring_version": "question_aligned_v2",
        "one_model_completion_per_question": True,
    }
    source = args.resume or (output if output.exists() else None)
    try:
        records = load_checkpoint(source, metadata, questions) if source else []
    except (ValueError, OSError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if source:
        metadata["run_at_utc"] = json.loads(source.read_text(encoding="utf-8"))["run_at_utc"]
        metadata["resumed_from"] = str(source)
        print(f"Resuming {source}: {sum(is_evaluated(r) for r in records)} questions already scored.")
    result = save_checkpoint(output, metadata, records, questions)
    print(f"Checkpoint: {output}", flush=True)

    def checkpoint(updated):
        nonlocal result
        result = save_checkpoint(output, metadata, updated, questions)

    try:
        records = evaluate_questions(
            questions,
            client=client,
            schema_context=schema_context,
            executor=executor,
            initial_records=records,
            on_result=checkpoint,
            runs=args.runs,
            delay_seconds=args.delay_seconds,
            use_cache=not args.no_cache,
        )
    except KeyboardInterrupt:
        save_checkpoint(output, metadata, result["records"], questions, interrupted=True)
        print(f"Interrupted; resume with --resume {output}.", file=sys.stderr)
        return 130
    result = save_checkpoint(output, metadata, records, questions)
    for group, values in result["summary"].items():
        accuracy = values["accuracy"] if values["accuracy"] is not None else "N/A"
        print(
            f"{group:20} {values['correct']}/{values['scored_total']} scored  "
            f"accuracy={accuracy}  API errors={values['api_errors']}"
        )
    if result["pending_question_ids"]:
        print(
            f"Pending: {len(result['pending_question_ids'])} questions; resume the same file.",
            file=sys.stderr,
        )
    print(f"Saved results to {output}")
    return 1 if result["pending_question_ids"] else 0

if __name__ == "__main__":
    raise SystemExit(main())
