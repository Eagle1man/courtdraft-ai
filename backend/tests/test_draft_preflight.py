"""Тесты для DRAFT_PREFLIGHT — готовность проекта судебного решения."""

from __future__ import annotations

import pytest

from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.answer_contract.draft_preflight import (
    DraftDecision,
    DraftGenerationBlocked,
    DraftPreflightReport,
    assert_draft_can_generate,
    draft_preflight,
)

CASE_ID = "case-42"

FACT_TEXT = "Истец передал ответчику товар по накладной."
EVIDENCE_TEXT = "Накладная подтверждает передачу товара."


def _item(
    *,
    category: str = "claims",
    text: str = FACT_TEXT,
    source_document: str = "claim.txt",
    amounts: list[str] | None = None,
) -> EvidenceItem:
    return EvidenceItem(
        category=category,
        text=text,
        source_document=source_document,
        source_type="claim",
        page=1,
        amounts=amounts or [],
    )


def _ready_pack() -> EvidencePack:
    """Пакет с полным набором данных для генерации проекта."""
    return EvidencePack(
        case_number="2-100/2026",
        documents={"claim.txt": FACT_TEXT, "act.txt": EVIDENCE_TEXT},
        items=[
            _item(category="claims", text=FACT_TEXT),
            _item(category="evidence", text=EVIDENCE_TEXT, source_document="act.txt"),
        ],
        amounts=["120 000 руб."],
        dates=["01.02.2026"],
    )


class TestDraftPreflightReady:
    def test_all_data_present_ready(self) -> None:
        """Есть материалы и все факты → READY, проверка человеком не требуется."""
        report = draft_preflight(_ready_pack(), case_id=CASE_ID)

        assert report.decision is DraftDecision.READY
        assert report.review_required is False
        assert report.hard_blockers == []
        assert report.section_blockers == []
        assert report.blocked_sections == []
        assert report.case_id == CASE_ID
        assert report.task_type == "DRAFT_DECISION"
        assert "facts" in report.available_sections
        assert "operative" in report.available_sections


class TestDraftPreflightGaps:
    def test_missing_date_ready_with_gaps_not_blocked(self) -> None:
        """Нет отдельной даты → READY_WITH_GAPS, документ целиком не заблокирован."""
        pack = EvidencePack(
            case_number="2-100/2026",
            documents={"claim.txt": FACT_TEXT},
            items=[
                _item(category="claims", text=FACT_TEXT),
                _item(category="evidence", text=EVIDENCE_TEXT),
            ],
            amounts=["120 000 руб."],
            dates=[],
        )

        report = draft_preflight(pack, case_id=CASE_ID)

        assert report.decision is DraftDecision.READY_WITH_GAPS
        assert report.review_required is True
        assert report.hard_blockers == []
        assert report.blocked_sections == []
        assert any("дата" in warning.lower() for warning in report.warnings)
        # Генерация не блокируется.
        assert_draft_can_generate(report)

    def test_missing_amount_blocks_calculation_section_only(self) -> None:
        """Нет суммы → READY_WITH_GAPS, расчётный раздел заблокирован, остальные доступны."""
        pack = EvidencePack(
            case_number="2-100/2026",
            documents={"claim.txt": FACT_TEXT},
            items=[
                _item(category="claims", text=FACT_TEXT),
                _item(category="evidence", text=EVIDENCE_TEXT),
            ],
            amounts=[],
            dates=["01.02.2026"],
        )

        report = draft_preflight(pack, case_id=CASE_ID)

        assert report.decision is DraftDecision.READY_WITH_GAPS
        assert report.review_required is True
        assert report.hard_blockers == []
        assert "operative" in report.blocked_sections
        assert any("operative" in blocker.lower() for blocker in report.section_blockers)
        # Остальные секции доступны.
        assert "intro" in report.available_sections
        assert "facts" in report.available_sections
        assert "evidence" in report.available_sections
        assert "legal" in report.available_sections
        # Сумму не выдумываем и документ не блокируем целиком.
        assert_draft_can_generate(report)

    def test_conflicting_amounts_no_choice_and_section_blocked(self) -> None:
        """Противоречащие суммы → сумма не выбирается, расчётный раздел заблокирован."""
        pack = EvidencePack(
            case_number="2-100/2026",
            documents={"claim.txt": FACT_TEXT},
            items=[
                _item(category="claims", text=FACT_TEXT),
                _item(category="evidence", text=EVIDENCE_TEXT),
            ],
            amounts=["100 000 руб.", "250 000 руб."],
            dates=["01.02.2026"],
        )

        report = draft_preflight(pack, case_id=CASE_ID, amount_conflicts=True)

        assert report.decision is DraftDecision.READY_WITH_GAPS
        assert report.review_required is True
        assert "operative" in report.blocked_sections
        assert any(
            "противореч" in blocker.lower() or "противореч" in warning.lower()
            for blocker in report.section_blockers
            for warning in [*report.warnings, blocker]
        )
        # Явный сигнал, что сумма не выбрана автоматически.
        assert any("не выбран" in warning.lower() for warning in report.warnings)
        assert_draft_can_generate(report)

    def test_different_amounts_are_not_conflict_by_default(self) -> None:
        """Долг и пошлина — разные суммы, а не противоречие: секция доступна."""
        pack = EvidencePack(
            case_number="2-100/2026",
            documents={"claim.txt": FACT_TEXT},
            items=[
                _item(category="claims", text=FACT_TEXT),
                _item(category="evidence", text=EVIDENCE_TEXT),
            ],
            amounts=["100 000 руб.", "3 000 руб."],
            dates=["01.02.2026"],
        )

        report = draft_preflight(pack, case_id=CASE_ID)

        assert "operative" not in report.blocked_sections
        assert not any("противореч" in warning.lower() for warning in report.warnings)
        assert_draft_can_generate(report)

    def test_empty_factual_context_blocks_facts_section_only(self) -> None:
        """Нет фактических цитат/контекста → секция facts заблокирована, не весь документ."""
        pack = EvidencePack(
            case_number="2-100/2026",
            documents={"act.txt": EVIDENCE_TEXT},
            items=[
                # Есть только доказательство, но нет фактического контекста.
                _item(category="evidence", text=EVIDENCE_TEXT, source_document="act.txt"),
            ],
            amounts=["120 000 руб."],
            dates=["01.02.2026"],
        )

        report = draft_preflight(pack, case_id=CASE_ID)

        assert report.decision is DraftDecision.READY_WITH_GAPS
        assert "facts" in report.blocked_sections
        assert "evidence" in report.available_sections
        assert "operative" in report.available_sections
        assert report.hard_blockers == []
        assert_draft_can_generate(report)


