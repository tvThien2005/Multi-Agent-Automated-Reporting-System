"""Deterministic comparison for Text-to-SQL result sets."""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from itertools import combinations, permutations
from typing import Any, Iterable, Mapping, Sequence


def normalize_value(value: Any, *, decimal_places: int = 4) -> Any:
    """Convert DB values to stable, JSON-like values before comparison."""
    if isinstance(value, Decimal):
        # Convert after rounding so Decimal and psycopg's occasional float
        # representation compare by the same four-decimal evaluation policy.
        return float(round(value, decimal_places))
    if isinstance(value, float):
        return round(value, decimal_places)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def normalize_rows(
    rows: Iterable[Mapping[str, Any] | Sequence[Any]],
    *,
    ignore_column_order: bool = False,
    decimal_places: int = 4,
) -> list[tuple[Any, ...]]:
    """Normalize rows, retaining duplicate rows for multiset comparison."""
    normalized: list[tuple[Any, ...]] = []
    for row in rows:
        values = row.values() if isinstance(row, Mapping) else row
        item = tuple(normalize_value(value, decimal_places=decimal_places) for value in values)
        normalized.append(tuple(sorted(item, key=repr)) if ignore_column_order else item)
    return normalized


def results_match(
    expected_rows: Iterable[Mapping[str, Any] | Sequence[Any]],
    actual_rows: Iterable[Mapping[str, Any] | Sequence[Any]],
    *,
    order_matters: bool = False,
    ignore_column_order: bool = False,
    decimal_places: int = 4,
    score_columns: Sequence[str] | None = None,
    allow_extra_columns: bool = False,
    max_extra_columns: int | None = None,
    expected_column_count: int | None = None,
    actual_column_count: int | None = None,
) -> bool:
    """Compare required gold values, optionally allowing extra model columns."""
    if max_extra_columns is not None and (
        type(max_extra_columns) is not int or max_extra_columns < 0
    ):
        raise ValueError("max_extra_columns must be a non-negative integer.")
    extra_limit = (
        max_extra_columns if max_extra_columns is not None else (2 if allow_extra_columns else 0)
    )
    expected_source = list(expected_rows)
    actual_source = list(actual_rows)
    if score_columns is not None:
        required = [column.lower() for column in score_columns]
        if not required or len(required) != len(set(required)):
            raise ValueError("score_columns must contain unique column names.")
        expected_source = [
            {
                column: {key.lower(): value for key, value in row.items()}[column]
                for column in required
            }
            for row in expected_source
        ]
    expected = normalize_rows(expected_source, decimal_places=decimal_places)
    actual = normalize_rows(actual_source, decimal_places=decimal_places)

    def rows_equal(candidate: list[tuple[Any, ...]]) -> bool:
        return expected == candidate if order_matters else Counter(expected) == Counter(candidate)

    if len(expected) != len(actual):
        return False
    if not expected:
        if expected_column_count is None or actual_column_count is None:
            return True
        required_width = len(score_columns) if score_columns is not None else expected_column_count
        return required_width <= actual_column_count <= required_width + extra_limit
    expected_width = len(expected[0])
    actual_width = len(actual[0])
    max_width = expected_width + extra_limit
    if actual_width < expected_width or actual_width > max_width:
        return False
    if any(len(row) != expected_width for row in expected):
        return False
    if any(len(row) != actual_width for row in actual):
        return False
    if ignore_column_order and actual_width > 8:
        raise ValueError("Column-order-independent comparison supports at most 8 columns.")
    for indices in combinations(range(actual_width), expected_width):
        orders = permutations(indices) if ignore_column_order else (indices,)
        for order in orders:
            projected = [tuple(row[index] for index in order) for row in actual]
            if rows_equal(projected):
                return True
    return False
