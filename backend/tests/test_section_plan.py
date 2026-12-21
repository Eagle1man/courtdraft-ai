"""Тесты построителя Section Input Pack и плана разделов."""

from __future__ import annotations

import pytest

from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.draft_orchestrator.section_plan import (
    DEFAULT_JUDGMENT_SECTIONS,
    SectionInputPack,
    SectionRunStatus,
    apply_section_status,
    assemble_document,
    build_section_input_pack,
    document_readiness,
    plan_sections,
)


def _pack_with_items() -> EvidencePack:
    """Собрать EvidencePack с ручными элементами для тестов."""
    pack = EvidencePack(
        case_number="А-1/2026",
        court_name="Арбитражный суд",
        category="арбитраж",
    )
    pack.items = [
        EvidenceItem(
            category="claims",
            text="Истец просит взыскать долг 100 000 руб.",
            source_document="isk.pdf",
            source_type="CLAIM",
            page=1,
            chunk_anchor="d1",
            amounts=["100000"],
            order=1,
        ),
        EvidenceItem(
            category="objections",
            text="Ответчик просит отказать в иске.",
            source_document="otzyv.pdf",
            source_type="RESPONSE",
            page=2,
            chunk_anchor="d2",
            order=2,
        ),
        EvidenceItem(
            category="evidence",
            text="Договор поставки от 01.01.2025.",
            source_document="dogovor.pdf",
            source_type="CONTRACT",
            page=3,
            chunk_anchor="d3",
            amounts=["100000"],
            order=3,
        ),
        EvidenceItem(
            category="established_facts",
            text="Стороны подписали акт приёмки.",
            source_document="akt.pdf",
            source_type="OTHER",
            page=4,
            chunk_anchor="d4",
            order=4,
        ),
        EvidenceItem(
            category="protocol_findings",
            text="Представитель ответчика возражений по акту не заявил.",
            source_document="protocol.pdf",
            source_type="PROTOCOL",
            page=5,
            chunk_anchor="d5",
            order=5,
        ),
    ]
    pack.gaps = ["Нет данных: судебная практика", "Противоречие: даты поставки расходятся"]
    return pack


def test_plan_sections_order() -> None:
    """План решения содержит разделы в порядке §8.2."""
    plan = plan_sections("judgment")

    assert [section.section_id for section in plan] == DEFAULT_JUDGMENT_SECTIONS
    assert [section.order for section in plan] == [1, 2, 3, 4, 5, 6]
    assert all(section.status == SectionRunStatus.PENDING for section in plan)
    assert plan[0].title == "Вводная часть"
    assert plan[-1].title == "Резолютивная часть"


def test_build_section_input_pack_from_evidence_pack() -> None:
    """Пакет собирается из EvidencePack без выдуманных данных."""
    pack = _pack_with_items()

    section_pack = build_section_input_pack(pack, case_id="case-1", document_type="judgment")

    assert section_pack.case_id == "case-1"
    assert section_pack.document_type == "judgment"
    assert section_pack.claims == ["Истец просит взыскать долг 100 000 руб."]
    assert section_pack.objections == ["Ответчик просит отказать в иске."]
    assert len(section_pack.evidence) == 1
    assert section_pack.evidence[0]["source_document"] == "dogovor.pdf"
    assert section_pack.evidence[0]["page"] == "3"
    # Факты берутся из остальных категорий (established_facts, protocol_findings...).
    fact_texts = [fact["text"] for fact in section_pack.facts]
    assert "Стороны подписали акт приёмки." in fact_texts
    assert "Представитель ответчика возражений по акту не заявил." in fact_texts
    # Требования/возражения/доказательства не дублируются в facts.
    assert "Истец просит взыскать долг 100 000 руб." not in fact_texts
    # Противоречия берутся только из явных пометок gaps.
    assert section_pack.contradictions == ["Противоречие: даты поставки расходятся"]
    assert section_pack.required_elements == [
        "вводная часть",
        "описательная часть",
        "установленные факты",
        "оценка доказательств",
        "правовое обоснование",
        "резолютивная часть",
    ]


def test_build_section_input_pack_empty_pack() -> None:
    """Пустой EvidencePack даёт пустые списки и не падает."""
    pack = EvidencePack(case_number="", court_name="", category="")

    section_pack = build_section_input_pack(pack, case_id="case-empty")

    assert section_pack.claims == []
    assert section_pack.objections == []
    assert section_pack.facts == []
    assert section_pack.contradictions == []
    assert section_pack.evidence == []
    assert section_pack.legal_sources == []
    assert section_pack.constraints == []
    assert section_pack.required_elements != []


def test_to_prompt_context_is_deterministic_and_complete() -> None:
    """Текстовый контекст детерминирован и включает все поля."""
    section_pack = SectionInputPack(
        document_type="judgment",
        case_id="case-42",
        claims=["Взыскать 100 руб."],
        objections=["Отказать."],
        facts=[{"text": "Факт 1", "source_document": "a.pdf"}],
        contradictions=["Противоречие по дате."],
        evidence=[{"text": "Договор", "source_document": "b.pdf", "page": "2"}],
        legal_sources=["ст. 309 ГК РФ"],
        constraints=["Не выдумывать факты."],
        required_elements=["вводная часть"],
    )

    first = section_pack.to_prompt_context()
    second = section_pack.to_prompt_context()

    assert first == second
    for expected in [
        "Тип документа: judgment",
        "Идентификатор дела: case-42",
        "Взыскать 100 руб.",
        "Отказать.",
        "text=Факт 1",
        "source_document=a.pdf",
        "Противоречие по дате.",
        "page=2",
        "source_document=b.pdf",
        "ст. 309 ГК РФ",
        "Не выдумывать факты.",
        "вводная часть",
    ]:
        assert expected in first


