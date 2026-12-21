"""Интеграционный сценарий оркестратора: pack -> plan -> assemble -> validate -> audit.

Тест связывает реальные модули без LLM/сети. Все данные синтетические и
обезличенные (без ПДн).
"""

from __future__ import annotations

from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.draft_orchestrator.cross_section import (
    ConsistencyCode,
    SectionText,
    validate_document,
)
from app.draft_orchestrator.document_audit import DocumentAuditRequest, audit_document
from app.draft_orchestrator.repair import RepairStatus, repair_section
from app.draft_orchestrator.section_plan import (
    DEFAULT_JUDGMENT_SECTIONS,
    SectionRunStatus,
    apply_section_status,
    assemble_document,
    build_section_input_pack,
    plan_sections,
)
from app.verification.source_integrity import (
    SourceIntegrityStatus,
    SourceRef,
    check_source_integrity,
)


def _make_pack() -> EvidencePack:
    """Синтетический EvidencePack с минимальным набором фактов."""
    pack = EvidencePack(
        case_number="A-00/0000",
        court_name="Суд округа N",
        category="гражданское",
    )
    pack.items = [
        EvidenceItem(
            category="claims",
            text="Истец просит взыскать задолженность 10 000 руб.",
            source_document="claim.txt",
            source_type="CLAIM",
            page=1,
            chunk_anchor="c1",
            amounts=["10000"],
            order=1,
        ),
        EvidenceItem(
            category="objections",
            text="Ответчик просит отказать в удовлетворении требований.",
            source_document="response.txt",
            source_type="RESPONSE",
            page=1,
            chunk_anchor="r1",
            order=2,
        ),
        EvidenceItem(
            category="established_facts",
            text="Стороны заключили договор поставки от 10.01.2024.",
            source_document="contract.txt",
            source_type="CONTRACT",
            page=2,
            chunk_anchor="k1",
            order=3,
        ),
        EvidenceItem(
            category="evidence",
            text="Акт приёмки подтверждает передачу товара на сумму 10 000 руб.",
            source_document="act.txt",
            source_type="OTHER",
            page=3,
            chunk_anchor="a1",
            amounts=["10000"],
            order=4,
        ),
        EvidenceItem(
            category="legal_position",
            text="Нормы об обязательствах предусматривают оплату принятого товара.",
            source_document="claim.txt",
            source_type="CLAIM",
            page=4,
            chunk_anchor="c2",
            order=5,
        ),
    ]
    # Нет противоречий/gaps, чтобы сценарий был "чистым".
    pack.gaps = ["Нет данных: судебная практика"]
    return pack


def _section_texts_coherent() -> dict[str, str]:
    """Готовые тексты разделов, согласованные между собой (сумма/дата совпадают)."""
    common = "по договору от 10.01.2024 на сумму 10 000 руб."
    return {
        "intro": (
            "Суд округа N рассмотрел дело A-00/0000 10.01.2024. "
            f"Спор возник {common} Стороны извещены надлежащим образом."
        ),
        "description": (
            "Истец просит взыскать задолженность 10 000 руб. "
            "Ответчик просит отказать в удовлетворении требований, "
            f"ссылаясь на обстоятельства {common}"
        ),
        "facts": (
            "Установлено, что стороны заключили договор от 10.01.2024. "
            f"Товар передан по акту {common} Оплата не произведена."
        ),
        "evidence": (
            "Исследованы договор и акт приёмки. "
            f"Доказательства подтверждают поставку {common} "
            "Доводы стороны ответчика опровергаются материалами."
        ),
        "legal": (
            "Оценивая доказательства, суд исходит из обязанности оплатить товар. "
            f"Требование о взыскании 10 000 руб. подтверждено документами {common} "
            "Оснований для отказа не установлено."
        ),
        "operative": (
            "Взыскать со Стороны Б в пользу Стороны А задолженность 10 000 руб. "
            "Решение от 10.01.2024 может быть обжаловано в установленный срок."
        ),
    }


def _as_section_texts(plan, texts: dict[str, str]) -> list[SectionText]:
    """Преобразовать план+тексты в SectionText для cross-section валидатора."""
    result: list[SectionText] = []
    for section in sorted(plan, key=lambda s: s.order):
        result.append(
            SectionText(
                key=section.section_id,
                title=section.title,
                text=texts.get(section.section_id, ""),
                status=section.status.value,
            )
        )
    return result


