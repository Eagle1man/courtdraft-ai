"""Pydantic-модели контракта данных draft-оркестратора.

Модели описывают план документа, секции, спорные вопросы, матрицу доказательств
и итоговый результат прогона. Оркестрация/LLM здесь не реализуются.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class SectionStatus(StrEnum):
    """Статус секции или документа в жизненном цикле черновика."""

    READY = "READY"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    BLOCKED = "BLOCKED"
    GENERATED = "GENERATED"
    VALIDATED = "VALIDATED"
    REJECTED = "REJECTED"


class IssueStatus(StrEnum):
    """Статус спорного вопроса."""

    OPEN = "OPEN"
    RESOLVED = "RESOLVED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


class EvidenceRelation(StrEnum):
    """Связь доказательства с вопросом/фактом."""

    SUPPORTS = "SUPPORTS"
    CONTRADICTS = "CONTRADICTS"
    RELATED = "RELATED"
    UNKNOWN = "UNKNOWN"


class Citation(BaseModel):
    """Ссылка на источник: документ и опорная цитата."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    doc_id: str = Field(min_length=1)
    quote: str = Field(min_length=1)


class FactClaim(BaseModel):
    """Фактическое утверждение, которое обязательно имеет источник."""

    model_config = ConfigDict(extra="forbid")

    fact_id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    source: Citation
    disputed: bool = False


class DraftSection(BaseModel):
    """Секция проекта судебного акта."""

    model_config = ConfigDict(extra="forbid")

    section_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    status: SectionStatus
    text: str | None = None
    citations: list[Citation] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    # Для фактических секций требуются citations; служебные секции можно пометить False.
    is_factual: bool = True
    # Фактические утверждения секции (если есть) — каждое со ссылкой на источник.
    claims: list[FactClaim] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_section(self) -> Self:
        """Проверяет локальные инварианты секции."""
        if self.status == SectionStatus.READY and self.gaps:
            raise ValueError(
                f"секция {self.section_id}: статус READY недопустим при наличии gaps"
            )
        if self.status == SectionStatus.VALIDATED and self.gaps:
            raise ValueError(
                f"секция {self.section_id}: статус VALIDATED недопустим при наличии gaps"
            )
        if (
            self.status in {SectionStatus.READY, SectionStatus.VALIDATED}
            and self.is_factual
            and not self.citations
        ):
            raise ValueError(
                f"секция {self.section_id}: фактическая секция без citations "
                f"(статус {self.status})"
            )
        if self.claims and not self.citations:
            # Утверждения без опорных citations секции делают источник непроверяемым.
            raise ValueError(
                f"секция {self.section_id}: при наличии фактических утверждений "
                "нужны citations секции"
            )
        return self


class DocumentPlan(BaseModel):
    """План документа: состав секций и общий статус готовности."""

    model_config = ConfigDict(extra="forbid")

    document_type: str = Field(min_length=1)
    sections: list[DraftSection] = Field(default_factory=list)
    status: SectionStatus
    gaps: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_plan(self) -> Self:
        """Проверяет инварианты плана документа."""
        section_gaps = [gap for section in self.sections for gap in section.gaps]
        all_gaps = [*self.gaps, *section_gaps]
        if self.status == SectionStatus.READY and all_gaps:
            raise ValueError("план не может быть READY при наличии gaps")
        if self.status == SectionStatus.READY:
            missing_citations = [
                section.section_id
                for section in self.sections
                if section.is_factual and not section.citations
            ]
            if missing_citations:
                missing = ", ".join(missing_citations)
                raise ValueError(
                    "план не может быть READY: у фактических секций нет citations: "
                    f"{missing}"
                )
            not_ready = [
                section.section_id
                for section in self.sections
                if section.status != SectionStatus.READY
            ]
            if not_ready:
                bad = ", ".join(not_ready)
                raise ValueError(
                    "план не может быть READY, пока секции не READY: " + bad
                )
        if self.status == SectionStatus.VALIDATED and all_gaps:
            raise ValueError("план не может быть VALIDATED при наличии gaps")
        return self


