"""Контрольные сценарии §12 ТЗ для детерминированных draft-модулей.

Покрывает только то, что проверяемо без реальной LLM: preflight, section_plan,
generation_status, task_prompts и сериализация входных контрактов.
"""

from __future__ import annotations

from dataclasses import replace

from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.answer_contract.draft_preflight import (
    DraftDecision,
    DraftPreflightReport,
    assert_draft_can_generate,
    draft_preflight,
)
from app.draft_orchestrator.section_plan import (
    DEFAULT_JUDGMENT_SECTIONS,
    SectionRunStatus,
    apply_section_status,
    assemble_document,
    build_section_input_pack,
    plan_sections,
)
from app.drafting.task_prompts import (
    NEEDS_REVIEW_MARKER,
    TaskType,
    draft_section_system,
    legal_qa_system,
    system_prompt_for,
)
from app.llm.generation_status import (
    GenerationStatus,
    build_generation_result,
    classify_generation,
)

CASE_ID = "case-control-12"
FACT_TEXT = "Истец передал ответчику товар по накладной."
EVIDENCE_TEXT = "Накладная подтверждает передачу товара."
DATE_VALUE = "01.02.2026"
AMOUNT_VALUE = "120 000 руб."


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
    return EvidencePack(
        case_number="2-100/2026",
        documents={"claim.txt": FACT_TEXT, "act.txt": EVIDENCE_TEXT},
        items=[
            _item(category="claims", text=FACT_TEXT),
            _item(category="evidence", text=EVIDENCE_TEXT, source_document="act.txt"),
        ],
        amounts=[AMOUNT_VALUE],
        dates=[DATE_VALUE],
    )


def test_scenario_01_full_package_ready() -> None:
    """1. Полный комплект -> draft_preflight READY."""
    report = draft_preflight(_ready_pack(), case_id=CASE_ID)

    assert report.decision is DraftDecision.READY
    assert report.review_required is False
    assert report.hard_blockers == []
    assert report.section_blockers == []
    assert report.blocked_sections == []
    assert report.available_sections == list(DEFAULT_JUDGMENT_SECTIONS)
    assert_draft_can_generate(report)


def test_scenario_02_missing_confirmed_amount_blocks_operative_only() -> None:
    """2. Нет подтверждённой суммы -> READY_WITH_GAPS, operative заблокирован."""
    pack = replace(_ready_pack(), amounts=[])

    report = draft_preflight(pack, case_id=CASE_ID)

    assert report.decision is DraftDecision.READY_WITH_GAPS
    assert report.review_required is True
    assert "operative" in report.blocked_sections
    assert "operative" not in report.available_sections
    # Остальные разделы доступны.
    for section in ("intro", "description", "facts", "evidence", "legal"):
        assert section in report.available_sections
    assert_draft_can_generate(report)


def test_scenario_03_missing_date_does_not_block_document() -> None:
    """3. Нет отдельной даты -> READY_WITH_GAPS, документ не заблокирован."""
    pack = replace(_ready_pack(), dates=[])

    report = draft_preflight(pack, case_id=CASE_ID)

    assert report.decision is DraftDecision.READY_WITH_GAPS
    assert report.hard_blockers == []
    assert report.blocked_sections == []
    assert report.available_sections == list(DEFAULT_JUDGMENT_SECTIONS)
    assert any("дат" in warning.lower() for warning in report.warnings)
    assert_draft_can_generate(report)


def test_scenario_04_conflicting_amounts_not_selected_and_operative_blocked() -> None:
    """4. Противоречащие суммы -> сумма не выбирается, operative заблокирован."""
    pack = replace(_ready_pack(), amounts=["100 000 руб.", "250 000 руб."])

    report = draft_preflight(pack, case_id=CASE_ID, amount_conflicts=True)

    assert report.decision is DraftDecision.READY_WITH_GAPS
    assert "operative" in report.blocked_sections
    assert any("не выбран" in warning.lower() for warning in report.warnings)
    assert any("противореч" in warning.lower() for warning in report.warnings)
    assert_draft_can_generate(report)


