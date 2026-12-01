"""Run the one-shot Text-to-SQL baseline and persist reproducible results."""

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
    parse_baseline_answer,
    read_schema_context,
    SYSTEM_PROMPT,
)
from src.eval.compare import results_match  # noqa: E402
from src.llm.client import LLMRequestError  # noqa: E402
from src.safety.executor import ReadOnlyExecutor  # noqa: E402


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
        if not isinstance(question, dict) or not isinstance(question.get("id"), str):
            raise ValueError(f"Missing question ID at {path}:{line_number}")
        if question["id"] in seen:
            raise ValueError(f"Duplicate question ID: {question['id']}")
        seen.add(question["id"])
        question_split = question.get("split", "dev")
        if question_split not in {"dev", "heldout"}:
            raise ValueError(f"Invalid split for {question['id']}: {question_split}")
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
) -> dict[str, Any]:
    started = perf_counter()
    record: dict[str, Any] = {
        "id": question["id"],
        "difficulty": question["difficulty"],
        "answerable_expected": question["answerable"],
        "correct": False,
        "refusal_category": question.get("refusal_category"),
    }
    try:
        raw_response = client.complete_once(
            schema_context=schema_context, question_vi=question["question_vi"]
        )
        answer = parse_baseline_answer(raw_response)
        record.update(
            {"answerable_predicted": answer.answerable, "sql": answer.sql, "reason": answer.reason}
        )
        if not question["answerable"]:
            record["correct"] = not answer.answerable
            record["outcome"] = (
                "refusal_behavior_match" if record["correct"] else "incorrect_refusal"
            )
            record["refusal_reason_review_required"] = True
        elif not answer.answerable:
            record["outcome"] = "unexpected_refusal"
        else:
            gold_result = executor.execute(question["gold_sql"])
            agent_result = executor.execute(answer.sql or "")
            if gold_result.truncated or agent_result.truncated:
                record["outcome"] = "truncated_result"
            else:
                record["correct"] = results_match(
                    gold_result.rows,
                    agent_result.rows,
                    order_matters=question.get("order_matters", False),
                    ignore_column_order=question.get("ignore_column_order", False),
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
            result = executor.execute(question["gold_sql"])
            if result.truncated:
                errors.append(f"{question['id']}: gold result exceeds the executor row limit")
        except Exception as exc:
            errors.append(f"{question['id']}: {type(exc).__name__}: {exc}")
    return errors


def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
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
            "correct": sum(record["correct"] for record in scored),
            "accuracy": round(sum(record["correct"] for record in scored) / len(scored), 4)
            if scored
            else None,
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
    rate_limit_retries=3,
    max_rate_wait=60,
):
    by_id = {r["id"]: r for r in initial_records}

    def current():
        return [by_id[q["id"]] for q in questions if q["id"] in by_id]

    for index, question in enumerate(questions, start=1):
        previous = by_id.get(question["id"])
        if previous and is_evaluated(previous):
            print(
                f"[{index}/{len(questions)}] {question['id']}: skipped (already evaluated)",
                flush=True,
            )
            continue
        for retry in range(rate_limit_retries + 1):
            record = evaluate_question(
                question, client=client, schema_context=schema_context, executor=executor
            )
            by_id[question["id"]] = record
            if on_result:
                on_result(current())  # Persist BEFORE waiting, retrying or moving on.
            print(f"[{index}/{len(questions)}] {question['id']}: {record['outcome']}", flush=True)
            if record.get("error"):
                print(record["error"], file=sys.stderr, flush=True)
            # if record.get("http_status") != 429:
            #     break
            # delay = record.get("retry_after_seconds")
            # if delay is None:
            #     delay = 30.0
            # if record.get("daily_limit") or delay > max_rate_wait or retry >= rate_limit_retries:
            #     print("Rate limit: progress saved; resume this file later.", file=sys.stderr)
            #     return current()
            # wait = delay + 1.0  # small margin past the provider's reset time

            if record.get("http_status") != 429:
                time.sleep(55.0)  # Nghỉ 55s sau mỗi câu để hồi đủ 8000 TPM trên Groq
                break
            delay = record.get("retry_after_seconds")
            if delay is None:
                delay = 30.0
            elif "ms." in record.get("error", "") and delay > 60:
                delay = delay / 1000.0  # Sửa lỗi parse nhầm mili-giây thành giây
            if record.get("daily_limit") or delay > max_rate_wait or retry >= rate_limit_retries:
                print("Rate limit: progress saved; resume this file later.", file=sys.stderr)
                return current()
            wait = delay + 1.0  # small margin past the provider's reset time

            print(
                f"Token rate limit: waiting {wait:.1f}s before retrying {question['id']}...",
                flush=True,
            )
            while wait > 0:
                chunk = min(wait, 30.0)
                time.sleep(chunk)
                wait -= chunk
        if record.get("outcome") == "api_error":
            print(
                "Stopping evaluation: API unavailable; progress saved for resume.",
                file=sys.stderr,
            )
            break
    return current()


