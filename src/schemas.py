"""Shared serializable data contracts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


@dataclass(frozen=True)
class QueryResult:
    rows: list[dict[str, Any]]
    truncated: bool
    columns: tuple[str, ...] = ()


NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class ContractModel(BaseModel):
    """Reject unrecognized fields at agent boundaries."""

    model_config = ConfigDict(extra="forbid")


class DataQuestion(ContractModel):
    id: NonEmptyStr
    text_vi: NonEmptyStr
    purpose: NonEmptyStr


class PlannedSection(ContractModel):
    id: NonEmptyStr
    title_vi: NonEmptyStr
    questions: list[DataQuestion] = Field(default_factory=list)


class ReportPlan(ContractModel):
    request_vi: NonEmptyStr
    reference_date: date
    template_ids: list[NonEmptyStr] = Field(default_factory=list)
    sections: list[PlannedSection] = Field(default_factory=list)
    unsupported: bool = False
    reason_vi: str | None = None

    @model_validator(mode="after")
    def validate_plan(self) -> ReportPlan:
        if self.unsupported:
            if not self.reason_vi or not self.reason_vi.strip():
                raise ValueError("Unsupported plans require a reason.")
            if self.sections:
                raise ValueError("Unsupported plans cannot contain sections.")
        elif not self.sections:
            raise ValueError("Supported plans require at least one section.")
        section_ids = [section.id for section in self.sections]
        question_ids = [question.id for section in self.sections for question in section.questions]
        if len(section_ids) != len(set(section_ids)) or len(question_ids) != len(set(question_ids)):
            raise ValueError("Section and question IDs must be unique within a plan.")
        return self


class Figure(ContractModel):
    id: NonEmptyStr
    value: Decimal
    unit: NonEmptyStr
    query_id: NonEmptyStr
    kind: Literal["direct", "derived"]
    column: NonEmptyStr | None = None
    row_ref: int | None = Field(default=None, ge=0)
    formula: NonEmptyStr | None = None
    source_query_ids: list[NonEmptyStr] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_provenance(self) -> Figure:
        if not self.value.is_finite():
            raise ValueError("Figure value must be finite.")
        if self.kind == "direct":
            if self.column is None or self.row_ref is None:
                raise ValueError("Direct figures require a column and row_ref.")
            if self.formula is not None or self.source_query_ids:
                raise ValueError("Direct figures cannot have derived provenance.")
        elif self.formula is None or not self.source_query_ids:
            raise ValueError("Derived figures require a formula and source_query_ids.")
        elif self.query_id not in self.source_query_ids:
            raise ValueError("Derived figure query_id must be among source_query_ids.")
        elif len(self.source_query_ids) != len(set(self.source_query_ids)):
            raise ValueError("Derived figure source_query_ids must be unique.")
        return self


class Claim(ContractModel):
    id: NonEmptyStr
    text_vi: NonEmptyStr
    figures: list[Figure] = Field(default_factory=list)
    qualitative: bool = False

    @model_validator(mode="after")
    def validate_sources(self) -> Claim:
        if not self.figures and not self.qualitative:
            raise ValueError("A claim needs a sourced figure or a qualitative marker.")
        figure_ids = [figure.id for figure in self.figures]
        if len(figure_ids) != len(set(figure_ids)):
            raise ValueError("Figure IDs must be unique within a claim.")
        return self


class ReportSection(ContractModel):
    id: NonEmptyStr
    title_vi: NonEmptyStr
    claims: list[Claim] = Field(default_factory=list)
    charts: list[NonEmptyStr] = Field(default_factory=list)


class ReportDraft(ContractModel):
    title_vi: NonEmptyStr
    sections: list[ReportSection] = Field(min_length=1)
    methodology_vi: str | None = None
    limitations_vi: str | None = None

    @model_validator(mode="after")
    def validate_ids(self) -> ReportDraft:
        section_ids = [section.id for section in self.sections]
        claim_ids = [claim.id for section in self.sections for claim in section.claims]
        if len(section_ids) != len(set(section_ids)) or len(claim_ids) != len(set(claim_ids)):
            raise ValueError("Section and claim IDs must be unique within a draft.")
        return self


class ClaimReview(ContractModel):
    claim_id: NonEmptyStr
    passed: bool
    reason_vi: str | None = None

    @model_validator(mode="after")
    def validate_reason(self) -> ClaimReview:
        if not self.passed and (not self.reason_vi or not self.reason_vi.strip()):
            raise ValueError("Rejected claims require a reason.")
        return self


class VerificationReport(ContractModel):
    reviews: list[ClaimReview] = Field(min_length=1)
    passed: bool

    @model_validator(mode="after")
    def validate_result(self) -> VerificationReport:
        review_ids = [review.claim_id for review in self.reviews]
        if len(review_ids) != len(set(review_ids)):
            raise ValueError("Each claim may be reviewed once.")
        if self.passed != all(review.passed for review in self.reviews):
            raise ValueError("Overall result must match claim reviews.")
        return self


class ReportState(ContractModel):
    request_vi: NonEmptyStr
    plan: ReportPlan | None = None
    query_results: dict[str, QueryResult] = Field(default_factory=dict)
    figures: list[Figure] = Field(default_factory=list)
    draft: ReportDraft | None = None
    verification: VerificationReport | None = None
    revision_count: int = Field(default=0, ge=0)
