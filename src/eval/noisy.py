"""Paired noisy measurements on the same model/configuration and evaluation run."""

from collections import defaultdict
from statistics import mean, pstdev

from src.eval.compare import results_match


def noisy_report(records):
    parents = {(r.get("run", 1), r["id"]): r for r in records if r.get("suite_role") == "parent"}
    groups = defaultdict(list)
    for r in records:
        if not r.get("parent_id"):
            continue
        group = (
            "natural_phrasing"
            if r["variant_type"] in {"no_sort_spec", "colloquial"}
            else r["variant_type"]
        )
        groups[group].append(r)
    output = {}
    for group, variants in groups.items():
        per_run = defaultdict(list)
        agreements = []
        for r in variants:
            p = parents.get((r.get("run", 1), r["parent_id"]))
            if p is None or any(x.get("outcome") == "api_error" for x in (p, r)):
                continue
            per_run[r.get("run", 1)].append((p, r))
            if (
                "execution_rows" in p
                and "execution_rows" in r
                and not p.get("truncated")
                and not r.get("truncated")
            ):
                agreements.append(
                    results_match(
                        p["execution_rows"],
                        r["execution_rows"],
                        order_matters=r["order_matters"],
                        ignore_column_order=True,
                    )
                )
        paired = [pair for pairs in per_run.values() for pair in pairs]
        drops = [
            mean(int(p["correct"]) - int(r["correct"]) for p, r in pairs)
            for pairs in per_run.values()
        ]
        parent_scores = [mean(int(p["correct"]) for p, r in pairs) for pairs in per_run.values()]
        variant_scores = [mean(int(r["correct"]) for p, r in pairs) for pairs in per_run.values()]
        output[group] = {
            "pairs": len(paired),
            "requested_variants": len(variants),
            "parent_correct": f"{sum(p['correct'] for p, r in paired)}/{len(paired)}",
            "variant_correct": f"{sum(r['correct'] for p, r in paired)}/{len(paired)}",
            "consistency_drop_mean": mean(drops) if drops else None,
            "consistency_drop_std": pstdev(drops) if len(drops) > 1 else None,
            "execution_agreement": f"{sum(agreements)}/{len(agreements)}",
            "runs_observed": len(drops),
            "parent_accuracy_mean": mean(parent_scores) if parent_scores else None,
            "variant_accuracy_mean": mean(variant_scores) if variant_scores else None,
            "parent_accuracy_std": pstdev(parent_scores) if len(parent_scores) > 1 else None,
            "variant_accuracy_std": pstdev(variant_scores) if len(variant_scores) > 1 else None,
        }
    return output
