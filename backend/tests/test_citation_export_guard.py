"""Пробел сценария 16: несуществующая цитата должна ловиться verification/export gate.

draft_preflight не проверяет ссылки цитат на документы (см. scenario 16),
поэтому итоговый контур обязан поймать ссылку на несуществующий источник:
verification помечает проблему, а финальный экспорт блокируется.

Данные в тесте синтетические.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.agents.draft_agent import DraftResult, SectionDraft
from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.services.export_gate import ExportBlockedError, assert_export_allowed
from app.verification.engine import IssueType, Severity, VerificationStatus, verify_draft
from app.verification.recheck import recheck_version


def _pack() -> EvidencePack:
    """Синтетический минимальный пакет с одним известным документом."""
    pack = EvidencePack(
        case_number="SYNTH-001",
        court_name="Синтетический суд",
        category="гражданское дело",
        participants=["Истец (синтетическое лицо)", "Ответчик (синтетическое лицо)"],
        amounts=["100000"],
        dates=["01.01.2026"],
        documents={"claim.txt": "Синтетический текст искового заявления. Сумма 100000 руб."},
    )
    pack.items = [
        EvidenceItem(
            category="legal_position",
            text="Синтетическая позиция по делу, сумма 100000 руб.",
            source_document="claim.txt",
            source_type="CLAIM",
            amounts=["100000"],
        ),
        EvidenceItem(
            category="case_metadata",
            text="Синтетическая карточка дела 100000 руб.",
            source_document="claim.txt",
            source_type="CLAIM",
            amounts=["100000"],
        ),
    ]
    return pack


def _draft_with_citation(citation: str, *, section_key: str = "motivating") -> DraftResult:
    """Синтетический проект: раздел с одной ссылкой-цитатой на документ."""
    return DraftResult(
        case_number="SYNTH-001",
        sections=[
            SectionDraft(
                key=section_key,
                name="Мотивировочная часть",
                text="Суд учитывает сумму 100000 руб. на основании представленных материалов.",
                is_mock=False,
                citations=[citation],
            )
        ],
    )


def test_nonexistent_citation_marks_review_and_missing_source() -> None:
    """Несуществующий источник (document_id/имя файла) в цитате: verification ловит и требует проверки."""
    report = verify_draft(_draft_with_citation("nonexistent_doc.pdf"), _pack())

    missing = [i for i in report.issues if i.type is IssueType.MISSING_SOURCE]
    assert missing, "ожидалась проблема MISSING_SOURCE для несуществующей цитаты"
    assert any("nonexistent_doc.pdf" in i.text for i in missing)
    assert all(i.severity is Severity.HIGH for i in missing)
    # Итоговый контур не должен считать это PASS: нужна проверка специалистом.
    assert report.status is VerificationStatus.REVIEW_REQUIRED
    assert report.needs_review is True


def test_nonexistent_citation_blocks_final_export_contour() -> None:
    """Несуществующая цитата в итоговом контуре: финальный экспорт запрещён."""
    report = verify_draft(_draft_with_citation("ghost_source.pdf"), _pack())
    high_issues = sum(
        1 for i in report.issues if i.severity in {Severity.HIGH, Severity.CRITICAL}
    )

    assert report.status is not VerificationStatus.PASS
    assert high_issues > 0

    with pytest.raises(ExportBlockedError) as exc:
        assert_export_allowed(
            p0_count=0,
            is_stale=False,
            mode="final",
            verification_status=report.status.value,
            high_issues=high_issues,
            open_claims=report.unsupported_claims,
            draft_status="ACCEPTED",
        )

    joined = " ".join(exc.value.reasons)
    assert "не допущен" in joined.lower() or "HIGH" in joined or "Проверка" in joined


def test_recheck_version_catches_nonexistent_citation_in_saved_citations() -> None:
    """Контур сохранённой версии (recheck): несуществующая цитата не проходит."""
    version: Any = SimpleNamespace(
        text="Суд учитывает сумму 100000 руб. на основании представленных материалов.",
        citations=[
            {
                "key": "motivating",
                "name": "Мотивировочная часть",
                "text": "Суд учитывает сумму 100000 руб. на основании представленных материалов.",
                "citations": ["missing_evidence.pdf"],
                "is_mock": False,
                "needs_review": False,
            }
        ],
    )

    report = recheck_version(version, _pack())

    missing = [i for i in report.issues if i.type is IssueType.MISSING_SOURCE]
    assert missing
    assert any("missing_evidence.pdf" in i.text for i in missing)
    assert report.status is VerificationStatus.REVIEW_REQUIRED


def test_existing_citation_source_not_flagged_as_missing() -> None:
    """Существующий источник цитаты: verification не помечает его как missing/dangling."""
    report = verify_draft(_draft_with_citation("claim.txt"), _pack())

    missing_for_existing = [
        i
        for i in report.issues
        if i.type in {IssueType.MISSING_SOURCE, IssueType.CITATION_DANGLING}
        and "claim.txt" in i.text
    ]
    assert missing_for_existing == []

    # При чистых условиях финального контура gate не блокирует (контрольный случай).
    assert_export_allowed(
        p0_count=0,
        is_stale=False,
        mode="final",
        verification_status="PASS",
        high_issues=0,
        open_claims=0,
        gaps_blocked=False,
        draft_status="ACCEPTED",
    )
