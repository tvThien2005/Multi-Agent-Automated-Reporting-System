"""Contract tests for the report pipeline without changing executor results."""

from dataclasses import FrozenInstanceError, is_dataclass
from datetime import date

import pytest
from pydantic import ValidationError

from src.schemas import (
    Claim,
    ClaimReview,
    DataQuestion,
    Figure,
    PlannedSection,
    QueryResult,
    ReportDraft,
    ReportPlan,
    ReportSection,
    ReportState,
    VerificationReport,
)


def _direct_figure() -> Figure:
    return Figure(
        id="revenue",
        value="1250000.50",
        unit="VND",
        query_id="q1",
        kind="direct",
        column="revenue",
        row_ref=0,
    )


def test_query_result_keeps_existing_frozen_dataclass_contract() -> None:
    result = QueryResult(rows=[{"revenue": 1250000.5}], truncated=False)
    assert is_dataclass(result)
    assert set(result.__dataclass_fields__) == {"rows", "truncated", "columns"}
    assert result.columns == ()  # backward-compatible construction by report agents
    with pytest.raises(FrozenInstanceError):
        result.truncated = True


def test_state_round_trip_preserves_nested_query_result_and_decimal() -> None:
    question = DataQuestion(id="q1", text_vi="Doanh thu?", purpose="So sánh")
    plan = ReportPlan(
        request_vi="Báo cáo doanh thu",
        reference_date=date(2026, 11, 12),
        template_ids=["weekly_revenue"],
        sections=[PlannedSection(id="s1", title_vi="Tổng quan", questions=[question])],
    )
    figure = _direct_figure()
    draft = ReportDraft(
        title_vi="Doanh thu tuần",
        sections=[
            ReportSection(
                id="s1",
                title_vi="Tổng quan",
                claims=[Claim(id="c1", text_vi="Doanh thu đạt {revenue}.", figures=[figure])],
            )
        ],
    )
    state = ReportState(
        request_vi=plan.request_vi,
        plan=plan,
        query_results={"q1": QueryResult(rows=[{"revenue": 1250000.5}], truncated=False)},
        figures=[figure],
        draft=draft,
        verification=VerificationReport(
            reviews=[ClaimReview(claim_id="c1", passed=True)], passed=True
        ),
    )

    restored = ReportState.model_validate_json(state.model_dump_json())
    assert restored == state
    assert isinstance(restored.query_results["q1"], QueryResult)
    assert restored.draft.sections[0].claims[0].figures[0].value == figure.value


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"column": None}, "column and row_ref"),
        ({"row_ref": -1}, "greater than or equal to 0"),
        ({"value": "NaN"}, "finite"),
        ({"unexpected": "x"}, "Extra inputs"),
    ],
)
def test_direct_figure_rejects_missing_or_invalid_provenance(changes: dict, message: str) -> None:
    raw = _direct_figure().model_dump()
    raw.update(changes)
    with pytest.raises(ValidationError, match=message):
        Figure.model_validate(raw)


def test_derived_figure_requires_formula_and_all_query_sources() -> None:
    raw = {
        "id": "change",
        "value": "12.5",
        "unit": "%",
        "query_id": "current",
        "kind": "derived",
        "formula": "(current - previous) / previous * 100",
        "source_query_ids": ["current", "previous"],
    }
    assert Figure.model_validate(raw).source_query_ids == ["current", "previous"]
    with pytest.raises(ValidationError, match="formula and source_query_ids"):
        Figure.model_validate({**raw, "formula": None})
    with pytest.raises(ValidationError, match="among source_query_ids"):
        Figure.model_validate({**raw, "source_query_ids": ["previous"]})
    with pytest.raises(ValidationError, match="must be unique"):
        Figure.model_validate({**raw, "source_query_ids": ["current", "current"]})


def test_claim_requires_a_source_or_explicit_qualitative_marker() -> None:
    with pytest.raises(ValidationError, match="sourced figure"):
        Claim(id="c1", text_vi="Doanh thu tăng.")
    assert Claim(id="c1", text_vi="Cần theo dõi thêm.", qualitative=True).figures == []


def test_plan_and_verification_reject_inconsistent_status() -> None:
    with pytest.raises(ValidationError, match="require a reason"):
        ReportPlan(request_vi="Lượt truy cập?", reference_date=date(2026, 11, 12), unsupported=True)
    with pytest.raises(ValidationError, match="Overall result"):
        VerificationReport(
            reviews=[ClaimReview(claim_id="c1", passed=False, reason_vi="Sai nguồn")],
            passed=True,
        )
    with pytest.raises(ValidationError, match="at least 1 item"):
        VerificationReport(reviews=[], passed=True)
