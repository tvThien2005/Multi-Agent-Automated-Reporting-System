"""Render comparable development accuracy from saved evaluation checkpoints."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean, stdev


GROUPS = ("easy", "medium", "hard", "unanswerable", "overall")
COMPARABLE_FIELDS = (
    "benchmark",
    "questions_sha256",
    "schema_context_sha256",
    "ddl_schema_sha256",
    "business_notes_sha256",
    "data_fingerprint",
    "seed_profile",
    "scoring_version",
    "model",
)


def render(paths: list[Path]) -> str:
    lines = [
        "| Configuration | Group | Accuracy (mean ± sd) | Scored |",
        "| --- | --- | ---: | ---: |",
    ]
    reference = None
    reference_ids = None
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("split") != "dev":
            raise ValueError(f"Only development results may be tabulated: {path}")
        if data.get("status") != "completed":
            raise ValueError(f"Incomplete checkpoint: {path}")
        ids = {record["id"] for record in data["records"]}
        if reference is None:
            reference, reference_ids = data, ids
        else:
            for field in COMPARABLE_FIELDS:
                if data.get(field) != reference.get(field):
                    raise ValueError(f"Incomparable checkpoints: {field} differs in {path}")
            if ids != reference_ids:
                raise ValueError(f"Incomparable checkpoints: question IDs differ in {path}")
        grouped = defaultdict(lambda: defaultdict(list))
        for record in data["records"]:
            if (
                record.get("exclude_from_accuracy")
                or record.get("policy_only")
                or record.get("suite_role") == "parent"
                or record.get("outcome") == "api_error"
            ):
                continue
            run = record.get("run", 1)
            grouped[record["difficulty"]][run].append(bool(record.get("correct")))
            grouped["overall"][run].append(bool(record.get("correct")))
        for group in GROUPS:
            runs = grouped[group]
            if not runs:
                continue
            accuracies = [mean(values) for values in runs.values()]
            sd = f"{stdev(accuracies):.3f}" if len(accuracies) > 1 else "n/a"
            scored = sum(map(len, runs.values()))
            lines.append(
                f"| {data.get('mode', 'baseline')} | {group} | {mean(accuracies):.3f} ± {sd} | {scored} |"
            )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", nargs="+", type=Path)
    args = parser.parse_args()
    print(render(args.results), end="")


if __name__ == "__main__":
    main()