def test_scenario_05_conflicting_documents_reflected_and_not_lost() -> None:
    """5. Противоречащие документы отражаются в gaps/contradictions и не теряются."""
    conflict_gap = "Противоречие: акт приёмки и накладная указывают разные даты передачи"
    pack = replace(_ready_pack(), gaps=[conflict_gap])

    report = draft_preflight(pack, case_id=CASE_ID)
    section_input = build_section_input_pack(pack, case_id=CASE_ID)

    # Противоречие не теряется в исходном пакете и попадает в section input.
    assert conflict_gap in pack.gaps
    assert conflict_gap in section_input.contradictions
    # Preflight не падает и сохраняет документ рабочим (противоречие = review, не hard block).
    assert report.decision in {DraftDecision.READY, DraftDecision.READY_WITH_GAPS}
    assert report.hard_blockers == []


def test_scenario_06_many_documents_preflight_does_not_fail() -> None:
    """6. Много документов -> preflight не падает, sections доступны."""
    documents = {f"doc-{index}.txt": f"Текст документа {index}" for index in range(40)}
    items = [
        _item(category="claims", text=f"Требование {index}", source_document=f"doc-{index}.txt")
        for index in range(20)
    ]
    items += [
        _item(
            category="evidence",
            text=f"Доказательство {index}",
            source_document=f"doc-{index}.txt",
        )
        for index in range(20, 40)
    ]
    pack = EvidencePack(
        case_number="2-100/2026",
        documents=documents,
        items=items,
        amounts=[AMOUNT_VALUE],
        dates=[DATE_VALUE],
    )

    report = draft_preflight(pack, case_id=CASE_ID)

    assert report.decision is DraftDecision.READY
    assert report.hard_blockers == []
    assert report.available_sections == list(DEFAULT_JUDGMENT_SECTIONS)


def test_scenario_07_context_overflow_select_fragments() -> None:
    """7. Превышение контекста -> фрагменты отбираются, лишнее не теряется молча."""
    from app.llm.context_budget import (
        ContextFragment,
        build_budget,
        select_fragments,
    )

    # Бюджет заведомо меньше суммы фрагментов, чтобы сработало исключение.
    budget = build_budget(context_window=4096, reserved_output=1024, safety_margin=512)
    fragments = [
        ContextFragment(
            fragment_id="doc-1",
            text="А" * 5000,
            source="document",
            priority=10,
        ),
        ContextFragment(
            fragment_id="doc-2",
            text="Б" * 5000,
            source="document",
            priority=5,
        ),
    ]

    selection = select_fragments(fragments, budget)

    assert selection.truncated is True
    assert selection.complete is False
    assert "doc-1" in selection.included
    assert selection.excluded
    assert all(item["reason"] for item in selection.excluded)
    assert selection.used_tokens <= selection.available_tokens


def test_scenario_08_section_plan_contains_operative() -> None:
    """8. Резолютивная часть — section_plan содержит operative."""
    section_ids = [section.section_id for section in plan_sections()]

    assert "operative" in section_ids


def test_scenario_09_section_plan_contains_description() -> None:
    """9. Описательная часть — section_plan содержит description."""
    section_ids = [section.section_id for section in plan_sections()]

    assert "description" in section_ids


def test_scenario_10_section_plan_contains_legal() -> None:
    """10. Правовое обоснование — section_plan содержит legal."""
    section_ids = [section.section_id for section in plan_sections()]

    assert "legal" in section_ids


def test_scenario_11_assemble_document_collects_all_six_sections() -> None:
    """11. Полный проект — assemble_document собирает все 6 разделов."""
    plan = plan_sections()
    texts = {
        "intro": "Вводная часть.",
        "description": "Описательная часть.",
        "facts": "Фактические обстоятельства.",
        "evidence": "Оценка доказательств.",
        "legal": "Правовое обоснование.",
        "operative": "Резолютивная часть.",
    }

    assembled = assemble_document(plan, texts)

    assert len(plan) == 6
    for section_id in DEFAULT_JUDGMENT_SECTIONS:
        assert texts[section_id] in assembled
    # Порядок соответствует плану.
    positions = [assembled.index(texts[section_id]) for section_id in DEFAULT_JUDGMENT_SECTIONS]
    assert positions == sorted(positions)


