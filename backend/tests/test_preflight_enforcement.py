"""Тесты связки draft-preflight с генератором: блокировка секций шаблона."""

from __future__ import annotations

import pytest

from app.agents.draft_agent import generate_draft
from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.answer_contract.draft_preflight import (
    DraftDecision,
    DraftPreflightReport,
    draft_preflight,
    template_blockers,
)
from app.llm.mock import MockLLMProvider

CASE_ID = "case-77"


def _item(
    *,
    category: str = "claims",
    text: str = "Истец передал товар, ответчик не оплатил.",
    source_document: str = "claim.txt",
) -> EvidenceItem:
    return EvidenceItem(
        category=category,
        text=text,
        source_document=source_document,
        source_type="claim",
        page=1,
    )


def _pack(*, amounts: list[str] | None = None) -> EvidencePack:
    return EvidencePack(
        case_number="2-77/2026",
        documents={"claim.txt": "Истец передал товар, ответчик не оплатил."},
        items=[
            _item(category="claims"),
            _item(category="evidence", text="Накладная подтверждает передачу."),
        ],
        amounts=amounts or [],
        dates=["01.02.2026"],
    )


def test_template_blockers_maps_operative_to_template_key() -> None:
    """Сумма не подтверждена → блокируется ключ operative шаблона."""
    report = draft_preflight(_pack(), case_id=CASE_ID)

    assert report.decision is DraftDecision.READY_WITH_GAPS
    blocked = template_blockers(report)

    assert "operative" in blocked
    assert "сумм" in blocked["operative"].lower()


def test_template_blockers_empty_for_ready_report() -> None:
    """Готовый отчёт не блокирует ни одного раздела шаблона."""
    report = draft_preflight(_pack(amounts=["120 000 руб."]), case_id=CASE_ID)

    assert report.decision is DraftDecision.READY
    assert template_blockers(report) == {}


def test_template_blockers_maps_facts_to_established() -> None:
    """Нет фактического контекста → блокируется established, не operative."""
    pack = EvidencePack(
        case_number="2-78/2026",
        documents={"act.txt": "Накладная подтверждает передачу."},
        items=[_item(category="evidence", text="Накладная подтверждает передачу.")],
        amounts=["120 000 руб."],
        dates=["01.02.2026"],
    )

    blocked = template_blockers(draft_preflight(pack, case_id=CASE_ID))

    assert "established" in blocked
    assert "operative" not in blocked


@pytest.mark.asyncio
async def test_generate_draft_skips_blocked_section_without_model_call() -> None:
    """Заблокированный раздел не уходит в модель и сохраняет причину."""
    template = {
        "name": "civil_judgment",
        "sections": [
            {"key": "motivating", "name": "МОТИВИРОВОЧНАЯ ЧАСТЬ"},
            {"key": "operative", "name": "РЕШИЛ"},
        ],
    }
    reason = "Секция «legal» заблокирована: нет норм"

    result = await generate_draft(
        _pack(amounts=["120 000 руб."]),
        template,
        provider=MockLLMProvider(),
        blocked_sections={"motivating": reason},
    )

    motivating = next(section for section in result.sections if section.key == "motivating")
    assert motivating.text == ""
    assert motivating.needs_review is True
    assert motivating.error == reason
    assert motivating.generation_status == "PREFLIGHT_BLOCKED"
    # Резолютивная часть не заблокирована и собирается правилами.
    assert any(section.key == "operative" for section in result.sections)


def test_preflight_report_can_be_serialized_for_audit() -> None:
    """Причина блокировки сериализуется вместе с отчётом."""
    report = draft_preflight(_pack(), case_id=CASE_ID)

    restored = DraftPreflightReport.model_validate_json(report.model_dump_json())

    assert restored.blocked_sections == report.blocked_sections
    assert template_blockers(restored) == template_blockers(report)
