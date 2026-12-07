"""Turn a Vietnamese report request into a bounded, dated report plan."""

from __future__ import annotations

import calendar
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Protocol

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from src.config import ROOT, ModelConfig, get_model_config
from src.llm.client import LLMClient
from src.prompts import load_system_prompt
from src.report_templates import ReportTemplate, load_report_templates
from src.safety.executor import ReadOnlyExecutor
from src.schemas import ReportPlan


PLANNER_CONFIG = ROOT / "configs" / "planner.yaml"
CUSTOM_TEMPLATE_ID = "custom"
MONTH_RANGE_PATTERN = re.compile(
    r"\btừ\s+tháng\s*(\d{1,2})\s*(?:đến|tới|-|–)\s*(?:tháng\s*)?(\d{1,2})(?:\s*(?:năm|/|-)\s*(\d{4}))?\b",
    re.I,
)
MULTI_MONTH_PATTERN = re.compile(
    r"\btháng\s*(\d{1,2}(?:\s*(?:,|và|&)\s*(?:tháng\s*)?\d{1,2})+)(?:\s*(?:năm|/|-)\s*(\d{4}))?\b",
    re.I,
)
MONTH_PATTERN = re.compile(r"\btháng\s*(\d{1,2})(?:\s*(?:năm|/|-)\s*(\d{4}))?\b", re.I)
RECENT_MONTHS_PATTERN = re.compile(r"\b(\d{1,2})\s*tháng\s+gần\s+nhất\b", re.I)
QUARTER_PATTERN = re.compile(r"\bquý\s*(\d)(?:\s*(?:năm|/|-)\s*(\d{4}))?\b", re.I)
YEAR_PATTERN = re.compile(r"\bnăm\s*(\d{4})\b", re.I)
REPORT_PLAN_RESPONSE_FORMAT: dict[str, Any] = {
    "type": "json_schema",
    "json_schema": {
        "name": "report_plan",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "request_vi": {"type": "string"},
                "reference_date": {"type": "string"},
                "template_ids": {"type": "array", "items": {"type": "string"}},
                "sections": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "title_vi": {"type": "string"},
                            "questions": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "id": {"type": "string"},
                                        "text_vi": {"type": "string"},
                                        "purpose": {"type": "string"},
                                    },
                                    "required": ["id", "text_vi", "purpose"],
                                    "additionalProperties": False,
                                },
                            },
                        },
                        "required": ["id", "title_vi", "questions"],
                        "additionalProperties": False,
                    },
                },
                "unsupported": {"type": "boolean"},
                "reason_vi": {"type": ["string", "null"]},
            },
            "required": [
                "request_vi",
                "reference_date",
                "template_ids",
                "sections",
                "unsupported",
                "reason_vi",
            ],
            "additionalProperties": False,
        },
    },
}


class PlannerError(ValueError):
    """The request or model output cannot form a trustworthy plan."""


class FuturePeriodError(PlannerError):
    """The requested period begins after the available dataset."""


class PlannerSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_data_questions: int = Field(gt=0)
    default_window_days: int = Field(gt=0)
    validation_retries: int = Field(ge=0, le=3)


@dataclass(frozen=True)
class DateRange:
    label_vi: str
    start: date
    end: date

    def as_dict(self) -> dict[str, str]:
        return {
            "label_vi": self.label_vi,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
        }


class StructuredClient(Protocol):
    def complete_structured(
        self, model_type: type[ReportPlan], messages: list[dict[str, str]], **kwargs: Any
    ) -> ReportPlan: ...


def _date_within_bounds(raw_date: str, *, min_date: date | None, max_date: date) -> bool:
    try:
        parsed = date.fromisoformat(raw_date)
    except ValueError:
        return False
    if min_date is not None and parsed < min_date:
        return False
    return parsed <= max_date


def load_planner_settings(path: Path = PLANNER_CONFIG) -> PlannerSettings:
    with path.open(encoding="utf-8") as handle:
        return PlannerSettings.model_validate(yaml.safe_load(handle))


def earliest_order_date() -> date | None:
    """Read the earliest order date available in the dataset through the read-only executor."""

    executor = ReadOnlyExecutor.from_environment(allowed_tables={"don_hang"})
    result = executor.execute("SELECT MIN(ngaydat) AS min_date FROM don_hang")
    raw = result.rows[0].get("min_date") if result.rows else None
    if raw is None:
        return None
    try:
        return date.fromisoformat(str(raw))
    except ValueError as exc:
        raise PlannerError("Database returned an invalid earliest order date.") from exc