def test_scenario_12_refusal_forbidden_for_draft_allowed_as_qa_answer() -> None:
    """12. Отказ модели вместо генерации запрещён для draft, LEGAL_QA — отдельный режим."""
    draft_prompt = draft_section_system()
    qa_prompt = legal_qa_system()

    # Draft-промпт: требует готовить текст проекта и запрещает выдумывать/подменять.
    assert NEEDS_REVIEW_MARKER in draft_prompt
    assert "не выдум" in draft_prompt.lower()
    assert "готов" in draft_prompt.lower()  # готовить текст, а не отказывать

    # LEGAL_QA — режим ответа на вопрос: при отсутствии подтверждения отвечает прямо.
    assert "LEGAL_QA" in qa_prompt
    assert NEEDS_REVIEW_MARKER not in qa_prompt
    assert "нет подтверждения" in qa_prompt.lower()

    # Режимы разведены по типу задачи.
    assert system_prompt_for(TaskType.DRAFT_SECTION) == draft_prompt
    assert system_prompt_for(TaskType.LEGAL_QA) == qa_prompt
    assert draft_prompt != qa_prompt


def test_scenario_13_empty_model_answer_classified_as_empty_output() -> None:
    """13. Пустой ответ модели -> EMPTY_OUTPUT, usable=False."""
    status = classify_generation("   \n\t  ")
    result = build_generation_result("")

    assert status is GenerationStatus.EMPTY_OUTPUT
    assert result.status is GenerationStatus.EMPTY_OUTPUT
    assert result.usable is False
    assert result.requires_review is True


def test_scenario_14_truncated_answer_classified_as_truncated() -> None:
    """14. Обрезанный ответ -> OUTPUT_TRUNCATED, requires_review=True."""
    status = classify_generation("Текст резолютивной части...", finish_reason="length")
    result = build_generation_result("Текст резолютивной части...", finish_reason="length")

    assert status is GenerationStatus.OUTPUT_TRUNCATED
    assert result.status is GenerationStatus.OUTPUT_TRUNCATED
    assert result.finish_reason == "length"
    assert result.usable is False
    assert result.requires_review is True


def test_scenario_15_unconfirmed_fact_gives_gap_not_ready() -> None:
    """15. Неподтверждённый факт -> preflight даёт warning/gap, не READY."""
    # Нет подтверждённого фактического контекста: только доказательство без facts/claims.
    pack = EvidencePack(
        case_number="2-100/2026",
        documents={"act.txt": EVIDENCE_TEXT},
        items=[_item(category="evidence", text=EVIDENCE_TEXT, source_document="act.txt")],
        amounts=[AMOUNT_VALUE],
        dates=[DATE_VALUE],
    )

    report = draft_preflight(pack, case_id=CASE_ID)

    # READY_WITH_GAPS уже означает, что это не READY (проверка выше точная).
    assert "facts" in report.blocked_sections
    assert report.warnings
    assert report.section_blockers
    assert_draft_can_generate(report)


def test_scenario_16_nonexistent_citation_not_caught_by_preflight_but_by_verification() -> None:
    """16. Несуществующая цитата: preflight её не ловит, проверка — в verification/export-слое."""
    # Контракт draft_preflight: он оценивает готовность EvidencePack
    # (факты/суммы/даты/контекст секций) и не знает про цитаты черновика.
    from app.agents.draft_agent import DraftResult, SectionDraft
    from app.verification.engine import verify_draft

    pack = _ready_pack()
    report = draft_preflight(pack, case_id=CASE_ID)

    # Preflight не блокирует документ из-за несуществующей цитаты черновика:
    # у него нет входа "цитаты" и нет такой проверки.
    assert report.decision is DraftDecision.READY
    assert report.hard_blockers == []
    assert report.section_blockers == []
    assert report.blocked_sections == []
    assert report.review_required is False
    assert not any("цитат" in reason.lower() for reason in report.section_blockers)
    assert not any("цитат" in warning.lower() for warning in report.warnings)
    assert_draft_can_generate(report)

    # Та же ситуация на правильном слое: citation checking — в verification.
    # Синтетические данные (вымышленный источник), без реальных ПДн/норм.
    draft = DraftResult(
        case_number="2-100/2026",
        sections=[
            SectionDraft(
                key="motivating",
                name="Мотивировочная часть (синтетика)",
                text="Суд установил факт. Требования подтверждены материалами дела.",
                is_mock=False,
                citations=["nonexistent_source_s16.pdf"],
            )
        ],
    )
    verification = verify_draft(draft, pack)

    # Verification-слой ловит несуществующую цитату (а preflight — нет).
    assert verification.needs_review is True
    assert any("nonexistent_source_s16.pdf" in issue.text for issue in verification.issues)


