from datetime import date
from decimal import Decimal

from src.eval.gold import result_hash


def test_hash_numeric_and_serialized_date_contract():
    assert result_hash(
        [{"n": Decimal("-0.00000"), "d": date(2026, 1, 1)}], ["n", "d"]
    ) == result_hash([{"n": 0, "d": "2026-01-01"}], ["n", "d"])
    assert result_hash([{"n": Decimal("1.2500")}], ["n"]) == result_hash([{"n": 1.25}], ["n"])


def test_hash_mixed_cells_order_and_duplicates():
    rows = [{"a": None}, {"a": 4}, {"a": "4"}, {"a": 4}]
    assert result_hash(rows, ["a"]) == result_hash(rows[::-1], ["a"])
    assert result_hash(rows, ["a"], order_matters=True) != result_hash(
        rows[::-1], ["a"], order_matters=True
    )
    assert result_hash(rows, ["a"]) != result_hash(rows[:-1], ["a"])
    assert result_hash([], ["a"]) == result_hash([], ["a"])
    assert result_hash([], ["a"]) != result_hash([], ["b"])
