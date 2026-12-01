"""Run the one-shot Text-to-SQL baseline and persist reproducible results."""

from __future__ import annotations

import argparse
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
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            question = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON at {path}:{line_number}") from exc
        missing = REQUIRED_FIELDS - question.keys()
        if missing:
            raise ValueError(f"Missing {sorted(missing)} at {path}:{line_number}")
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
        question_split = question["split"]
        if question_split == split:
            questions.append(question)
    return questions


def table_names_from_schema(schema_context: str) -> set[str]:
    import re

    return set(re.findall(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([A-Za-z_][A-Za-z0-9_]*)", schema_context, re.I))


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
    except LLMRequestError:
        raise
    except BaselineResponseError as exc:
        record.update({"outcome": "invalid_model_response", "error": str(exc)})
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
    for record in records:
        grouped[record["difficulty"]].append(record)
    return {
        name: {
            "total": len(group),
            "correct": sum(record[field] for record in group),
            "accuracy": round(sum(record[field] for record in group) / len(group), 4) if group else None,
        }
        for name, group in grouped.items()
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--schema", type=Path, default=Path("configs/schema_prompt.txt"),
        help="Schema and business context sent to the LLM (default: configs/schema_prompt.txt).",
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
    parser.add_argument(
        "--delay-seconds", type=float, default=30.0,
        help="Wait between questions to respect Groq TPM (default: 65 seconds).",
    )
    parser.add_argument("--no-cache", action="store_true", help="Disable the on-disk LLM response cache.")
    parser.add_argument(
        "--preflight-only",
        action="store_true",
        help="Validate all gold SQL against the database, without calling the LLM.",
    )
    parser.add_argument("--output", type=Path, help="Result JSON path; default is eval/results/baseline_<UTC>.json")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    load_dotenv()
    try:
        ensure_split_is_allowed(args.split, args.confirm_final)
    except (ValueError, PermissionError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.runs < 1:
        print("--runs must be at least 1.", file=sys.stderr)
        return 2
    if args.delay_seconds < 0:
        print("--delay-seconds cannot be negative.", file=sys.stderr)
        return 2
    schema_context = read_schema_context(args.schema)
    questions = load_questions(args.questions, args.split)
    if not questions:
        print(f"No questions in split '{args.split}'.", file=sys.stderr)
        return 2
    ddl_schema = read_schema_context(args.ddl_schema)
    executor = ReadOnlyExecutor.from_environment(allowed_tables=table_names_from_schema(ddl_schema))
    gold_errors = preflight_gold_sql(questions, executor)
    if gold_errors:
        print("Gold SQL preflight failed; no LLM calls were made:", file=sys.stderr)
        print("\n".join(gold_errors), file=sys.stderr)
        return 2
    if args.preflight_only:
        print(f"Gold SQL preflight passed for {len(questions)} questions; no LLM calls were made.")
        return 0
    client = OpenAICompatibleClient.from_config(args.config)
    records = []
    total_questions = args.runs * len(questions)
    try:
        for run_number in range(1, args.runs + 1):
            for question in questions:
                record = evaluate_question(
                    question,
                    client=client,
                    schema_context=schema_context,
                    executor=executor,
                    use_cache=not args.no_cache,
                )
                record["run"] = run_number
                records.append(record)
                print(
                    f"Run {run_number}/{args.runs}: {question['id']} "
                    f"{record['outcome']} ({len(records)}/{total_questions})", flush=True
                )
                if len(records) < total_questions and args.delay_seconds:
                    time.sleep(args.delay_seconds)
    except LLMRequestError as exc:
        print(f"Baseline stopped before scoring: {exc}", file=sys.stderr)
        return 3
    result = {
        "run_at_utc": datetime.now(timezone.utc).isoformat(),
        "questions_file": str(args.questions),
        "schema_prompt_file": str(args.schema),
        "ddl_schema_file": str(args.ddl_schema),
        "split": args.split,
        "config": args.config,
        "runs": args.runs,
        "cache_enabled": not args.no_cache,
        "model": client.model,
        "one_model_completion_per_question": True,
        "max_transport_retries": 3,
        "delay_seconds": args.delay_seconds,
        "scoring_version": "question_aligned_v2",
        "summary": summarize(records),
        "strict_summary": summarize(records, field="strict_correct"),
        "records": records,
    }
    output = args.output or Path("eval/results") / f"baseline_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    for group, values in result["summary"].items():
        print(f"{group:12} {values['correct']}/{values['total']}  accuracy={values['accuracy']}")
    print(f"Saved results to {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
