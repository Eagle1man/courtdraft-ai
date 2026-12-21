"""E2E-тест draft-контура на мок-провайдере (без сети/GPU).

Проверяет связку draft_preflight -> template_blockers -> generate_draft
на детерминированном MockLLMProvider и реальном шаблоне civil_judgment.
"""

from __future__ import annotations

from app.agents.draft_agent import generate_draft
from app.agents.evidence_pack import EvidenceItem, EvidencePack, load_template
from app.answer_contract.draft_preflight import (
    DraftDecision,
    draft_preflight,
    template_blockers,
)
from app.llm.mock import MockLLMProvider


def _make_pack(
    *,
    include_amount: bool = True,
    include_factual: bool = True,
    include_evidence: bool = True,
    include_date: bool = True,
) -> EvidencePack:
    """Собирает минимальный EvidencePack с управляемыми пробелами."""
    pack = EvidencePack(
        case_number="2-100/2026",
        court_name="Районный суд г. Примерска",
        category="civil",
        amounts=["150000"] if include_amount else [],
        dates=["01.01.2025"] if include_date else [],
        documents=(
            {"claim.pdf": "Иск о взыскании 150000 руб. Дата 01.01.2025."}
            if include_amount
            else {"claim.pdf": "Иск о взыскании задолженности."}
        ),
    )
    if include_factual:
        pack.items.append(
            EvidenceItem(
                category="claims",
                text="Истец просит взыскать задолженность 150000 руб. по договору займа.",
                source_document="claim.pdf",
                source_type="statement",
                amounts=["150000"] if include_amount else [],
            )
        )
    if include_evidence:
        pack.items.append(
            EvidenceItem(
                category="evidence",
                text="Договор займа от 01.01.2025 подтверждает передачу денежных средств.",
                source_document="contract.pdf",
                source_type="contract",
                amounts=["150000"] if include_amount else [],
            )
        )
    return pack


def _template() -> dict:
    return load_template(name="civil_judgment")


class TestDraftE2EMock:
    async def test_full_pass_ready_and_all_sections_present(self) -> None:
        pack = _make_pack()
        template = _template()

        report = draft_preflight(pack, case_id="case-1", document_kind="judgment")
        assert report.decision == DraftDecision.READY
        assert report.blocked_sections == []

        result = await generate_draft(pack, template, provider=MockLLMProvider())

        template_keys = [section["key"] for section in template["sections"]]
        result_keys = [section.key for section in result.sections]
        assert result_keys == template_keys
        assert result.text.strip()
        # В тексте должны присутствовать заголовки всех секций шаблона.
        # Формат DraftResult.text: "{NAME.upper()}\n\n{text}".
        for section in template["sections"]:
            assert section["name"].upper() in result.text.upper()

    async def test_missing_amount_blocks_operative_only(self) -> None:
        pack = _make_pack(include_amount=False)
        template = _template()

        report = draft_preflight(pack, case_id="case-2", document_kind="judgment")
        assert report.decision == DraftDecision.READY_WITH_GAPS
        blockers = template_blockers(report)
        assert "operative" in blockers
        assert "established" not in blockers
        assert "motivating" not in blockers

        result = await generate_draft(
            pack,
            template,
            provider=MockLLMProvider(),
            blocked_sections=blockers,
        )

        sections = {section.key: section for section in result.sections}
        operative = sections["operative"]
        assert operative.needs_review is True
        assert operative.error
        assert operative.generation_status == "PREFLIGHT_BLOCKED"
        assert operative.text == ""
        # Модель для заблокированной секции не вызывалась.
        assert operative.prompt_tokens == 0
        assert operative.completion_tokens == 0

        # Незаблокированные секции всё равно собраны.
        assert sections["introductory"].text.strip()
        assert sections["descriptive"].text.strip()

    async def test_missing_factual_context_blocks_established_without_invention(self) -> None:
        # Только доказательства + сумма + дата: фактического контекста (claims/objections/
        # established_facts/disputed_facts/protocol_findings) нет.
        pack = _make_pack(include_factual=False, include_evidence=True)
        template = _template()

        report = draft_preflight(pack, case_id="case-3", document_kind="judgment")
        blockers = template_blockers(report)
        assert "established" in blockers
        assert "operative" not in blockers

        result = await generate_draft(
            pack,
            template,
            provider=MockLLMProvider(),
            blocked_sections=blockers,
        )

        established = next(s for s in result.sections if s.key == "established")
        assert established.needs_review is True
        assert established.error
        assert established.generation_status == "PREFLIGHT_BLOCKED"
        # Текста-выдумки нет: секция не сгенерирована.
        assert established.text == ""
        assert "150000" not in established.text

    async def test_text_preserves_template_section_order(self) -> None:
        pack = _make_pack()
        template = _template()

        result = await generate_draft(pack, template, provider=MockLLMProvider())

        # Порядок заголовков в собранном тексте должен совпадать с порядком шаблона.
        # Формат DraftResult.text: "{NAME.upper()}\n\n{text}" по секциям.
        positions: list[int] = []
        upper_text = result.text.upper()
        for section in template["sections"]:
            marker = section["name"].upper()
            pos = upper_text.find(marker)
            assert pos != -1, f"Заголовок секции не найден: {marker}"
            positions.append(pos)

        assert positions == sorted(positions)
        assert len(positions) == len(template["sections"])

    async def test_stats_and_sources_handle_empty_citations(self) -> None:
        pack = _make_pack()
        template = _template()

        result = await generate_draft(pack, template, provider=MockLLMProvider())

        # Инвариант API: stats/sources не падают даже при пустых citations.
        for section in result.sections:
            section.citations = []

        stats = result.stats()
        assert stats["sections"] == len(template["sections"])
        assert stats["citations"] == 0
        assert stats["characters"] == len(result.text)
        assert stats["sections_needing_review"] >= 0
        assert result.sources() == []
        # Текст при этом остаётся собранным.
        assert result.text.strip()

    async def test_repeated_generation_is_structurally_deterministic(self) -> None:
        pack = _make_pack()
        template = _template()

        first = await generate_draft(pack, template, provider=MockLLMProvider())
        second = await generate_draft(pack, template, provider=MockLLMProvider())

        first_keys = [(s.key, s.name) for s in first.sections]
        second_keys = [(s.key, s.name) for s in second.sections]
        assert first_keys == second_keys

        # На моке детерминирован и статус/флаги по секциям.
        first_meta = [
            (s.key, s.is_mock, s.needs_review, s.built_by, s.generation_status, s.error)
            for s in first.sections
        ]
        second_meta = [
            (s.key, s.is_mock, s.needs_review, s.built_by, s.generation_status, s.error)
            for s in second.sections
        ]
        assert first_meta == second_meta
        assert len(first.sections) == len(template["sections"])