class Issue(BaseModel):
    """Спорный вопрос, требующий разрешения в проекте."""

    model_config = ConfigDict(extra="forbid")

    issue_id: str = Field(min_length=1)
    question: str = Field(min_length=1)
    plaintiff_position: str = ""
    defendant_position: str = ""
    fact_ids: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    status: IssueStatus


class IssueMatrix(BaseModel):
    """Матрица спорных вопросов по делу."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1)
    issues: list[Issue] = Field(default_factory=list)


class EvidenceLink(BaseModel):
    """Связь доказательства с фактом/вопросом."""

    model_config = ConfigDict(extra="forbid")

    issue_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    fact_id: str = Field(min_length=1)
    relation: EvidenceRelation


class EvidenceMatrix(BaseModel):
    """Матрица доказательств по делу."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1)
    links: list[EvidenceLink] = Field(default_factory=list)


class DraftResult(BaseModel):
    """Результат формирования проекта судебного акта."""

    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(min_length=1)
    sections: list[DraftSection] = Field(default_factory=list)
    plan: DocumentPlan
    gaps: list[str] = Field(default_factory=list)
    needs_review: bool = False

    @model_validator(mode="after")
    def _validate_result(self) -> Self:
        """Проверяет целостность результата проекта."""
        errors = validate_draft_result(self)
        if errors:
            raise ValueError("; ".join(errors))
        return self


def _collect_gaps(result: DraftResult) -> list[str]:
    """Собирает все пробелы из результата, плана и секций."""
    gaps = list(result.gaps)
    gaps.extend(result.plan.gaps)
    for section in result.plan.sections:
        gaps.extend(section.gaps)
    for section in result.sections:
        gaps.extend(section.gaps)
    # Сохраняем порядок, но убираем точные дубли для читаемости отчёта.
    seen: set[str] = set()
    unique: list[str] = []
    for gap in gaps:
        if gap not in seen:
            seen.add(gap)
            unique.append(gap)
    return unique


def validate_draft_result(result: DraftResult) -> list[str]:
    """Возвращает список ошибок валидации результата черновика.

    Проверяет инварианты, которые должны быть понятны вызывающему коду:
    - фактические утверждения имеют источник;
    - секции/план не помечены VALIDATED при наличии gaps;
    - фактические секции с готовым/валидированным статусом имеют citations.
    """
    errors: list[str] = []
    all_gaps = _collect_gaps(result)

    for section in [*result.plan.sections, *result.sections]:
        for claim in section.claims:
            # source обязательна по модели; проверяем содержимое для понятной диагностики.
            if not claim.source.doc_id.strip() or not claim.source.quote.strip():
                errors.append(
                    f"секция {section.section_id}: факт {claim.fact_id} имеет пустой source"
                )

        if section.status == SectionStatus.VALIDATED and all_gaps:
            errors.append(
                f"секция {section.section_id}: статус VALIDATED недопустим при наличии gaps"
            )
        if section.status == SectionStatus.READY and section.gaps:
            errors.append(
                f"секция {section.section_id}: статус READY недопустим при наличии gaps"
            )
        if (
            section.status in {SectionStatus.READY, SectionStatus.VALIDATED}
            and section.is_factual
            and not section.citations
        ):
            errors.append(
                f"секция {section.section_id}: фактическая секция без citations "
                f"(статус {section.status})"
            )
        if section.claims and not section.citations:
            errors.append(
                f"секция {section.section_id}: есть фактические утверждения без citations секции"
            )

    if result.plan.status == SectionStatus.VALIDATED and all_gaps:
        errors.append("план: статус VALIDATED недопустим при наличии gaps")
    if result.plan.status == SectionStatus.READY and all_gaps:
        errors.append("план: статус READY недопустим при наличии gaps")
    if result.plan.status == SectionStatus.READY:
        missing = [
            s.section_id
            for s in result.plan.sections
            if s.is_factual and not s.citations
        ]
        if missing:
            errors.append(
                "план: фактические секции без citations: " + ", ".join(missing)
            )

    # Защитная проверка на случай обхода model_validator через model_construct.
    for idx, gap in enumerate(all_gaps):
        if not gap.strip():
            errors.append(f"gap #{idx + 1}: пустой текст пробела")

    return errors
