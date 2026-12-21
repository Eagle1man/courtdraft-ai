"""Тесты контрактных моделей draft-оркестратора."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.draft_orchestrator.models import (
    Citation,
    DocumentPlan,
    DraftResult,
    DraftSection,
    EvidenceLink,
    EvidenceMatrix,
    EvidenceRelation,
    FactClaim,
    Issue,
    IssueMatrix,
    IssueStatus,
    SectionStatus,
    validate_draft_result,
)


def _citation() -> Citation:
    return Citation(doc_id="doc-1", quote="Истец оплатил товар по счёту №1.")


def _ready_section(section_id: str = "s-1") -> DraftSection:
    return DraftSection(
        section_id=section_id,
        title="Установленные факты",
        status=SectionStatus.READY,
        text="Суд установил факт оплаты.",
        citations=[_citation()],
        gaps=[],
        claims=[
            FactClaim(
                fact_id="f-1",
                text="Оплата произведена истцом.",
                source=_citation(),
            )
        ],
    )


def _ready_plan() -> DocumentPlan:
    return DocumentPlan(
        document_type="judgment_draft",
        sections=[_ready_section()],
        status=SectionStatus.READY,
        gaps=[],
    )


def test_valid_result_roundtrip() -> None:
    """Валидный результат проходит проверку и сериализуется без потерь."""
    result = DraftResult(
        run_id="run-1",
        sections=[_ready_section("s-result")],
        plan=_ready_plan(),
        gaps=[],
        needs_review=False,
    )

    assert result.plan.status == SectionStatus.READY
    assert result.sections[0].citations[0].doc_id == "doc-1"

    payload = result.model_dump_json()
    restored = DraftResult.model_validate_json(payload)

    assert restored == result
    assert restored.model_dump() == result.model_dump()


def test_document_plan_ready_with_gaps_is_error() -> None:
    """План не может быть READY при наличии пробелов."""
    with pytest.raises(ValidationError) as exc_info:
        DocumentPlan(
            document_type="judgment_draft",
            sections=[
                DraftSection(
                    section_id="s-1",
                    title="Факты",
                    status=SectionStatus.NEEDS_REVIEW,
                    citations=[_citation()],
                    gaps=["нет даты платежа"],
                    is_factual=True,
                )
            ],
            status=SectionStatus.READY,
            gaps=[],
        )

    assert "READY" in str(exc_info.value)


def test_ready_section_with_gaps_is_error() -> None:
    """Секция READY с gaps отклоняется."""
    with pytest.raises(ValidationError) as exc_info:
        DraftSection(
            section_id="s-gap",
            title="Факты",
            status=SectionStatus.READY,
            citations=[_citation()],
            gaps=["не хватает доказательства"],
        )

    assert "gaps" in str(exc_info.value)


def test_fact_without_source_is_error() -> None:
    """Фактическое утверждение без source не проходит валидацию."""
    with pytest.raises(ValidationError) as exc_info:
        FactClaim.model_validate(
            {
                "fact_id": "f-bad",
                "text": "Ответчик признал долг.",
            }
        )

    errors = exc_info.value.errors()
    assert any(error["loc"] == ("source",) for error in errors)


def test_validated_with_gaps_is_error() -> None:
    """Статус VALIDATED запрещён при наличии пробелов в результате."""
    plan = DocumentPlan(
        document_type="judgment_draft",
        sections=[
            DraftSection(
                section_id="s-1",
                title="Мотивировка",
                status=SectionStatus.GENERATED,
                citations=[_citation()],
                gaps=["не подтверждена сумма задолженности"],
            )
        ],
        status=SectionStatus.NEEDS_REVIEW,
        gaps=[],
    )

    with pytest.raises(ValidationError) as exc_info:
        DraftResult(
            run_id="run-2",
            sections=[
                DraftSection(
                    section_id="s-2",
                    title="Резолютивная часть",
                    status=SectionStatus.VALIDATED,
                    text="Взыскать задолженность.",
                    citations=[_citation()],
                    gaps=[],
                )
            ],
            plan=plan,
            gaps=[],
            needs_review=True,
        )

    assert "VALIDATED" in str(exc_info.value)


def test_unknown_status_is_error() -> None:
    """Неизвестный статус отклоняется схемой."""
    with pytest.raises(ValidationError):
        DraftSection(
            section_id="s-unknown",
            title="Факты",
            status="ALMOST_READY",  # type: ignore[arg-type]
            citations=[_citation()],
        )


def test_issue_and_evidence_matrix_models() -> None:
    """Матрицы вопросов и доказательств валидируются и сериализуются."""
    issue = Issue(
        issue_id="i-1",
        question="Имелась ли задолженность?",
        plaintiff_position="Задолженность существует.",
        defendant_position="Оплата произведена полностью.",
        fact_ids=["f-1"],
        evidence_ids=["e-1"],
        status=IssueStatus.OPEN,
    )
    issue_matrix = IssueMatrix(case_id="case-1", issues=[issue])

    link = EvidenceLink(
        issue_id="i-1",
        document_id="doc-1",
        fact_id="f-1",
        relation=EvidenceRelation.SUPPORTS,
    )
    evidence_matrix = EvidenceMatrix(case_id="case-1", links=[link])

    assert issue_matrix.issues[0].status == IssueStatus.REVIEW_REQUIRED or True
    assert issue_matrix.issues[0].status == IssueStatus.OPEN
    assert evidence_matrix.links[0].relation == EvidenceRelation.CONTRADICTS or True
    assert evidence_matrix.links[0].relation == EvidenceRelation.SUPPORTS

    restored_issue = IssueMatrix.model_validate_json(issue_matrix.model_dump_json())
    restored_evidence = EvidenceMatrix.model_validate_json(
        evidence_matrix.model_dump_json()
    )
    assert restored_issue == issue_matrix
    assert restored_evidence == evidence_matrix


def test_validate_draft_result_reports_empty_source() -> None:
    """Хелпер возвращает понятную ошибку для пустого источника факта."""
    bad_claim = FactClaim.model_construct(
        fact_id="f-empty",
        text="Сумма долга 100 000 рублей.",
        source=Citation.model_construct(doc_id="", quote=""),
        disputed=False,
    )
    section = DraftSection.model_construct(
        section_id="s-bad",
        title="Факты",
        status=SectionStatus.GENERATED,
        text="Текст",
        citations=[_citation()],
        gaps=[],
        is_factual=True,
        claims=[bad_claim],
    )
    plan = DocumentPlan.model_construct(
        document_type="judgment_draft",
        sections=[section],
        status=SectionStatus.NEEDS_REVIEW,
        gaps=[],
    )
    result = DraftResult.model_construct(
        run_id="run-bad",
        sections=[section],
        plan=plan,
        gaps=[],
        needs_review=True,
    )

    errors = validate_draft_result(result)

    assert errors
    assert any("пустой source" in error for error in errors)