class TestDraftPreflightBlocked:
    def test_empty_pack_blocked_with_reason(self) -> None:
        """Пустой pack (items=[]) → BLOCKED с конкретной причиной."""
        report = draft_preflight(EvidencePack(), case_id=CASE_ID)

        assert report.decision is DraftDecision.BLOCKED
        assert report.review_required is True
        assert report.hard_blockers
        assert any("материал" in reason.lower() for reason in report.hard_blockers)
        assert report.available_sections == []
        # Все обязательные секции помечены как заблокированные.
        assert "facts" in report.blocked_sections
        assert "operative" in report.blocked_sections

    def test_every_blocked_has_nonempty_reason(self) -> None:
        """Каждый BLOCKED имеет непустую причину."""
        report = draft_preflight(EvidencePack(items=[]), case_id=CASE_ID)

        assert report.decision is DraftDecision.BLOCKED
        assert report.hard_blockers
        assert all(isinstance(reason, str) and reason.strip() for reason in report.hard_blockers)


class TestDraftPreflightAssert:
    def test_assert_blocked_raises(self) -> None:
        """BLOCKED → assert выбрасывает исключение с отчётом."""
        report = draft_preflight(EvidencePack(), case_id=CASE_ID)

        with pytest.raises(DraftGenerationBlocked) as exc_info:
            assert_draft_can_generate(report)

        assert exc_info.value.report is report
        assert exc_info.value.report.decision is DraftDecision.BLOCKED

    def test_assert_ready_with_gaps_does_not_raise(self) -> None:
        """READY_WITH_GAPS → assert не выбрасывает исключение."""
        pack = EvidencePack(
            case_number="2-100/2026",
            documents={"claim.txt": FACT_TEXT},
            items=[
                _item(category="claims", text=FACT_TEXT),
                _item(category="evidence", text=EVIDENCE_TEXT),
            ],
            amounts=[],
            dates=["01.02.2026"],
        )
        report = draft_preflight(pack, case_id=CASE_ID)

        assert report.decision is DraftDecision.READY_WITH_GAPS
        assert_draft_can_generate(report)


class TestDraftPreflightSerialization:
    def test_json_round_trip(self) -> None:
        """Отчёт сериализуется в JSON и восстанавливается обратно."""
        report = draft_preflight(_ready_pack(), case_id=CASE_ID, run_id="run-7")

        payload = report.model_dump_json()
        restored = DraftPreflightReport.model_validate_json(payload)

        assert restored == report
        assert restored.task_type == "DRAFT_DECISION"
        assert restored.decision is DraftDecision.READY
        assert restored.run_id == "run-7"


class TestDraftPreflightFalseBlockRegression:
    def test_answer_preflight_blocks_but_draft_preflight_allows(self) -> None:
        """Регрессия: ANSWER_PREFLIGHT блокирует дело без сумм/дат, DRAFT — нет.

        Это и есть причина 0%: продукт не должен останавливать подготовку
        проекта из-за отсутствия отдельной суммы или даты.
        """
        from app.answer_contract.validation import (
            GenerationStoppedError,
            assert_can_generate,
            preflight,
        )

        pack = EvidencePack(
            case_number="2-100/2026",
            documents={"claim.txt": FACT_TEXT, "act.txt": EVIDENCE_TEXT},
            items=[
                _item(category="claims", text=FACT_TEXT),
                _item(category="evidence", text=EVIDENCE_TEXT, source_document="act.txt"),
            ],
            amounts=[],
            dates=[],
        )

        with pytest.raises(GenerationStoppedError):
            assert_can_generate(preflight(pack, case_id=CASE_ID))

        report = draft_preflight(pack, case_id=CASE_ID)
        assert report.decision is DraftDecision.READY_WITH_GAPS
        assert_draft_can_generate(report)  # не бросает

