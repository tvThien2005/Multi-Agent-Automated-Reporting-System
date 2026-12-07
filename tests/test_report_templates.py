"""Validate the shipped report templates and loader failure behavior."""

import pytest
from pydantic import ValidationError

from src.report_templates import ReportTemplate, load_report_template, load_report_templates


def test_shipped_report_templates_are_valid_and_have_required_analysis() -> None:
    templates = load_report_templates()
    assert set(templates) == {
        "weekly_revenue",
        "regional_performance",
        "products_returns",
    }
    for template in templates.values():
        assert template.sections
        assert all(
            section.analysis_types and section.sample_questions for section in template.sections
        )
        assert all(section.required for section in template.sections)
        assert ReportTemplate.model_validate_json(template.model_dump_json()) == template


def test_template_rejects_duplicate_section_ids() -> None:
    template = load_report_templates()["weekly_revenue"]
    raw = template.model_dump()
    raw["sections"][1]["id"] = raw["sections"][0]["id"]
    with pytest.raises(ValidationError, match="unique"):
        ReportTemplate.model_validate(raw)


def test_loader_rejects_mismatched_filename_and_template_id(tmp_path) -> None:
    path = tmp_path / "other.yaml"
    path.write_text(
        "id: weekly_revenue\n"
        "title_vi: Doanh thu\n"
        "description_vi: Mẫu thử\n"
        "sections:\n"
        "  - id: summary\n"
        "    title_vi: Tổng quan\n"
        "    analysis_types: [comparison]\n"
        "    sample_questions: ['Doanh thu là bao nhiêu?']\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="does not match"):
        load_report_template(path)
