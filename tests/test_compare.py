from datetime import date
from decimal import Decimal

from src.eval.compare import results_match


def test_compares_rows_as_multiset_by_default() -> None:
    assert results_match([{"a": 1}, {"a": 1}, {"a": 2}], [{"a": 2}, {"a": 1}, {"a": 1}])


def test_compares_row_order_when_requested() -> None:
    assert not results_match([{"a": 1}, {"a": 2}], [{"a": 2}, {"a": 1}], order_matters=True)


def test_normalizes_decimal_date_and_null() -> None:
    assert results_match(
        [{"amount": Decimal("1.23456"), "day": date(2026, 10, 1), "value": None}],
        [{"amount": 1.23455, "day": "2026-10-01", "value": None}],
    )


def test_column_permutation_must_be_consistent_for_every_row():
    assert results_match([(1, 20), (2, 30)], [(30, 2), (20, 1)], ignore_column_order=True)
    assert not results_match([(1, 20), (2, 30)], [(20, 1), (2, 30)], ignore_column_order=True)


def test_column_permutation_preserves_duplicates_and_order():
    assert not results_match([(1, 2), (1, 2)], [(2, 1)], ignore_column_order=True)
    assert not results_match(
        [(1, 20), (2, 30)], [(30, 2), (20, 1)], order_matters=True, ignore_column_order=True
    )
    assert not results_match([(1, 2)], [(1, 2, 3)], ignore_column_order=True)