def save_checkpoint(path, metadata, records, questions, *, interrupted=False):
    completed = [r["id"] for r in records if is_evaluated(r)]
    pending = [q["id"] for q in questions if q["id"] not in set(completed)]
    api_errors = sum(not is_evaluated(r) for r in records)
    result = {
        **metadata,
        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "completed" if not pending else ("interrupted" if interrupted else "incomplete"),
        "requested_questions": len(questions),
        "attempted_questions": len(records),
        "unattempted_questions": len(questions) - len(records),
        "api_errors": api_errors,
        "completed_question_ids": completed,
        "pending_question_ids": pending,
        "summary": summarize(records),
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
        "split",
        "questions_sha256",
        "schema_sha256",
        "business_notes_sha256",
        "seed_profile",
    ):
        if saved.get(key) != metadata.get(key):
            raise ValueError(f"Cannot resume: {key} differs from {path}. Use a new --output file.")
    for key in ("base_url", "prompt_sha256", "completion_settings"):
        if key in saved and saved[key] != metadata[key]:
            raise ValueError(f"Cannot resume: {key} differs from {path}.")
    if "prompt_sha256" not in saved:
        print(
            f"Importing legacy result {path}: provider/prompt fingerprint was not stored.",
            file=sys.stderr,
        )
    allowed = {q["id"] for q in questions}
    records = saved["records"]
    if any(r["id"] not in allowed for r in records):
        raise ValueError(
            "Cannot resume into a smaller question subset; remove --limit or use a new --output."
        )
    if len({r["id"] for r in records}) != len(records):
        raise ValueError(f"Duplicate record IDs in {path}")
    # Normalize old API errors so summaries do not count them as model mistakes.
    return [{**r, "outcome": "api_error"} if not is_evaluated(r) else r for r in records]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--questions", type=Path, default=Path("eval/questions.jsonl"))
    parser.add_argument("--schema", type=Path, default=Path("db/init/01_schema.sql"))
    parser.add_argument("--business-notes", type=Path, default=Path("configs/business_notes.md"))
    parser.add_argument(
        "--limit", type=int, help="Smoke test only the first N development questions."
    )
    parser.add_argument(
        "--split",
        choices=("dev", "heldout"),
        default="dev",
        help="Only questions in this split are evaluated (default: dev).",
    )
    parser.add_argument(
        "--confirm-final",
        action="store_true",
        help="Explicitly unlock the held-out split for final evaluation.",
    )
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
    return args


