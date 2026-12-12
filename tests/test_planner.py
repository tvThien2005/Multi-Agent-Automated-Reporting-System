"""Planner tests use a structured fake, never a live LLM or database."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import pytest

from src.agents.planner import (
    REPORT_PLAN_RESPONSE_FORMAT,
    Planner,
    PlannerError,
    PlannerSettings,
    latest_order_date,
    load_planner_settings,
    resolve_date_ranges,
)
from src.config import ModelConfig
from src.llm.client import LLMClient
from src.report_templates import load_report_templates
from src.schemas import QueryResult, ReportPlan


class FakeClient:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = responses
        self.messages: list[list[dict[str, str]]] = []

    def complete_structured(
        self, model_type: type[ReportPlan], messages: list[dict[str, str]], **kwargs: Any
    ) -> ReportPlan:
        self.messages.append(list(messages))
        return model_type.model_validate(self.responses.pop(0))


def _model_config() -> ModelConfig:
    return ModelConfig(
        base_url="https://example.test",
        api_key="fake",
        model="fake",
        temperature=0,
        max_tokens=1200,
        timeout_seconds=60,
    )


def _plan_payload(
    request: str, anchor: date, template_id: str, periods: list[tuple[str, str]]
) -> dict[str, Any]:
    template = load_report_templates()[template_id]
    sections = []
    for index, section in enumerate(template.sections):
        start, end = periods[index % len(periods)]
        sections.append(
            {
                "id": f"{template_id}.{section.id}",
                "title_vi": section.title_vi,
                "questions": [
                    {
                        "id": f"q{index + 1}",
                        "text_vi": f"Số liệu cho {section.title_vi} từ {start} đến {end} là gì?",
                        "purpose": "Lấy số gốc để phân tích",
                    }
                ],
            }
        )
    return {
        "request_vi": request,
        "reference_date": anchor.isoformat(),
        "template_ids": [template_id],
        "sections": sections,
    }


def _planner(client: FakeClient, reference_date_provider=lambda: date(2026, 11, 12)) -> Planner:
    return Planner(
        client=client,
        model_config=_model_config(),
        settings=PlannerSettings(
            max_data_questions=12, default_window_days=30, validation_retries=1
        ),
        reference_date_provider=reference_date_provider,
    )


@pytest.mark.parametrize(
    ("request_vi", "template_id", "periods"),
    [
        (
            "Báo cáo doanh thu tuần này so với tuần trước",
            "weekly_revenue",
            [("2026-11-09", "2026-11-12"), ("2026-11-02", "2026-11-05")],
        ),
        (
            "Hiệu quả bán hàng theo khu vực tháng 11",
            "regional_performance",
            [("2026-11-01", "2026-11-12")],
        ),
        (
            "Báo cáo sản phẩm và hoàn tiền 30 ngày gần nhất",
            "products_returns",
            [("2026-10-14", "2026-11-12")],
        ),
    ],
)
def test_planner_builds_three_supported_report_types(
    request_vi: str, template_id: str, periods: list[tuple[str, str]]
) -> None:
    anchor = date(2026, 11, 12)
    client = FakeClient([_plan_payload(request_vi, anchor, template_id, periods)])
    plan = _planner(client).plan(request_vi)

    assert plan.template_ids == [template_id]
    assert plan.reference_date == anchor
    assert not plan.unsupported
    sent_context = json.loads(client.messages[0][1]["content"])
    assert sent_context["reference_date"] == anchor.isoformat()
    assert [(item["start"], item["end"]) for item in sent_context["date_ranges"]] == periods


def test_planner_returns_explicit_refusal_for_unsupported_request() -> None:
    request = "Tính ROI khuyến mãi từ lượt truy cập website"
    client = FakeClient(
        [
            {
                "request_vi": request,
                "reference_date": "2026-11-12",
                "unsupported": True,
                "reason_vi": "Không có lượt truy cập và chi phí đủ để tính ROI khuyến mãi.",
                "template_ids": [],
                "sections": [],
            }
        ]
    )
    plan = _planner(client).plan(request)
    assert plan.unsupported
    assert "ROI" in plan.reason_vi
    assert not plan.sections


def test_planner_can_combine_two_templates_without_duplicate_sections() -> None:
    request = "Báo cáo khu vực và sản phẩm hoàn tiền"
    anchor = date(2026, 11, 12)
    periods = [("2026-10-14", "2026-11-12")]
    region = _plan_payload(request, anchor, "regional_performance", periods)
    products = _plan_payload(request, anchor, "products_returns", periods)
    for index, section in enumerate(products["sections"], start=4):
        section["questions"][0]["id"] = f"q{index}"
    region["template_ids"].append("products_returns")
    region["sections"].extend(products["sections"])
    plan = _planner(FakeClient([region])).plan(request)
    assert plan.template_ids == ["regional_performance", "products_returns"]
    assert len(plan.sections) == 6


def test_explicit_reference_date_avoids_database_lookup() -> None:
    request = "Doanh thu theo khu vực tháng 11 năm 2025"
    anchor = date(2026, 11, 12)
    client = FakeClient(
        [_plan_payload(request, anchor, "regional_performance", [("2025-11-01", "2025-11-30")])]
    )

    def unexpected_lookup() -> date:
        raise AssertionError("Database lookup was not expected")

    plan = _planner(client, unexpected_lookup).plan(request, reference_date=anchor)
    assert plan.reference_date == anchor
    assert json.loads(client.messages[0][1]["content"])["date_ranges"][0]["end"] == "2025-11-30"


def test_planner_retries_bad_period_then_accepts_corrected_plan() -> None:
    request = "Doanh thu tuần này so với tuần trước"
    anchor = date(2026, 11, 12)
    periods = [("2026-11-09", "2026-11-12"), ("2026-11-02", "2026-11-05")]
    invalid = _plan_payload(request, anchor, "weekly_revenue", periods[:1])
    valid = _plan_payload(request, anchor, "weekly_revenue", periods)
    client = FakeClient([invalid, valid])
    plan = _planner(client).plan(request)
    assert plan.template_ids == ["weekly_revenue"]
    assert len(client.messages) == 2
    assert "không hợp lệ" in client.messages[1][-1]["content"]
    assert "2026-11-05" in client.messages[1][-1]["content"]


def test_planner_normalizes_unambiguous_section_ids_and_canceled_status() -> None:
    request = "Báo cáo doanh thu tuần này so với tuần trước"
    anchor = date(2026, 11, 12)
    periods = [("2026-11-09", "2026-11-12"), ("2026-11-02", "2026-11-05")]
    raw = _plan_payload(request, anchor, "weekly_revenue", periods)
    for section in raw["sections"]:
        section["id"] = section["id"].split(".", 1)[1]
    raw["sections"][0]["questions"][0]["text_vi"] += " trangthai <> 'Hủy'"
    client = FakeClient([raw])

    plan = _planner(client).plan(request)

    assert len(client.messages) == 1
    assert plan.sections[0].id == "weekly_revenue.scope"
    assert "trangthai <> 'Đã hủy'" in plan.sections[0].questions[0].text_vi


def test_planner_rejects_question_limit_and_unknown_template() -> None:
    request = "Doanh thu theo khu vực"
    anchor = date(2026, 11, 12)
    valid = _plan_payload(request, anchor, "regional_performance", [("2026-10-14", "2026-11-12")])
    invalid = {**valid, "template_ids": ["invented_report"]}
    client = FakeClient([invalid, invalid])
    with pytest.raises(PlannerError, match="unknown report template"):
        _planner(client).plan(request)

    too_many = _plan_payload(
        request, anchor, "regional_performance", [("2026-10-14", "2026-11-12")]
    )
    too_many["sections"][0]["questions"].extend(
        {
            "id": f"extra{i}",
            "text_vi": "Số đơn từ 2026-10-14 đến 2026-11-12 là bao nhiêu?",
            "purpose": "Đếm đơn",
        }
        for i in range(10)
    )
    client = FakeClient([too_many, too_many])
    with pytest.raises(PlannerError, match="question limit"):
        _planner(client).plan(request)


def test_planner_rejects_invented_section_and_date() -> None:
    request = "Hiệu quả bán hàng theo khu vực"
    anchor = date(2026, 11, 12)
    unknown_section = _plan_payload(
        request, anchor, "regional_performance", [("2026-10-14", "2026-11-12")]
    )
    unknown_section["sections"][0]["id"] = "regional_performance.invented"
    client = FakeClient([unknown_section, unknown_section])
    with pytest.raises(PlannerError, match="unknown sections"):
        _planner(client).plan(request)

    wrong_date = _plan_payload(
        request, anchor, "regional_performance", [("2026-10-14", "2026-11-12")]
    )
    wrong_date["sections"][0]["questions"][0]["text_vi"] += " Ngày 2027-01-01."
    client = FakeClient([wrong_date, wrong_date])
    with pytest.raises(PlannerError, match="outside the resolved periods"):
        _planner(client).plan(request)


def test_future_month_is_unsupported_without_calling_llm() -> None:
    client = FakeClient([])
    plan = _planner(client).plan("Doanh thu tháng 12 năm 2026")
    assert plan.unsupported
    assert plan.reference_date == date(2026, 11, 12)
    assert not client.messages


def test_planner_rejects_model_reference_date_change() -> None:
    request = "Hiệu quả bán hàng theo khu vực"
    bad = _plan_payload(
        request, date(2026, 11, 11), "regional_performance", [("2026-10-14", "2026-11-12")]
    )
    with pytest.raises(PlannerError, match="changed the original request or reference date"):
        _planner(FakeClient([bad, bad])).plan(request)


def test_latest_order_date_uses_read_only_executor(monkeypatch: pytest.MonkeyPatch) -> None:
    observed: dict[str, Any] = {}

    class FakeExecutor:
        def execute(self, sql: str) -> QueryResult:
            observed["sql"] = sql
            return QueryResult(rows=[{"reference_date": "2026-11-12"}], truncated=False)

    def fake_from_environment(*, allowed_tables: set[str]) -> FakeExecutor:
        observed["allowed_tables"] = allowed_tables
        return FakeExecutor()

    monkeypatch.setattr(
        "src.agents.planner.ReadOnlyExecutor.from_environment", fake_from_environment
    )
    assert latest_order_date() == date(2026, 11, 12)
    assert observed["allowed_tables"] == {"don_hang"}
    assert observed["sql"] == "SELECT MAX(ngaydat) AS reference_date FROM don_hang"


def test_date_resolution_uses_last_occurring_month_without_a_clock() -> None:
    periods = resolve_date_ranges("Báo cáo tháng 11", date(2026, 2, 4), 30)
    assert periods[0].start == date(2025, 11, 1)
    assert periods[0].end == date(2025, 11, 30)


@pytest.mark.parametrize(
    ("anchor", "current_start", "previous_start", "previous_end"),
    [
        (date(2026, 11, 12), date(2026, 11, 9), date(2026, 11, 2), date(2026, 11, 5)),
        (date(2026, 11, 15), date(2026, 11, 9), date(2026, 11, 2), date(2026, 11, 8)),
        (date(2026, 11, 9), date(2026, 11, 9), date(2026, 11, 2), date(2026, 11, 2)),
    ],
)
def test_weekly_periods_use_equal_day_counts(
    anchor: date, current_start: date, previous_start: date, previous_end: date
) -> None:
    current, previous = resolve_date_ranges("Tuần này so với tuần trước", anchor, 30)
    assert (current.start, current.end) == (current_start, anchor)
    assert (previous.start, previous.end) == (previous_start, previous_end)
    assert (current.end - current.start).days == (previous.end - previous.start).days


def test_planner_rejects_previous_full_week_for_partial_current_week() -> None:
    request = "Báo cáo doanh thu tuần này so với tuần trước"
    anchor = date(2026, 11, 12)
    old_periods = [("2026-11-09", "2026-11-12"), ("2026-11-02", "2026-11-08")]
    old_plan = _plan_payload(request, anchor, "weekly_revenue", old_periods)
    with pytest.raises(PlannerError, match="outside the resolved periods"):
        _planner(FakeClient([old_plan, old_plan])).plan(request)


def test_planner_settings_load_from_config() -> None:
    settings = load_planner_settings()
    assert settings.max_data_questions > 0
    assert settings.default_window_days > 0


def test_groq_planner_uses_strict_json_schema_instead_of_json_object(tmp_path) -> None:
    request = "Hiệu quả bán hàng theo khu vực"
    anchor = date(2026, 11, 12)
    plan_data = _plan_payload(
        request, anchor, "regional_performance", [("2026-10-14", "2026-11-12")]
    )
    captured: list[dict[str, Any]] = []

    def transport(payload: dict[str, Any]) -> str:
        captured.append(payload)
        return json.dumps(plan_data, ensure_ascii=False)

    client = LLMClient(
        base_url="https://example.test",
        api_key="fake",
        model="openai/gpt-oss-120b",
        cache_directory=tmp_path,
        transport=transport,
    )
    planner = Planner(
        client=client,
        model_config=_model_config(),
        settings=PlannerSettings(
            max_data_questions=12, default_window_days=30, validation_retries=1
        ),
    )
    assert planner.plan(request, reference_date=anchor).template_ids == ["regional_performance"]
    assert captured[0]["response_format"] == REPORT_PLAN_RESPONSE_FORMAT
    assert captured[0]["response_format"]["json_schema"]["strict"] is True


def test_strict_response_schema_requires_all_fields_of_each_object() -> None:
    schema = REPORT_PLAN_RESPONSE_FORMAT["json_schema"]["schema"]
    assert set(schema["properties"]) == set(ReportPlan.model_fields)

    def check_object(node: dict[str, Any]) -> None:
        if node.get("type") == "object":
            assert node["additionalProperties"] is False
            assert set(node["required"]) == set(node["properties"])
            for child in node["properties"].values():
                check_object(child)
        if node.get("type") == "array":
            check_object(node["items"])

    check_object(schema)


@pytest.mark.parametrize(
    ("request_vi", "expected_start", "expected_end"),
    [
        (
            "Tạo báo cáo so sánh doanh thu trong 10 tháng gần nhất",
            date(2026, 2, 1),
            date(2026, 11, 12),
        ),
        ("So sánh doanh thu 12 tháng gần nhất", date(2025, 12, 1), date(2026, 11, 12)),
        ("Báo cáo doanh thu quý 3 năm 2026", date(2026, 7, 1), date(2026, 9, 30)),
        ("Báo cáo doanh thu năm 2026", date(2026, 1, 1), date(2026, 11, 12)),
    ],
)
def test_date_resolution_supports_recent_months_quarters_and_years(
    request_vi: str, expected_start: date, expected_end: date
) -> None:
    periods = resolve_date_ranges(request_vi, date(2026, 11, 12), 30)
    assert len(periods) == 1
    assert (periods[0].start, periods[0].end) == (expected_start, expected_end)


def test_planner_supports_custom_hybrid_plan_for_in_schema_requests() -> None:
    request = "Tạo báo cáo so sánh doanh thu trong 10 tháng gần nhất"
    anchor = date(2026, 11, 12)
    payload = {
        "request_vi": request,
        "reference_date": anchor.isoformat(),
        "template_ids": ["custom"],
        "sections": [
            {
                "id": "scope",
                "title_vi": "Phạm vi và cách tính",
                "questions": [
                    {
                        "id": "q1",
                        "text_vi": "Số đơn bị hủy (trangthai = 'Đã hủy') theo ngaydat từ 2026-02-01 đến 2026-11-12 là bao nhiêu?",
                        "purpose": "Đếm đơn bị loại trừ khỏi doanh thu",
                    }
                ],
            },
            {
                "id": "monthly_revenue",
                "title_vi": "Doanh thu theo từng tháng",
                "questions": [
                    {
                        "id": "q2",
                        "text_vi": "Tổng SUM(don_hang.tongtien) theo từng tháng từ 2026-02-01 đến 2026-11-12 của các đơn không bị hủy là bao nhiêu?",
                        "purpose": "Lấy chuỗi doanh thu 10 tháng để Analyst so sánh",
                    }
                ],
            },
        ],
        "unsupported": False,
        "reason_vi": None,
    }
    plan = _planner(FakeClient([payload])).plan(request)
    assert plan.template_ids == ["custom"]
    assert [section.id for section in plan.sections] == ["custom.scope", "custom.monthly_revenue"]
    assert not plan.unsupported


def test_planner_rejects_empty_custom_section() -> None:
    request = "Báo cáo giao hàng theo đơn vị vận chuyển tháng 10 năm 2026"
    anchor = date(2026, 11, 12)
    bad = {
        "request_vi": request,
        "reference_date": anchor.isoformat(),
        "template_ids": ["custom"],
        "sections": [
            {
                "id": "custom.scope",
                "title_vi": "Phạm vi",
                "questions": [],
            }
        ],
        "unsupported": False,
        "reason_vi": None,
    }
    with pytest.raises(PlannerError, match="custom section"):
        _planner(FakeClient([bad, bad])).plan(request)


def test_custom_plan_allows_subperiod_dates_within_resolved_range_and_rejects_outside() -> None:
    request = "Tạo báo cáo so sánh doanh thu trong 10 tháng gần nhất"
    anchor = date(2026, 11, 12)
    subperiod_plan = {
        "request_vi": request,
        "reference_date": anchor.isoformat(),
        "template_ids": ["custom"],
        "sections": [
            {
                "id": "custom.monthly_revenue",
                "title_vi": "Doanh thu từng tháng",
                "questions": [
                    {
                        "id": "feb2026",
                        "text_vi": "Tổng doanh thu từ 2026-02-01 đến 2026-02-28 là bao nhiêu?",
                        "purpose": "Doanh thu tháng 2/2026",
                    }
                ],
            }
        ],
        "unsupported": False,
        "reason_vi": None,
    }
    plan = _planner(FakeClient([subperiod_plan])).plan(request)
    assert plan.template_ids == ["custom"]

    outside = json.loads(json.dumps(subperiod_plan))
    outside["sections"][0]["questions"][0]["text_vi"] = (
        "Tổng doanh thu từ 2026-02-01 đến 2027-01-01 là bao nhiêu?"
    )
    with pytest.raises(PlannerError, match="outside the resolved periods"):
        _planner(FakeClient([outside, outside])).plan(request)


@pytest.mark.parametrize(
    ("request_vi", "expected_start", "expected_end"),
    [
        (
            "Phân tích sản phẩm bán chạy trong 3 tháng 8,9 và 10.",
            date(2026, 8, 1),
            date(2026, 10, 31),
        ),
        (
            "Báo cáo doanh thu từ tháng 5 đến tháng 8 năm 2026",
            date(2026, 5, 1),
            date(2026, 8, 31),
        ),
    ],
)
def test_date_resolution_supports_multi_month_and_month_ranges(
    request_vi: str, expected_start: date, expected_end: date
) -> None:
    periods = resolve_date_ranges(request_vi, date(2026, 11, 12), 30)
    assert len(periods) == 1
    assert (periods[0].start, periods[0].end) == (expected_start, expected_end)


def test_planner_allows_any_date_within_database_coverage_and_blocks_outside() -> None:
    request = "Báo cáo sản phẩm từ 15/03/2026 đến 20/06/2026"
    anchor = date(2026, 11, 12)
    min_date = date(2025, 11, 13)
    valid_plan = _plan_payload(request, anchor, "products_returns", [("2026-03-15", "2026-06-20")])
    plan = _planner(FakeClient([valid_plan])).plan(
        request, reference_date=anchor, min_order_date=min_date
    )
    assert plan.template_ids == ["products_returns"]

    too_early = _plan_payload(request, anchor, "products_returns", [("2025-01-01", "2026-06-20")])
    with pytest.raises(PlannerError, match="outside the resolved periods"):
        _planner(FakeClient([too_early, too_early])).plan(
            request, reference_date=anchor, min_order_date=min_date
        )
