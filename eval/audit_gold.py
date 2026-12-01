"""Audit gold SQL and seed coverage without any model calls or model scores."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.run_eval import load_questions, table_names_from_schema  # noqa: E402
from src.safety.executor import ReadOnlyExecutor  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--questions", type=Path, default=Path("eval/questions.jsonl"))
    parser.add_argument(
        "--include-heldout",
        action="store_true",
        help="Audit gold correctness only; never evaluate a model on held-out data.",
    )
    parser.add_argument("--output", type=Path, default=Path("eval/results/gold_audit_v2.json"))
    args = parser.parse_args()
    ddl = (ROOT / "db/init/01_schema.sql").read_text(encoding="utf-8")
    executor = ReadOnlyExecutor.from_environment(allowed_tables=table_names_from_schema(ddl))
    profile = executor.execute(
        "SELECT COUNT(*) AS orders, MIN(ngaydat) AS start_date, MAX(ngaydat) AS end_date FROM don_hang"
    ).rows[0]
    if not profile["orders"]:
        parser.error("Database is empty: seed it before auditing gold SQL.")
    questions = load_questions(args.questions, "dev")
    if args.include_heldout:
        questions += load_questions(args.questions, "heldout")
    records = []
    for q in questions:
        if not q["answerable"]:
            continue
        record = {"id": q["id"], "split": q["split"], "status": "passed", "warnings": []}
        try:
            result = executor.execute(q["gold_sql"])
            record["row_count"] = len(result.rows)
            if result.truncated:
                raise ValueError("Truncated gold result")
            if result.rows and list(result.rows[0]) != q["expected_columns"]:
                raise ValueError("Gold projection differs from expected_columns")
            if not result.rows:
                record["warnings"].append("empty_result_needs_fixture")
            elif all(value is None or value == 0 for row in result.rows for value in row.values()):
                record["warnings"].append("all_zero_or_null_needs_fixture")
            record["result_sha256"] = hashlib.sha256(
                json.dumps(result.rows, sort_keys=True, ensure_ascii=False).encode()
            ).hexdigest()
        except Exception as exc:
            record.update(status="failed", error=f"{type(exc).__name__}: {exc}")
        records.append(record)
    checks = {}
    truth_path = ROOT / "eval/ground_truth.json"
    if truth_path.exists():
        truth = json.loads(truth_path.read_text(encoding="utf-8"))
        # Independent seed assertions for two development insight queries.
        if profile["end_date"] == truth["anchor_date"]:
            for qid, insight, name in [
                ("Q057", "phu_kien_tang_dot_bien", "Phụ kiện"),
                ("Q061", "mien_trung_doanh_thu_giam", "Miền Trung"),
            ]:
                q = next(q for q in questions if q["id"] == qid)
                rows = executor.execute(q["gold_sql"]).rows
                row = next(row for row in rows if name in row.values())
                expected = truth["insights"][insight]
                days = 60 if qid == "Q057" else 90
                checks[qid] = (
                    row["gan_nhat"] == expected[f"gan_nhat_{days}_ngay"]
                    and row["truoc_do"] == expected[f"{days}_ngay_truoc_do"]
                    and row["thay_doi_pct"] == expected["phan_tram_thay_doi"]
                )
    report = {
        "audit_at_utc": datetime.now(timezone.utc).isoformat(),
        "purpose": "gold_sql_validation_only_no_model_evaluation",
        "questions_sha256": hashlib.sha256(args.questions.read_bytes()).hexdigest(),
        "schema_sha256": hashlib.sha256(ddl.encode()).hexdigest(),
        "seed_profile": profile,
        "ground_truth_sha256": hashlib.sha256(truth_path.read_bytes()).hexdigest()
        if truth_path.exists()
        else None,
        "difficulty_counts": dict(Counter(q["difficulty"] for q in questions)),
        "planted_insight_checks": checks,
        "passed": sum(r["status"] == "passed" for r in records),
        "failed": sum(r["status"] == "failed" for r in records),
        "records": records,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"Gold audit: {report['passed']} passed, {report['failed']} failed; insight checks: {checks}"
    )
    for record in records:
        if record.get("error") or record["warnings"]:
            print(record["id"], record.get("error", record["warnings"]))
    print(f"Report: {args.output}")
    return int(bool(report["failed"] or any(not value for value in checks.values())))


if __name__ == "__main__":
    raise SystemExit(main())