def main() -> int:
    args = parse_args()
    load_dotenv()
    schema_context = read_schema_context(args.schema)
    business_notes = args.business_notes.read_text(encoding="utf-8")
    schema_context += "\nBusiness notes:\n" + business_notes
    questions = load_questions(args.questions, args.split)
    if getattr(args, "limit", None) is not None:
        questions = questions[: args.limit]
    if not questions:
        print(f"No questions in split '{args.split}'.", file=sys.stderr)
        return 2
    executor = ReadOnlyExecutor.from_environment(
        allowed_tables=table_names_from_schema(schema_context)
    )
    seed_profile = executor.execute(
        "SELECT COUNT(*) AS orders, MIN(ngaydat) AS start_date, MAX(ngaydat) AS end_date FROM don_hang"
    ).rows[0]
    if not seed_profile["orders"]:
        print(
            "Database has no orders; seed it before evaluation. No LLM calls were made.",
            file=sys.stderr,
        )
        return 2
    gold_errors = preflight_gold_sql(questions, executor)
    if gold_errors:
        print("Gold SQL preflight failed; no LLM calls were made:", file=sys.stderr)
        print("\n".join(gold_errors), file=sys.stderr)
        return 2
    if args.preflight_only:
        print(f"Gold SQL preflight passed for {len(questions)} questions; no LLM calls were made.")
        return 0
    client = OpenAICompatibleClient.from_environment()
    metadata = {
        "run_at_utc": datetime.now(timezone.utc).isoformat(),
        "question_limit": getattr(args, "limit", None),
        "seed_profile": seed_profile,
        "questions_file": str(args.questions),
        "questions_sha256": hashlib.sha256(args.questions.read_bytes()).hexdigest(),
        "schema_sha256": hashlib.sha256(args.schema.read_bytes()).hexdigest(),
        "business_notes_sha256": hashlib.sha256(args.business_notes.read_bytes()).hexdigest(),
        "benchmark_versions": sorted({q.get("benchmark_version", "legacy") for q in questions}),
        "provisional": any(q.get("review_status") != "approved" for q in questions),
        "split": args.split,
        "benchmark_review_status": sorted(
            {q.get("review_status", "unspecified") for q in questions}
        ),
        "model": client.model,
        "base_url": client.base_url,
        "prompt_sha256": hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest(),
        "completion_settings": {"temperature": 0, "max_tokens": 1200, "json_mode": True},
        "one_llm_call_per_question": True,
        "rate_limit_policy": "retry rejected requests at most twice, wait at most 60s per cooldown; stop on daily limit",
    }
    suffix = f"_limit{args.limit}" if args.limit is not None else ""
    output = (
        args.output or args.resume or Path("eval/results") / f"baseline_{args.split}{suffix}.json"
    )

    #     ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    # output = (
    #     args.output or args.resume or Path("eval/results") / f"baseline_{args.split}{suffix}_{ts}.json"
    # )

    source = args.resume or (output if output.exists() else None)
    # Import a compatible old timestamped run the first time the new default is used.
    # Only development runs are discovered automatically; held-out needs explicit resume.
    if source is None and args.output is None and args.split == "dev":
        candidates = sorted(
            output.parent.glob("baseline_*.json"), key=lambda p: p.stat().st_mtime, reverse=True
        )
        for candidate in candidates:
            try:
                saved = json.loads(candidate.read_text(encoding="utf-8"))
                if all(
                    saved.get(k) == metadata.get(k)
                    for k in (
                        "model",
                        "split",
                        "questions_sha256",
                        "schema_sha256",
                        "business_notes_sha256",
                        "seed_profile",
                    )
                ) and {r["id"] for r in saved.get("records", [])} <= {q["id"] for q in questions}:
                    source = candidate
                    break
            except (ValueError, OSError):
                continue
    try:
        records = load_checkpoint(source, metadata, questions) if source else []
    except (ValueError, OSError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if source:
        metadata["resumed_from"] = str(source)
        print(
            f"Resuming {source}: {sum(is_evaluated(r) for r in records)} evaluated questions will be skipped."
        )
    print(f"Checkpoint: {output}", flush=True)
    result = save_checkpoint(output, metadata, records, questions)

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
        )
    except KeyboardInterrupt:
        save_checkpoint(output, metadata, result["records"], questions, interrupted=True)
        print(
            f"Interrupted; progress saved to {output}. Resume with --resume {output}.",
            file=sys.stderr,
        )
        return 130
    result = save_checkpoint(output, metadata, records, questions)
    for group, values in result["summary"].items():
        accuracy = values["accuracy"] if values["accuracy"] is not None else "N/A"
        print(
            f"{group:12} {values['correct']}/{values['scored_total']} scored  accuracy={accuracy}  API errors={values['api_errors']}"
        )
    if result["pending_question_ids"]:
        print(
            f"Pending: {len(result['pending_question_ids'])} questions. Run the same command to resume.",
            file=sys.stderr,
        )
    print(f"Saved results to {output}")
    return 1 if result["pending_question_ids"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