def latest_order_date() -> date:
    """Read the dataset's reference date through the existing read-only execution path."""

    executor = ReadOnlyExecutor.from_environment(allowed_tables={"don_hang"})
    result = executor.execute("SELECT MAX(ngaydat) AS reference_date FROM don_hang")
    raw = result.rows[0].get("reference_date") if result.rows else None
    if raw is None:
        raise PlannerError("No order dates are available to anchor the report.")
    try:
        return date.fromisoformat(str(raw))
    except ValueError as exc:
        raise PlannerError("Database returned an invalid reference date.") from exc


def resolve_date_ranges(
    request_vi: str, reference_date: date, default_window_days: int
) -> list[DateRange]:
    """Resolve supported relative/monthly/quarterly/yearly periods without the system clock."""

    recent_months = RECENT_MONTHS_PATTERN.search(request_vi)
    if recent_months:
        months = int(recent_months.group(1))
        if months <= 0:
            raise PlannerError("Month window must contain at least one month.")
        total_months = reference_date.year * 12 + (reference_date.month - 1) - (months - 1)
        start_year, start_month_zero = divmod(total_months, 12)
        start = date(start_year, start_month_zero + 1, 1)
        return [DateRange(f"{months} tháng gần nhất", start, reference_date)]

    month_range = MONTH_RANGE_PATTERN.search(request_vi)
    if month_range:
        start_month = int(month_range.group(1))
        end_month = int(month_range.group(2))
        if not (1 <= start_month <= 12 and 1 <= end_month <= 12) or start_month > end_month:
            raise PlannerError("Month range in report request must be valid (1..12).")
        year = int(month_range.group(3)) if month_range.group(3) else reference_date.year
        if not month_range.group(3) and start_month > reference_date.month:
            year -= 1
        start = date(year, start_month, 1)
        if start > reference_date:
            raise FuturePeriodError("Requested month range starts after the dataset reference date.")
        end_day = calendar.monthrange(year, end_month)[1]
        return [
            DateRange(
                f"tháng {start_month}–{end_month}/{year}",
                start,
                min(date(year, end_month, end_day), reference_date),
            )
        ]

    multi_month = MULTI_MONTH_PATTERN.search(request_vi)
    if multi_month:
        months_list = [int(item) for item in re.findall(r"\d{1,2}", multi_month.group(1))]
        if any(not 1 <= m <= 12 for m in months_list):
            raise PlannerError("Months in report request must be between 1 and 12.")
        first_month = min(months_list)
        last_month = max(months_list)
        year = int(multi_month.group(2)) if multi_month.group(2) else reference_date.year
        if not multi_month.group(2) and first_month > reference_date.month:
            year -= 1
        start = date(year, first_month, 1)
        if start > reference_date:
            raise FuturePeriodError("Requested months start after the dataset reference date.")
        end_day = calendar.monthrange(year, last_month)[1]
        label = ", ".join(str(m) for m in sorted(set(months_list)))
        return [
            DateRange(
                f"tháng {label}/{year}",
                start,
                min(date(year, last_month, end_day), reference_date),
            )
        ]

    month = MONTH_PATTERN.search(request_vi)
    if month:
        month_number = int(month.group(1))
        if not 1 <= month_number <= 12:
            raise PlannerError("Month in report request must be between 1 and 12.")
        year = int(month.group(2)) if month.group(2) else reference_date.year
        if not month.group(2) and month_number > reference_date.month:
            year -= 1
        start = date(year, month_number, 1)
        if start > reference_date:
            raise FuturePeriodError("Requested month starts after the dataset reference date.")
        month_end = date(year, month_number, calendar.monthrange(year, month_number)[1])
        return [DateRange(f"tháng {month_number}/{year}", start, min(month_end, reference_date))]

    quarter = QUARTER_PATTERN.search(request_vi)
    if quarter:
        quarter_number = int(quarter.group(1))
        if not 1 <= quarter_number <= 4:
            raise PlannerError("Quarter in report request must be between 1 and 4.")
        start_month = (quarter_number - 1) * 3 + 1
        end_month = quarter_number * 3
        year = int(quarter.group(2)) if quarter.group(2) else reference_date.year
        if not quarter.group(2) and start_month > reference_date.month:
            year -= 1
        start = date(year, start_month, 1)
        if start > reference_date:
            raise FuturePeriodError("Requested quarter starts after the dataset reference date.")
        quarter_end = date(year, end_month, calendar.monthrange(year, end_month)[1])
        return [
            DateRange(
                f"quý {quarter_number}/{year}", start, min(quarter_end, reference_date)
            )
        ]

    year_match = YEAR_PATTERN.search(request_vi)
    if year_match:
        year = int(year_match.group(1))
        start = date(year, 1, 1)
        if start > reference_date:
            raise FuturePeriodError("Requested year starts after the dataset reference date.")
        return [DateRange(f"năm {year}", start, min(date(year, 12, 31), reference_date))]

    if "tuần" in request_vi.lower():
        current_start = reference_date - timedelta(days=reference_date.weekday())
        previous_start = current_start - timedelta(days=7)
        return [
            DateRange("tuần báo cáo đến ngày tham chiếu", current_start, reference_date),
            DateRange(
                "tuần trước đến cùng thứ", previous_start, reference_date - timedelta(days=7)
            ),
        ]

    days_match = re.search(r"\b(\d{1,3})\s*ngày\s+gần\s+nhất\b", request_vi, re.I)
    days = int(days_match.group(1)) if days_match else default_window_days
    if days <= 0:
        raise PlannerError("Report window must contain at least one day.")
    return [
        DateRange(
            f"{days} ngày gần nhất", reference_date - timedelta(days=days - 1), reference_date
        )
    ]


