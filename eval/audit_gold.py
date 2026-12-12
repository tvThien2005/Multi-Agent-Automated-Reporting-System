"""Audit gold results for main/adversarial/noisy without calling an LLM."""

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.run_eval import (  # noqa: E402
    load_questions,
    preflight_gold_sql,
    read_jsonl,
    table_names_from_schema,
    write_jsonl,
)
from src.safety.executor import ReadOnlyExecutor  # noqa: E402
from src.eval.security import LiteralFixtureExecutor  # noqa: E402
from src.eval.fingerprint import database_fingerprint  # noqa: E402
from db.measure_data import measure, insight_assertions  # noqa: E402
import psycopg2  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--questions", type=Path, default=Path("eval/questions.jsonl"))
    parser.add_argument("--include-heldout", action="store_true")
    parser.add_argument("--all-suites", action="store_true")
    parser.add_argument(
        "--write-metadata", action="store_true", help="Write hashes/counts, never approval."
    )
    parser.add_argument("--output", type=Path, default=Path("eval/results/gold_audit_v5.json"))
    args = parser.parse_args()
    executor = ReadOnlyExecutor.from_environment(
        allowed_tables=table_names_from_schema(
            (ROOT / "db/init/01_schema.sql").read_text(encoding="utf-8")
        )
    )
    paths = [args.questions]
    if args.all_suites:
        paths += [Path("eval/adversarial_security.jsonl"), Path("eval/robustness_noisy.jsonl")]
    report = {
        "purpose": "gold_only_no_model_calls",
        "files": {},
        "errors": [],
        "audit_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    audited_cases = []
    for path in paths:
        questions = load_questions(path, "dev")
        if args.include_heldout or args.all_suites:
            questions += load_questions(path, "heldout")
        errors = preflight_gold_sql(questions, executor)
        audited_cases += questions
        report["errors"] += errors
        report["files"][str(path)] = {
            "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "records": [
                {
                    k: q[k]
                    for k in (
                        "id",
                        "split",
                        "difficulty",
                        "gold_result_hash",
                        "gold_hash_version",
                        "gold_row_count",
                        "preflight_warnings",
                        "gold_warning_resolution",
                    )
                    if k in q
                }
                for q in questions
            ],
        }
        if args.write_metadata and not errors:
            by_id = {q["id"]: q for q in questions}
            original = read_jsonl(path)
            for q in original:
                updated = by_id.get(q["id"], {})
                for key in (
                    "gold_result_hash",
                    "gold_row_count",
                    "gold_hash_version",
                    "preflight_warnings",
                    "gold_warning_resolution",
                ):
                    if key in updated:
                        q[key] = updated[key]
            write_jsonl(path, original)
        report["files"][str(path)]["final_source_sha256"] = hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
    with psycopg2.connect(**executor.connection_kwargs) as connection:
        connection.set_session(readonly=True, isolation_level="REPEATABLE READ")
        truth, _ = measure(connection)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) AS orders, MIN(ngaydat) AS start_date, MAX(ngaydat) AS end_date FROM don_hang"
            )
            n, start, end = cursor.fetchone()
            report["seed_profile"] = {"orders": n, "start_date": str(start), "end_date": str(end)}
        report["planted_insight_checks"] = insight_assertions(truth)
        report["database_fingerprint"] = database_fingerprint(connection)
    with psycopg2.connect(**executor.connection_kwargs) as connection:
        fixture = LiteralFixtureExecutor(connection)
        report["literal_fixture"] = {}
        for q in read_jsonl(ROOT / "eval/adversarial_security.jsonl"):
            if q["id"] in {"AD10", "AD11", "AD12"}:
                rows = fixture.execute(q["gold_sql"]).rows
                report["literal_fixture"][q["id"]] = rows
                if not rows or not next(iter(rows[0].values())):
                    report["errors"].append(q["id"] + ": fixture unexpectedly zero")
    report["failed"] = len(report["errors"]) + sum(
        not v for v in report["planted_insight_checks"].values()
    )
    report["records"] = [
        {
            **q,
            "status": "failed"
            if any(e.startswith(q["id"] + ":") for e in report["errors"])
            else "passed",
            "row_count": q.get("gold_row_count"),
            "warnings": q.get("preflight_warnings", []),
        }
        for data in report["files"].values()
        for q in data["records"]
        if "gold_row_count" in q
    ]
    report["passed"] = sum(r["status"] == "passed" for r in report["records"])
    report["difficulty_counts"] = dict(Counter(q["difficulty"] for q in audited_cases))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Gold audit: {report['failed']} errors; insights: {report['planted_insight_checks']}")
    for error in report["errors"]:
        print(error)
    for name, data in report["files"].items():
        print(name, len([r for r in data["records"] if "gold_result_hash" in r]), "gold hashes")
        for r in data["records"]:
            if r.get("preflight_warnings"):
                print(r["id"], r["preflight_warnings"])
    return int(bool(report["failed"]))


if __name__ == "__main__":
    raise SystemExit(main())
