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


def test_scores_requested_gold_columns_and_ignores_unrequested_gold_columns() -> None:
    gold = [{"code": "KM1", "orders": 3, "discount": 100}]
    model = [{"promotion": "KM1", "total": 100}]
    assert not results_match(gold, model)
    assert results_match(gold, model, score_columns=["code", "discount"])


def test_allows_same_extra_model_column_for_every_row() -> None:
    gold = [{"region": "B", "sales": 20}, {"region": "A", "sales": 10}]
    model = [
        {"id": 1, "name": "A", "amount": 10},
        {"id": 2, "name": "B", "amount": 20},
    ]
    assert results_match(gold, model, allow_extra_columns=True)
    assert not results_match(gold, model, allow_extra_columns=True, order_matters=True)


def test_does_not_pass_missing_required_value_or_wrong_null_label() -> None:
    assert not results_match(
        [{"region": "Chưa xác định", "sales": 10}],
        [{"region": None, "sales": 10}],
        allow_extra_columns=True,
    )
    assert not results_match(
        [{"region": "A", "orders": 2, "sales": 10}],
        [{"region": "A", "sales": 10}],
        allow_extra_columns=True,
    )


def test_extra_column_projection_must_be_consistent_between_rows() -> None:
    gold = [{"name": "A", "total": 10}, {"name": "B", "total": 20}]
    model = [
        {"first": "A", "second": "wrong", "amount": 10},
        {"first": "wrong", "second": "B", "amount": 20},
    ]
    assert not results_match(gold, model, allow_extra_columns=True)
