"""Тесты маппинга template_blockers и его краевых случаев."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.answer_contract.draft_preflight import (
    PREFLIGHT_TO_TEMPLATE_KEYS,
    DraftDecision,
    DraftPreflightReport,
    draft_preflight,
    template_blockers,
)

CASE_ID = "case-template-blockers"
FACT_TEXT = "Истец передал ответчику товар по накладной."
EVIDENCE_TEXT = "Накладная подтверждает передачу товара."


def _item(
    *,
    category: str = "claims",
    text: str = FACT_TEXT,
    source_document: str = "claim.txt",
) -> EvidenceItem:
    return EvidenceItem(
        category=category,
        text=text,
        source_document=source_document,
        source_type="claim",
        page=1,
    )


def _pack(
    *,
    amounts: list[str] | None = None,
    dates: list[str] | None = None,
    items: list[EvidenceItem] | None = None,
) -> EvidencePack:
    return EvidencePack(
        case_number="2-100/2026",
        documents={"claim.txt": FACT_TEXT, "act.txt": EVIDENCE_TEXT},
        items=items
        if items is not None
        else [
            _item(category="claims", text=FACT_TEXT),
            _item(category="evidence", text=EVIDENCE_TEXT, source_document="act.txt"),
        ],
        amounts=["120 000 руб."] if amounts is None else amounts,
        dates=["01.02.2026"] if dates is None else dates,
    )


def _template_keys() -> set[str]:
    """Ключи секций из реальных шаблонов; при отсутствии файлов — skip."""
    templates_dir = Path(__file__).resolve().parents[2] / "data" / "templates"
    json_files = sorted(templates_dir.glob("*.json"))
    if not json_files:
        pytest.skip(f"Шаблоны не найдены в {templates_dir}")

    keys: set[str] = set()
    for path in json_files:
        data = json.loads(path.read_text(encoding="utf-8"))
        for section in data.get("sections", []):
            key = section.get("key")
            if isinstance(key, str):
                keys.add(key)
    if not keys:
        pytest.skip(f"В шаблонах {templates_dir} не найдено ни одного ключа секции")
    return keys


def test_all_mapping_keys_exist_in_at_least_one_template() -> None:
    """Все ключи маппинга ведут только в существующие ключи шаблонов."""
    template_keys = _template_keys()
    mapped_keys = {key for keys in PREFLIGHT_TO_TEMPLATE_KEYS.values() for key in keys}

    assert mapped_keys
    unknown = mapped_keys - template_keys
    assert not unknown, f"Ключи маппинга отсутствуют в шаблонах: {sorted(unknown)}"


def test_operative_blocked_only_for_amount_not_for_missing_date() -> None:
    """operative блокируется при отсутствии суммы, но не при отсутствии даты."""
    no_amount = draft_preflight(_pack(amounts=[]), case_id=CASE_ID)
    no_date = draft_preflight(_pack(dates=[]), case_id=CASE_ID)

    assert "operative" in template_blockers(no_amount)
    assert "operative" not in template_blockers(no_date)


def test_facts_and_evidence_map_to_expected_template_keys() -> None:
    """facts -> established, evidence -> established, legal -> motivating."""
    assert PREFLIGHT_TO_TEMPLATE_KEYS["facts"] == ("established",)
    assert PREFLIGHT_TO_TEMPLATE_KEYS["evidence"] == ("established",)
    assert PREFLIGHT_TO_TEMPLATE_KEYS["legal"] == ("motivating",)


def test_facts_and_evidence_blocked_merge_into_single_established_reason() -> None:
    """Две причины для established объединяются без потери."""
    pack = EvidencePack(
        case_number="2-100/2026",
        documents={"empty.txt": ""},
        items=[],
    )
    # Пустой pack даёт BLOCKED целиком; для точечной проверки используем ручной отчёт.
    assert pack.items == []

    report = DraftPreflightReport(
        decision=DraftDecision.READY_WITH_GAPS,
        hard_blockers=[],
        section_blockers=[
            "Секция «facts» заблокирована: отсутствуют цитаты/контекст фактических обстоятельств",
            "Секция «evidence» заблокирована: отсутствуют цитаты/контекст по доказательствам",
        ],
        warnings=[],
        available_sections=["intro", "description", "legal", "operative"],
        blocked_sections=["facts", "evidence"],
        review_required=True,
        case_id=CASE_ID,
    )

    blocked = template_blockers(report)

    assert list(blocked.keys()) == ["established"]
    reason = blocked["established"]
    assert "facts" in reason
    assert "evidence" in reason


def test_empty_report_returns_empty_mapping() -> None:
    """Пустой отчёт без заблокированных секций не даёт блокировок."""
    report = DraftPreflightReport(
        decision=DraftDecision.READY,
        hard_blockers=[],
        section_blockers=[],
        warnings=[],
        available_sections=["intro", "description", "facts", "evidence", "legal", "operative"],
        blocked_sections=[],
        review_required=False,
        case_id=CASE_ID,
    )

    assert template_blockers(report) == {}


def test_unknown_blocked_section_is_ignored_without_garbage_keys() -> None:
    """Неизвестная секция не падает и не создаёт мусорных ключей шаблона."""
    report = DraftPreflightReport(
        decision=DraftDecision.READY_WITH_GAPS,
        hard_blockers=[],
        section_blockers=["Секция «unknown» заблокирована: тест"],
        warnings=[],
        available_sections=["intro"],
        blocked_sections=["unknown_section"],
        review_required=True,
        case_id=CASE_ID,
    )

    blocked = template_blockers(report)

    assert blocked == {}
    assert "unknown_section" not in blocked


def test_reason_fallback_uses_section_name_when_section_blockers_empty() -> None:
    """При пустом section_blockers используется fallback с именем секции."""
    report = DraftPreflightReport(
        decision=DraftDecision.READY_WITH_GAPS,
        hard_blockers=[],
        section_blockers=[],
        warnings=[],
        available_sections=["intro", "description", "evidence", "legal", "operative"],
        blocked_sections=["facts"],
        review_required=True,
        case_id=CASE_ID,
    )

    blocked = template_blockers(report)

    assert blocked["established"] == "Раздел «facts» заблокирован preflight"


def test_intro_and_description_map_to_template_keys() -> None:
    """intro/description маппятся в introductory/descriptive при ручной блокировке."""
    report = DraftPreflightReport(
        decision=DraftDecision.READY_WITH_GAPS,
        hard_blockers=[],
        section_blockers=["Причина для вводной", "Причина для описательной"],
        warnings=[],
        available_sections=["facts", "evidence", "legal", "operative"],
        blocked_sections=["intro", "description"],
        review_required=True,
        case_id=CASE_ID,
    )

    blocked = template_blockers(report)

    assert "introductory" in blocked
    assert "descriptive" in blocked
    assert "Причина для вводной" in blocked["introductory"]
    assert "Причина для описательной" in blocked["descriptive"]


def test_serialization_round_trip_preserves_template_blockers() -> None:
    """Сериализация/десериализация отчёта не меняет template_blockers."""
    report = draft_preflight(_pack(amounts=[]), case_id=CASE_ID, run_id="run-99")

    restored = DraftPreflightReport.model_validate_json(report.model_dump_json())

    assert template_blockers(restored) == template_blockers(report)


def test_blocked_empty_pack_does_not_crash_template_blockers() -> None:
    """Для BLOCKED (пустой pack) функция не падает; полнота не требуется."""
    report = draft_preflight(EvidencePack(), case_id=CASE_ID)

    assert report.decision is DraftDecision.BLOCKED
    blocked = template_blockers(report)

    assert isinstance(blocked, dict)
    # Причины не должны быть пустыми строками.
    assert all(isinstance(reason, str) and reason.strip() for reason in blocked.values())
    # Известные секции маппятся в известные ключи шаблонов.
    allowed = {key for keys in PREFLIGHT_TO_TEMPLATE_KEYS.values() for key in keys}
    assert set(blocked).issubset(allowed)


def test_operative_blocked_on_amount_conflict_signal() -> None:
    """Противоречие сумм блокирует operative (расчётный раздел)."""
    pack = _pack(amounts=["100 000 руб.", "250 000 руб."])
    report = draft_preflight(pack, case_id=CASE_ID, amount_conflicts=True)

    blocked = template_blockers(report)

    assert report.decision is DraftDecision.READY_WITH_GAPS
    assert "operative" in blocked
    assert "противореч" in blocked["operative"].lower()
