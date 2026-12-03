from src.eval.noisy import noisy_report


def test_noisy_pairs_use_parent_of_same_run_and_ignore_order_when_unspecified():
    records = [
        {
            "id": "Q013",
            "suite_role": "parent",
            "run": 1,
            "correct": True,
            "execution_rows": [{"v": 1}, {"v": 2}],
        },
        {
            "id": "Q013",
            "suite_role": "parent",
            "run": 2,
            "correct": False,
            "execution_rows": [{"v": 3}],
        },
        {
            "id": "RB03",
            "parent_id": "Q013",
            "run": 1,
            "variant_type": "no_sort_spec",
            "correct": False,
            "order_matters": False,
            "execution_rows": [{"a": 2}, {"a": 1}],
        },
        {
            "id": "RB03",
            "parent_id": "Q013",
            "run": 2,
            "variant_type": "no_sort_spec",
            "correct": True,
            "order_matters": False,
            "execution_rows": [{"a": 3}],
        },
    ]
    group = noisy_report(records)["natural_phrasing"]
    assert group["pairs"] == 2
    assert group["parent_correct"] == "1/2"
    assert group["variant_correct"] == "1/2"
    assert group["execution_agreement"] == "2/2"
    assert group["consistency_drop_mean"] == 0
    assert group["consistency_drop_std"] == 1


def test_noisy_missing_or_api_failed_parent_does_not_inflate_denominator():
    records = [
        {
            "id": "RB01",
            "parent_id": "Q013",
            "variant_type": "no_diacritics",
            "run": 1,
            "correct": True,
        }
    ]
    assert noisy_report(records)["no_diacritics"]["pairs"] == 0