class Planner:
    def __init__(
        self,
        *,
        client: StructuredClient,
        model_config: ModelConfig,
        settings: PlannerSettings,
        reference_date_provider: Callable[[], date] = latest_order_date,
        min_date_provider: Callable[[], date | None] | None = None,
        templates: dict[str, ReportTemplate] | None = None,
        prompt: str | None = None,
    ) -> None:
        self.client = client
        self.model_config = model_config
        self.settings = settings
        self.reference_date_provider = reference_date_provider
        self.min_date_provider = min_date_provider
        self.templates = templates if templates is not None else load_report_templates()
        self.prompt = prompt if prompt is not None else load_system_prompt("planner")

    @classmethod
    def from_environment(cls) -> Planner:
        model = get_model_config("planner")
        client = LLMClient(
            base_url=model.base_url,
            api_key=model.api_key,
            model=model.model,
            timeout_seconds=model.timeout_seconds,
        )
        return cls(
            client=client,
            model_config=model,
            settings=load_planner_settings(),
            min_date_provider=earliest_order_date,
        )

    def plan(
        self,
        request_vi: str,
        *,
        reference_date: date | None = None,
        min_order_date: date | None = None,
        use_cache: bool = True,
    ) -> ReportPlan:
        request_vi = request_vi.strip()
        if not request_vi:
            raise PlannerError("Report request cannot be blank.")
        anchor = reference_date if reference_date is not None else self.reference_date_provider()
        if not isinstance(anchor, date):
            raise PlannerError("Reference date must be a date.")
        resolved_min_date = min_order_date
        if resolved_min_date is None and reference_date is None and self.min_date_provider:
            resolved_min_date = self.min_date_provider()
        try:
            ranges = resolve_date_ranges(request_vi, anchor, self.settings.default_window_days)
        except FuturePeriodError:
            return ReportPlan(
                request_vi=request_vi,
                reference_date=anchor,
                unsupported=True,
                reason_vi="Khoảng thời gian yêu cầu nằm sau ngày cuối có dữ liệu đơn hàng.",
            )

        context = {
            "request_vi": request_vi,
            "reference_date": anchor.isoformat(),
            "data_coverage": {
                "min_order_date": resolved_min_date.isoformat() if resolved_min_date else None,
                "max_order_date": anchor.isoformat(),
            },
            "date_ranges": [period.as_dict() for period in ranges],
            "max_data_questions": self.settings.max_data_questions,
            "templates": [template.model_dump() for template in self.templates.values()],
        }
        messages = [
            {"role": "system", "content": self.prompt},
            {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
        ]
        for attempt in range(self.settings.validation_retries + 1):
            try:
                plan = self.client.complete_structured(
                    ReportPlan,
                    messages,
                    temperature=self.model_config.temperature,
                    max_tokens=self.model_config.max_tokens,
                    retries=3,
                    use_cache=use_cache,
                    response_format=REPORT_PLAN_RESPONSE_FORMAT,
                )
                plan = self._normalize_plan(plan)
                self._validate_plan(
                    plan, request_vi, anchor, ranges, min_order_date=resolved_min_date
                )
                return plan
            except (ValidationError, PlannerError) as exc:
                if attempt == self.settings.validation_retries:
                    raise PlannerError(f"Planner output failed validation: {exc}") from exc
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"Kế hoạch trước không hợp lệ: {exc}. "
                            f"Chỉ dùng các khoảng ngày chính xác sau: "
                            f"{json.dumps([period.as_dict() for period in ranges], ensure_ascii=False)}. "
                            "Giữ nguyên các phần đã đúng và trả lại JSON đúng hợp đồng."
                        ),
                    }
                )
        raise AssertionError("unreachable")

    def _normalize_plan(self, plan: ReportPlan) -> ReportPlan:
        """Fix unambiguous template IDs and the known canceled-order literal."""

        if plan.unsupported:
            return plan
        sections = []
        for section in plan.sections:
            section_id = section.id
            if "." not in section_id:
                if plan.template_ids == [CUSTOM_TEMPLATE_ID]:
                    section_id = f"{CUSTOM_TEMPLATE_ID}.{section_id}"
                else:
                    candidates = [
                        f"{template_id}.{section_id}"
                        for template_id in plan.template_ids
                        if template_id in self.templates
                        and any(
                            item.id == section_id for item in self.templates[template_id].sections
                        )
                    ]
                    if len(candidates) == 1:
                        section_id = candidates[0]
            questions = [
                question.model_copy(
                    update={"text_vi": question.text_vi.replace("'Hủy'", "'Đã hủy'")}
                )
                for question in section.questions
            ]
            sections.append(section.model_copy(update={"id": section_id, "questions": questions}))
        return ReportPlan.model_validate(
            plan.model_copy(update={"sections": sections}).model_dump()
        )

    def _validate_plan(
        self,
        plan: ReportPlan,
        request_vi: str,
        anchor: date,
        ranges: list[DateRange],
        *,
        min_order_date: date | None = None,
    ) -> None:
        if plan.request_vi != request_vi or plan.reference_date != anchor:
            raise PlannerError("Planner changed the original request or reference date.")
        if plan.unsupported:
            if plan.template_ids or plan.sections:
                raise PlannerError("Unsupported plans must not select templates or sections.")
            return
        selected = plan.template_ids
        if not selected or len(selected) != len(set(selected)):
            raise PlannerError("Supported plans require unique template IDs.")
        if selected == [CUSTOM_TEMPLATE_ID]:
            if any(not section.id.startswith(f"{CUSTOM_TEMPLATE_ID}.") for section in plan.sections):
                raise PlannerError("Custom plan sections must use 'custom.<section_id>' IDs.")
            if any(not section.questions for section in plan.sections):
                raise PlannerError("Every custom section needs a data question.")
        else:
            if any(template_id not in self.templates for template_id in selected):
                raise PlannerError("Planner selected an unknown report template.")
            required_ids = {
                f"{template_id}.{section.id}"
                for template_id in selected
                for section in self.templates[template_id].sections
                if section.required
            }
            allowed_ids = {
                f"{template_id}.{section.id}"
                for template_id in selected
                for section in self.templates[template_id].sections
            }
            actual_ids = {section.id for section in plan.sections}
            if not actual_ids <= allowed_ids:
                raise PlannerError(
                    f"Plan contains unknown sections: {sorted(actual_ids - allowed_ids)}"
                )
            if not required_ids <= actual_ids:
                raise PlannerError(
                    f"Plan is missing required sections: {sorted(required_ids - actual_ids)}"
                )
            if any(
                not any(
                    section.questions for section in plan.sections if section.id == section_id
                )
                for section_id in required_ids
            ):
                raise PlannerError("Every required section needs a data question.")
        questions = [question for section in plan.sections for question in section.questions]
        if not questions or len(questions) > self.settings.max_data_questions:
            raise PlannerError("Plan exceeds the configured data question limit or has none.")
        valid_pairs = [(period.start.isoformat(), period.end.isoformat()) for period in ranges]
        valid_dates = {value for pair in valid_pairs for value in pair}
        strict_weekly = "tuần" in request_vi.lower() and len(ranges) == 2
        for question in questions:
            found_dates = set(re.findall(r"\b\d{4}-\d{2}-\d{2}\b", question.text_vi))
            if strict_weekly:
                invalid_dates = found_dates - valid_dates
            else:
                invalid_dates = {
                    raw_date
                    for raw_date in found_dates
                    if not _date_within_bounds(
                        raw_date, min_date=min_order_date, max_date=anchor
                    )
                }
            if invalid_dates:
                raise PlannerError(
                    f"Question {question.id} contains {sorted(invalid_dates)} outside the "
                    f"resolved periods {valid_pairs}."
                )
        if strict_weekly:
            if any(
                not any(
                    start in question.text_vi and end in question.text_vi
                    for start, end in valid_pairs
                )
                for question in questions
            ):
                raise PlannerError("Every data question needs an explicit allowed date range.")
            if any(
                not any(
                    start in question.text_vi and end in question.text_vi
                    for question in questions
                )
                for start, end in valid_pairs
            ):
                raise PlannerError("The plan is missing a requested comparison period.")
        elif any(not re.search(r"\b\d{4}-\d{2}-\d{2}\b", q.text_vi) for q in questions):
            raise PlannerError("Every data question needs an explicit allowed date range.")