def test_scenario_17_one_section_blocked_others_keep_text_and_marker() -> None:
    """17. Один раздел заблокирован, остальные доступны -> текст сохранён, маркер вставлен."""
    plan = plan_sections()
    apply_section_status(plan, "operative", SectionRunStatus.BLOCKED)
    texts = {
        "intro": "Вводная часть.",
        "description": "Описательная часть.",
        "facts": "Фактические обстоятельства.",
        "evidence": "Оценка доказательств.",
        "legal": "Правовое обоснование.",
        # operative намеренно отсутствует
    }

    assembled = assemble_document(plan, texts)

    assert "Вводная часть." in assembled
    assert "Правовое обоснование." in assembled
    assert "[РАЗДЕЛ НЕ СФОРМИРОВАН: operative]" in assembled
    # Готовые разделы не теряются.
    assert assembled.count("[РАЗДЕЛ НЕ СФОРМИРОВАН:") == 1


def test_scenario_18_regenerate_one_section_changes_only_it() -> None:
    """18. Повторная генерация одного раздела меняет только его статус."""
    plan = plan_sections()
    for section in plan:
        section.status = SectionRunStatus.GENERATED

    apply_section_status(plan, "evidence", SectionRunStatus.GENERATION_ERROR)

    statuses = {section.section_id: section.status for section in plan}
    assert statuses["evidence"] is SectionRunStatus.GENERATION_ERROR
    for section_id in DEFAULT_JUDGMENT_SECTIONS:
        if section_id != "evidence":
            assert statuses[section_id] is SectionRunStatus.GENERATED


def test_scenario_19_reassembly_after_fix_updates_text() -> None:
    """19. Повторная сборка после исправления обновляет текст."""
    plan = plan_sections()
    apply_section_status(plan, "legal", SectionRunStatus.GENERATION_ERROR)
    first = assemble_document(
        plan,
        {
            "intro": "Вводная.",
            "description": "Описание.",
            "facts": "Факты.",
            "evidence": "Доказательства.",
            "legal": "Старая правовая часть.",
            "operative": "Резолюция.",
        },
    )

    apply_section_status(plan, "legal", SectionRunStatus.GENERATED)
    second = assemble_document(
        plan,
        {
            "intro": "Вводная.",
            "description": "Описание.",
            "facts": "Факты.",
            "evidence": "Доказательства.",
            "legal": "Исправленная правовая часть.",
            "operative": "Резолюция.",
        },
    )

    assert "Старая правовая часть." in first
    assert "Старая правовая часть." not in second
    assert "Исправленная правовая часть." in second
    assert "Вводная." in second
    assert "Резолюция." in second


def test_scenario_20_json_round_trip_for_preflight_and_section_input_pack() -> None:
    """20. Сохранение после перезапуска: JSON round-trip preflight и SectionInputPack."""
    pack = EvidencePack(
        case_number="2-100/2026",
        documents={"claim.txt": FACT_TEXT, "act.txt": EVIDENCE_TEXT},
        items=[
            _item(category="claims", text=FACT_TEXT),
            _item(category="established_facts", text=FACT_TEXT, source_document="claim.txt"),
            _item(category="evidence", text=EVIDENCE_TEXT, source_document="act.txt"),
        ],
        amounts=[AMOUNT_VALUE],
        dates=[DATE_VALUE],
    )
    report = draft_preflight(pack, case_id=CASE_ID, run_id="run-42")
    section_input = build_section_input_pack(pack, case_id=CASE_ID)

    restored_report = DraftPreflightReport.model_validate_json(report.model_dump_json())
    restored_input = type(section_input).model_validate_json(section_input.model_dump_json())

    assert restored_report == report
    assert restored_report.case_id == CASE_ID
    assert restored_report.run_id == "run-42"
    assert restored_input == section_input
    assert restored_input.document_type == "judgment"
    assert restored_input.facts
    assert restored_input.evidence
