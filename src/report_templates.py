"""Load and validate the three report templates."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import Field, model_validator

from src.schemas import ContractModel, NonEmptyStr


TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "configs" / "report_templates"


class TemplateSection(ContractModel):
    id: NonEmptyStr
    title_vi: NonEmptyStr
    required: bool = True
    analysis_types: list[NonEmptyStr] = Field(min_length=1)
    sample_questions: list[NonEmptyStr] = Field(min_length=1)


class ReportTemplate(ContractModel):
    id: NonEmptyStr
    title_vi: NonEmptyStr
    description_vi: NonEmptyStr
    sections: list[TemplateSection] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_sections(self) -> ReportTemplate:
        section_ids = [section.id for section in self.sections]
        if len(section_ids) != len(set(section_ids)):
            raise ValueError("Template section IDs must be unique.")
        if not any(section.required for section in self.sections):
            raise ValueError("A template requires at least one required section.")
        return self


def load_report_template(path: Path) -> ReportTemplate:
    """Parse one YAML file and reject malformed or mismatched templates."""

    with path.open(encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    template = ReportTemplate.model_validate(raw)
    if template.id != path.stem:
        raise ValueError(f"Template ID {template.id!r} does not match {path.name!r}.")
    return template


def load_report_templates(directory: Path = TEMPLATE_DIR) -> dict[str, ReportTemplate]:
    """Return templates keyed by stable ID."""

    paths = sorted(directory.glob("*.yaml"))
    if not paths:
        raise ValueError(f"No report templates found in {directory}.")
    return {path.stem: load_report_template(path) for path in paths}
