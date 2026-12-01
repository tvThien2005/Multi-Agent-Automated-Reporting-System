"""Create the locked evaluation file from the user-authored v30 question set."""

from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "questions-v30.jsonl"
OUTPUT = ROOT / "questions.jsonl"

# Chosen before tuning the baseline. Do not change after baseline prompt/model work starts.
HELDOUT_IDS = {"Q009", "Q015", "Q020", "Q024", "Q027", "Q029"}

METADATA = {
    "Q001": ("count",),
    "Q002": ("count", "filter"),
    "Q003": ("listing", "order_by"),
    "Q004": ("count", "date_filter"),
    "Q005": ("count", "date_filter"),
    "Q006": ("count", "date_filter", "status_filter"),
    "Q007": ("join", "inventory", "listing", "order_by"),
    "Q008": ("count", "date_filter", "promotion"),
    "Q009": ("listing", "top_n", "order_by"),
    "Q010": ("aggregation", "date_filter", "rounding"),
    "Q011": ("listing", "top_n", "date_filter", "status_filter"),
    "Q012": ("count", "payment", "date_filter"),
    "Q013": ("join", "group_by", "null_handling", "date_filter"),
    "Q014": ("join", "group_by", "revenue", "date_filter"),
    "Q015": ("join", "group_by", "top_n", "date_filter"),
    "Q016": ("join", "group_by", "null_handling", "date_filter"),
    "Q017": ("distinct", "aggregation", "date_filter"),
    "Q018": ("join", "group_by", "promotion", "many_to_many"),
    "Q019": ("payment", "group_by", "date_filter"),
    "Q020": ("join", "conditional_aggregation", "ratio", "rounding"),
    "Q021": ("join", "group_by", "rating", "rounding"),
    "Q022": ("cte", "window_function", "time_series", "period_comparison"),
    "Q023": ("cte", "cohort", "retention", "subquery"),
    "Q024": ("rfm", "group_by", "top_n", "date_filter"),
    "Q025": ("cte", "deduplication", "promotion", "ratio"),
    "Q026": ("join", "conditional_aggregation", "having", "payment"),
    "Q027": ("cte", "window_function", "dense_rank", "top_n"),
    "Q028": ("ambiguous", "refusal"),
    "Q029": ("unsupported_data", "refusal"),
    "Q030": ("unsupported_metric", "refusal"),
}

ORDER_MATTERS = {
    "Q003", "Q007", "Q009", "Q011", "Q013", "Q014", "Q015", "Q016", "Q018", "Q019",
    "Q020", "Q021", "Q022", "Q024", "Q026", "Q027",
}


def main() -> None:
    records = []
    for source_line in SOURCE.read_text(encoding="utf-8").splitlines():
        if not source_line.strip():
            continue
        record = json.loads(source_line)
        question_id = record["id"]
        if not record["answerable"]:
            record["difficulty"] = "unanswerable"
        record["split"] = "heldout" if question_id in HELDOUT_IDS else "dev"
        record["tags"] = list(METADATA[question_id])
        record["order_matters"] = question_id in ORDER_MATTERS
        records.append(record)
    OUTPUT.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
        encoding="utf-8",
    )
    print(f"Wrote {len(records)} questions to {OUTPUT}")


if __name__ == "__main__":
    main()