def test_to_prompt_context_empty_lists_are_explicit() -> None:
    """Пустые коллекции отображаются явно, без молчаливого пропуска."""
    section_pack = SectionInputPack(document_type="judgment", case_id="case-0")

    text = section_pack.to_prompt_context()

    assert text.count("- (нет данных)") == 8


def test_apply_section_status_updates_only_one() -> None:
    """Обновление статуса затрагивает только указанный раздел."""
    plan = plan_sections("judgment")

    apply_section_status(plan, "facts", SectionRunStatus.GENERATED)

    statuses = {section.section_id: section.status for section in plan}
    assert statuses["facts"] == SectionRunStatus.GENERATED
    assert statuses["intro"] == SectionRunStatus.PENDING
    assert statuses["description"] == SectionRunStatus.PENDING
    assert statuses["evidence"] == SectionRunStatus.PENDING
    assert statuses["legal"] == SectionRunStatus.PENDING
    assert statuses["operative"] == SectionRunStatus.PENDING


def test_apply_section_status_unknown_id_raises() -> None:
    """Неизвестный идентификатор раздела приводит к ValueError."""
    plan = plan_sections("judgment")

    with pytest.raises(ValueError, match="Неизвестный раздел плана: missing"):
        apply_section_status(plan, "missing", SectionRunStatus.BLOCKED)

    assert all(section.status == SectionRunStatus.PENDING for section in plan)


def test_assemble_document_preserves_order_and_inserts_marker() -> None:
    """Сборка сохраняет порядок и ставит маркер для отсутствующих разделов."""
    plan = plan_sections("judgment")
    texts = {
        "intro": "Вводная часть текста.",
        "facts": "Факты по делу.",
        "operative": "Решил: иск удовлетворить.",
    }

    result = assemble_document(plan, texts)

    assert result.index("Вводная часть текста.") < result.index("Факты по делу.")
    assert result.index("Факты по делу.") < result.index("Решил: иск удовлетворить.")
    assert "[РАЗДЕЛ НЕ СФОРМИРОВАН: description]" in result
    assert "[РАЗДЕЛ НЕ СФОРМИРОВАН: evidence]" in result
    assert "[РАЗДЕЛ НЕ СФОРМИРОВАН: legal]" in result


def test_assemble_document_keeps_ready_sections_when_one_blocked() -> None:
    """Готовые разделы не теряются, если другой раздел заблокирован."""
    plan = plan_sections("judgment")
    apply_section_status(plan, "evidence", SectionRunStatus.BLOCKED)
    apply_section_status(plan, "intro", SectionRunStatus.GENERATED)
    apply_section_status(plan, "facts", SectionRunStatus.GENERATED)
    texts = {
        "intro": "Готовая вводная.",
        "facts": "Готовые факты.",
        # evidence отсутствует по тексту
        "operative": "Готовая резолютивная.",
    }

    result = assemble_document(plan, texts)

    assert "Готовая вводная." in result
    assert "Готовые факты." in result
    assert "Готовая резолютивная." in result
    assert "[РАЗДЕЛ НЕ СФОРМИРОВАН: evidence]" in result
    # Статус BLOCKED у другого раздела не удаляет готовые.
    assert "Готовая вводная." in result
    assert "Готовые факты." in result
    assert "Готовая резолютивная." in result


def test_document_readiness_counts_statuses() -> None:
    """Счётчики по статусам отражают фактическое состояние плана."""
    plan = plan_sections("judgment")
    apply_section_status(plan, "intro", SectionRunStatus.GENERATED)
    apply_section_status(plan, "description", SectionRunStatus.GENERATED)
    apply_section_status(plan, "facts", SectionRunStatus.REVIEW_REQUIRED)
    apply_section_status(plan, "evidence", SectionRunStatus.BLOCKED)

    counts = document_readiness(plan)

    assert counts["PENDING"] == 2
    assert counts["GENERATED"] == 2
    assert counts["REVIEW_REQUIRED"] == 1
    assert counts["BLOCKED"] == 1
    assert counts["RUNNING"] == 0
    assert counts["PARTIAL"] == 0
    assert counts["GENERATION_ERROR"] == 0
    assert counts["OUTPUT_TRUNCATED"] == 0
    assert sum(counts.values()) == len(plan)


def test_section_input_pack_json_round_trip() -> None:
    """SectionInputPack сериализуется и восстанавливается без потерь."""
    pack = _pack_with_items()
    original = build_section_input_pack(
        pack,
        case_id="case-77",
        document_type="judgment",
        requirements=["Взыскать неустойку."],
        objections=["Срок давности пропущен."],
        legal_sources=["ст. 330 ГК РФ"],
    )

    payload = original.model_dump_json()
    restored = SectionInputPack.model_validate_json(payload)

    assert restored == original
    assert restored.model_dump() == original.model_dump()
    assert restored.to_prompt_context() == original.to_prompt_context()


def test_plan_sections_unknown_document_type_returns_empty() -> None:
    """Неизвестный тип документа не порождает выдуманную структуру."""
    assert plan_sections("unknown") == []