def test_full_deterministic_flow_builds_coherent_document() -> None:
    """Полный сценарий: pack -> input_pack/plan -> assemble -> cross-section OK."""
    pack = _make_pack()
    input_pack = build_section_input_pack(pack, case_id="case-a-00")
    plan = plan_sections("judgment")
    texts = _section_texts_coherent()

    # Проверяем, что input_pack реально собрал данные из EvidencePack.
    assert input_pack.case_id == "case-a-00"
    assert any("10 000 руб" in claim for claim in input_pack.claims)
    assert any(item["source_document"] == "act.txt" for item in input_pack.evidence)
    assert input_pack.contradictions == []  # gap без маркера противоречия не попадает

    # Сборка документа.
    document = assemble_document(plan, texts)
    assert "[РАЗДЕЛ НЕ СФОРМИРОВАН" not in document
    # Порядок разделов сохранён.
    positions = [document.index(texts[sid]) for sid in DEFAULT_JUDGMENT_SECTIONS]
    assert positions == sorted(positions)

    # Cross-section проверка по собранным секциям.
    report = validate_document(
        _as_section_texts(plan, texts),
        expected_order=DEFAULT_JUDGMENT_SECTIONS,
    )
    assert report.complete is True
    assert report.review_required is False
    assert report.blocking_count == 0
    assert report.issues == []
    assert report.checked_sections == DEFAULT_JUDGMENT_SECTIONS


def test_missing_section_produces_marker_and_blocking_issue() -> None:
    """Отсутствующий раздел: marker в сборке и blocking в cross-section."""
    plan = plan_sections("judgment")
    texts = _section_texts_coherent()
    del texts["evidence"]  # раздел не сгенерирован

    document = assemble_document(plan, texts)
    assert "[РАЗДЕЛ НЕ СФОРМИРОВАН: evidence]" in document

    report = validate_document(
        _as_section_texts(plan, texts),
        expected_order=DEFAULT_JUDGMENT_SECTIONS,
    )
    codes = {issue.code for issue in report.issues}
    # Раздел присутствует в списке, но пустой -> EMPTY_SECTION.
    assert ConsistencyCode.EMPTY_SECTION in codes
    empty = next(i for i in report.issues if i.code == ConsistencyCode.EMPTY_SECTION)
    assert "evidence" in empty.sections
    assert empty.blocking is True
    assert report.complete is False
    assert report.review_required is True

    # А если секция вообще отсутствует в списке — MISSING_SECTION.
    missing_report = validate_document(
        [s for s in _as_section_texts(plan, texts) if s.key != "legal"],
        expected_order=DEFAULT_JUDGMENT_SECTIONS,
    )
    missing_codes = {issue.code for issue in missing_report.issues}
    assert ConsistencyCode.MISSING_SECTION in missing_codes
    assert missing_report.complete is False


async def test_repair_section_fixes_short_text_in_one_attempt() -> None:
    """repair_section чинит короткий текст за 1 попытку и фиксирует статус FIXED."""
    calls: list[int] = []

    async def regenerate(_text: str, issues: list[object], attempt: int) -> str:
        calls.append(attempt)
        assert attempt == 1
        assert issues  # есть проблемы для ремонта
        return (
            "Суд установил, что стороны заключили договор поставки. "
            "Товар передан покупателю, что подтверждается актом приёмки. "
            "Оплата в срок не произведена, задолженность составляет 10 000 руб. "
            "Доказательства оплаты ответчиком не представлены."
        )

    outcome = await repair_section("facts", "коротко", regenerate=regenerate)

    assert outcome.status is RepairStatus.FIXED
    assert outcome.attempts == 1
    assert calls == [1]
    assert "договор поставки" in outcome.text
    assert outcome.unsolved == []
    assert outcome.history


async def test_repair_section_without_regenerate_reports_unavailable() -> None:
    """Без regenerate проблемы сохраняются и статус REPAIR_UNAVAILABLE."""
    outcome = await repair_section("facts", "коротко", regenerate=None)

    assert outcome.status is RepairStatus.REPAIR_UNAVAILABLE
    assert outcome.attempts == 0
    assert outcome.text == "коротко"
    assert len(outcome.unsolved) >= 1
    codes = {issue.code for issue in outcome.unsolved}
    assert "EMPTY_OR_TOO_SHORT" in codes
    assert outcome.history


def test_apply_section_status_updates_only_target_and_assembly_reflects_it() -> None:
    """apply_section_status меняет только указанный раздел; сборка отражает состояние."""
    plan = plan_sections("judgment")
    apply_section_status(plan, "evidence", SectionRunStatus.BLOCKED)
    apply_section_status(plan, "intro", SectionRunStatus.GENERATED)

    statuses = {s.section_id: s.status for s in plan}
    assert statuses["evidence"] == SectionRunStatus.BLOCKED
    assert statuses["intro"] == SectionRunStatus.GENERATED
    # Остальные не тронуты.
    for sid in ("description", "facts", "legal", "operative"):
        assert statuses[sid] == SectionRunStatus.PENDING

    texts = _section_texts_coherent()
    # Даже при статусе BLOCKED assemble_document берет текст, если он есть.
    document = assemble_document(plan, texts)
    assert "Исследованы договор и акт приёмки." in document
    # Если текста нет, появится маркер независимо от статуса.
    texts_without_evidence = dict(texts)
    del texts_without_evidence["evidence"]
    doc2 = assemble_document(plan, texts_without_evidence)
    assert "[РАЗДЕЛ НЕ СФОРМИРОВАН: evidence]" in doc2
    # Соседние разделы на месте.
    assert "Суд округа N рассмотрел дело A-00/0000" in doc2
    assert "Взыскать со Стороны Б" in doc2


def test_source_integrity_on_assembled_section_quote() -> None:
    """Цитата из собранного раздела проверяется source_integrity по словарю источников."""
    plan = plan_sections("judgment")
    texts = _section_texts_coherent()
    document = assemble_document(plan, texts)

    # Источник содержит текст, совпадающий с фрагментом из секции facts.
    source_text = (
        "Материалы дела: стороны заключили договор от 10.01.2024. "
        "Товар передан по акту по договору от 10.01.2024 на сумму 10 000 руб. "
        "Оплата не произведена."
    )
    sources = {"act.txt": source_text}

    quote = "Товар передан по акту по договору от 10.01.2024 на сумму 10 000 руб."
    assert quote in document  # цитата реально взята из собранного документа

    ok = check_source_integrity(SourceRef(document="act.txt", quote=quote), sources)
    assert ok.status is SourceIntegrityStatus.VALID
    assert ok.document == "act.txt"

    # Несуществующий документ.
    not_found = check_source_integrity(
        SourceRef(document="missing.txt", quote=quote), sources
    )
    assert not_found.status is SourceIntegrityStatus.DOCUMENT_NOT_FOUND

    # Цитата не найдена в существующем документе.
    bad_quote = check_source_integrity(
        SourceRef(document="act.txt", quote="несуществующая фраза 999"),
        sources,
    )
    assert bad_quote.status is SourceIntegrityStatus.QUOTE_NOT_FOUND


def test_document_audit_on_coherent_document_reports_ok() -> None:
    """audit_document на собранном согласованном документе: review_required=False."""
    plan = plan_sections("judgment")
    texts = _section_texts_coherent()
    sections = _as_section_texts(plan, texts)
    sources = {
        "act.txt": (
            "Акт приёмки подтверждает передачу товара на сумму 10 000 руб. "
            "Договор от 10.01.2024 исполнен в части поставки."
        )
    }
    citations = [
        SourceRef(
            document="act.txt",
            quote="Акт приёмки подтверждает передачу товара на сумму 10 000 руб.",
        )
    ]

    report = audit_document(
        DocumentAuditRequest(
            sections=sections,
            sources=sources,
            citations=citations,
            claims=[],
            expected_order=DEFAULT_JUDGMENT_SECTIONS,
        )
    )

    assert report.cross_section.blocking_count == 0
    assert report.source_integrity_checked == 1
    assert report.source_integrity_valid == 1
    assert report.review_required is False
    assert report.blocking_reasons == []
