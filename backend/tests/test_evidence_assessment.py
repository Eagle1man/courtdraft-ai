r"""Оценка доказательств по ст. 67 ГПК РФ (п. 5 разбора).

Рецензент: нет оценки относимости, допустимости, достоверности и
достаточности в совокупности; заключение эксперта принимается без
оценки наравне с другими доказательствами (ч. 3 ст. 86 ГПК РФ).
Проверяется две честные вещи: таблица критериев в проекте и вопросы
наружу — позиция стороны как доказательство и эксперт без оценки.
"""

from app.agents.draft_agent import SectionDraft
from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.verification.engine import IssueType, Severity, verify_draft
from app.verification.evidence_assessment import (
    assessment_of,
    check_evidence_assessment,
)


def _pack(*texts: str) -> EvidencePack:
    pack = EvidencePack(case_number="T-0002")
    for index, text in enumerate(texts, start=1):
        pack.items.append(
            EvidenceItem(
                category="claim" if index == 1 else "objections",
                text=text,
                source_document=f"{index:02d}_doc.txt",
                source_type="OTHER",
                order=index,
            )
        )
    return pack


def _draft(text: str):
    draft_stub = type("D", (), {})()
    draft_stub.sections = [
        SectionDraft(
            key="findings", name="Мотивировочная часть", text=text, is_mock=False
        )
    ]
    return draft_stub


class TestAssessmentTable:
    def test_criteria_marked_by_roots(self) -> None:
        rows = assessment_of(
            "Доказательства относимы, допустимы и достоверны; "
            "совокупности доказательств достаточно."
        )
        assert all(row.covered for row in rows)

    def test_unmentioned_criterion_stays_uncovered(self) -> None:
        rows = assessment_of("Доказательства достоверны.")
        by_name = {row.criterion: row.covered for row in rows}
        assert by_name["достоверность"] is True
        assert by_name["относимость"] is False
        assert by_name["допустимость"] is False
        assert by_name["достаточность в совокупности"] is False

    def test_empty_draft_all_uncovered(self) -> None:
        assert not any(row.covered for row in assessment_of(""))


class TestPleadingAsEvidence:
    def test_claim_as_evidence_flagged(self) -> None:
        found = check_evidence_assessment(
            "Обстоятельства дела подтверждаются исковым заявлением.", []
        )
        assert [f.kind for f in found] == ["pleading_as_evidence"]

    def test_backward_order_flagged(self) -> None:
        found = check_evidence_assessment(
            "Заключение договора подтверждается исковым заявлением истца.", []
        )
        assert [f.kind for f in found] == ["pleading_as_evidence"]

    def test_response_as_evidence_flagged(self) -> None:
        found = check_evidence_assessment(
            "Ответчик ссылается на то, что отзыв подтверждает оплату.", []
        )
        assert [f.kind for f in found] == ["pleading_as_evidence"]

    def test_requirement_with_calculation_not_flagged(self) -> None:
        # Подтверждается расчёт, а не заявление: верная фраза.
        found = check_evidence_assessment(
            "Расчёт требований искового заявления подтверждается "
            "бухгалтерской справкой.",
            [],
        )
        assert found == []

    def test_party_explanations_not_flagged(self) -> None:
        # Объяснения сторон — доказательство по ч. 1 ст. 55 ГПК РФ.
        found = check_evidence_assessment(
            "Объяснения представителя подтверждают обстоятельства дела.", []
        )
        assert found == []

    def test_court_acceptance_not_flagged(self) -> None:
        # Дальняя ссылка в том же предложении — заявление ничего не
        # подтверждает, оно просто принято к производству. Вопрос
        # «доказательства не оцениваются» здесь возможен и по ст. 67,
        # но к позиции стороны отношения он не имеет.
        found = check_evidence_assessment(
            "Обстоятельства установлены судом по представленным "
            "доказательствам, исковое заявление принято к производству.",
            [],
        )
        assert not [f for f in found if f.kind == "pleading_as_evidence"]


class TestAssessmentQuestions:
    def test_evidence_without_assessment_question(self) -> None:
        found = check_evidence_assessment(
            "Выводы опираются на доказательства по делу.", []
        )
        assert [f.kind for f in found] == ["not_assessed"]

    def test_assessed_draft_no_question(self) -> None:
        found = check_evidence_assessment(
            "Представленные доказательства относимы, допустимы и достоверны.", []
        )
        assert found == []

    def test_expert_without_assessment_question(self) -> None:
        found = check_evidence_assessment(
            "По заключению эксперта размер долга составляет 150 000 руб.",
            ["В деле заключение судебной экспертизы по количеству товара."],
        )
        assert [f.kind for f in found] == ["expert_unassessed"]

    def test_expert_in_materials_draft_silent(self) -> None:
        found = check_evidence_assessment(
            "Проект опирается на договор и накладные.",
            ["В деле заключение судебной экспертизы."],
        )
        assert found == []

    def test_assessed_expert_no_question(self) -> None:
        found = check_evidence_assessment(
            "Достоверность заключения эксперта проверена наравне с "
            "другими доказательствами.",
            ["В деле заключение эксперта."],
        )
        assert found == []


class TestEngineIntegration:
    def test_pleading_flagged_high(self) -> None:
        report = verify_draft(
            _draft("Обстоятельства подтверждаются исковым заявлением."),
            _pack("Истец просит взыскать долг."),
        )
        flagged = [i for i in report.issues if i.type is IssueType.PLEADING_AS_EVIDENCE]
        assert flagged
        assert flagged[0].severity is Severity.HIGH

    def test_unassessed_evidence_question(self) -> None:
        report = verify_draft(
            _draft("Выводы опираются на доказательства по делу."),
            _pack("Истец просит взыскать долг по договору."),
        )
        flagged = [
            i for i in report.issues if i.type is IssueType.EVIDENCE_NOT_ASSESSED
        ]
        assert flagged
        assert flagged[0].severity is Severity.MEDIUM

    def test_assessment_table_in_report(self) -> None:
        report = verify_draft(
            _draft("Доказательства допустимы и достоверны."),
            _pack("Истец просит взыскать долг."),
        )
        by_name = {row.criterion: row.covered for row in report.assessment}
        assert by_name["допустимость"] is True
        assert by_name["достоверность"] is True
        assert by_name["относимость"] is False
        payload = report.to_dict()
        assert payload["evidence_assessment"] == [
            c.to_dict() for c in report.assessment
        ]

    def test_expert_unassessed_question(self) -> None:
        report = verify_draft(
            _draft("Размер долга определён заключением эксперта."),
            _pack("Истец просит взыскать долг.", "Назначена судебная экспертиза."),
        )
        flagged = [i for i in report.issues if i.type is IssueType.EXPERT_UNASSESSED]
        assert flagged
        assert flagged[0].severity is Severity.MEDIUM

    def test_mock_section_not_flagged_for_assessment(self) -> None:
        # Заглушка не содержит ни доказательств, ни критериев —
        # замечание о неоценке ей не положено.
        report = verify_draft(
            _draft("Раздел не сформирован: модель не вызвана."),
            _pack("Истец просит взыскать долг."),
        )
        assert not [
            i for i in report.issues if i.type is IssueType.EVIDENCE_NOT_ASSESSED
        ]


class TestEstablishedSectionEvidenceAssessment:
    """Оценка доказательств в секции УСТАНОВЛЕНО (ст. 67 ГПК РФ)."""

    def _pack_with_sources(self) -> EvidencePack:
        pack = EvidencePack(case_number="A-01")
        pack.items.append(
            EvidenceItem(
                category="claims",
                text="Истец просил взыскать долг 100 000 руб. Не получено оплаты по 01.02.2024.",
                source_document="isk.pdf",
                source_type="CLAIM",
                order=1,
            )
        )
        pack.items.append(
            EvidenceItem(
                category="evidence",
                text="Договор займа от 01.02.2024 подтверждает передачу денежных средств истцу.",
                source_document="dogovor.pdf",
                source_type="CONTRACT",
                order=2,
            )
        )
        pack.items.append(
            EvidenceItem(
                category="protocol",
                text="В судебном заседании стороны дали пояснения: истец поддержал исковые требования.",
                source_document="protokol.pdf",
                source_type="PROTOCOL",
                order=3,
            )
        )
        return pack

    def test_rules_built_established_has_sources_and_assessment(self) -> None:
        from app.agents.draft_agent import _build_established_section

        section = _build_established_section(
            {"key": "established", "name": "Установлено"}, self._pack_with_sources()
        )

        assert "isk.pdf" in section.text or "isk" in section.text.lower()
        assert "dogovor.pdf" in section.text or "dogovor" in section.text.lower()
        # Проверка по ст. 67: есть критерии относимость/допустимость/достоверность/достаточность
        lower = section.text.lower()
        assert "относим" in lower
        assert "допустим" in lower
        assert "достоверн" in lower
        assert "совокупн" in lower
        # Отсылок на личную убеждённость без опоры на нормы
        assert check_evidence_assessment(section.text, []) == []

    def test_rules_built_established_no_sources_honest_marker(self) -> None:
        from app.agents.draft_agent import _build_established_section

        empty = EvidencePack(case_number="A-02")
        section = _build_established_section(
            {"key": "established", "name": "Установлено"}, empty
        )

        assert section.needs_review is True
        # Явный маркер, что оценка по доказательствам не выполнена
        assert "не проведена оценка" in section.text.lower() or "оценка доказательств" in section.text.lower()
        # Для пустого пакета оценивать нечего, поэтому должен быть маркер (не валидная оценка)
        findings = check_evidence_assessment(section.text, [])
        assert [f.kind for f in findings] == ["not_assessed"]

    def test_rules_built_established_does_not_invent_evidence(self) -> None:
        from app.agents.draft_agent import _build_established_section

        pack = self._pack_with_sources()
        section = _build_established_section(
            {"key": "established", "name": "Установлено"}, pack
        )

        # Сгенерированный текст не должен содержать ссылки на несуществующие доказательства
        assert "свидетель" not in section.text.lower()
        assert "экспертиз" not in section.text.lower()
        assert "расписка" not in section.text.lower()
        for cited in section.citations:
            assert cited in {"isk.pdf", "dogovor.pdf", "protokol.pdf"}

    def test_section_without_assessment_triggers_check(self) -> None:
        # Простой текст без оценки -> проверка фиксирует (не пропускает)
        findings = check_evidence_assessment(
            "Суд принимает доказательства, представленные стороной.", []
        )
        assert [f.kind for f in findings] == ["not_assessed"]

    def test_established_prompt_contains_assessment_requirement(self) -> None:
        from app.agents.draft_agent import build_section_prompt

        pack = self._pack_with_sources()
        prompt, _citations = build_section_prompt(
            {"key": "established", "name": "Установлено", "purpose": "установленные факты"},
            pack,
        )
        lower = prompt.lower()
        assert "относим" in lower
        assert "допустим" in lower
        assert "достоверн" in lower
        assert "совокупн" in lower
        assert "ст. 67" in lower or "67 гпк" in lower
        assert "объяснен" in lower or "укажи" in lower
        assert "не придумывай доказательства" in lower

    def test_established_prompt_not_injected_for_other_sections(self) -> None:
        from app.agents.draft_agent import build_section_prompt

        pack = self._pack_with_sources()
        prompt, _ = build_section_prompt(
            {"key": "motivating", "name": "Мотивировочная", "purpose": "мотивировка"},
            pack,
        )
        # Блок требований оценки доказательств для established не должен просачиваться
        assert "оцени доказательства" not in prompt.lower()

    def test_engine_still_flags_established_text_without_criteria(self) -> None:
        # Контракт: проверка по умолчанию в группе A и подключена к верификации, это не заглушка
        draft_stub = type("D", (), {})()
        draft_stub.sections = [
            SectionDraft(
                key="established",
                name="Установлено",
                text="Суд принимает доказательства о задолженности, подтверждённые истцом.",
                is_mock=False,
            )
        ]
        report = verify_draft(draft_stub, self._pack_with_sources())
        flagged = [i for i in report.issues if i.type is IssueType.EVIDENCE_NOT_ASSESSED]
        assert flagged
        assert flagged[0].severity is Severity.MEDIUM

    def test_engine_passes_established_text_with_assessment(self) -> None:
        draft_stub = type("D", (), {})()
        draft_stub.sections = [
            SectionDraft(
                key="established",
                name="Установлено",
                text=(
                    "Суд принимает следующие доказательства: иск, договор. "
                    "Доказательства относятся к делу, получены законно, "
                    "достоверны, и в совокупности достаточны."
                ),
                is_mock=False,
            )
        ]
        report = verify_draft(draft_stub, self._pack_with_sources())
        assert not [i for i in report.issues if i.type is IssueType.EVIDENCE_NOT_ASSESSED]

    def test_mock_generation_established_contains_sources(self) -> None:
        # rules/детерминированный путь (используется как fallback и для RULES route)
        # должен отдавать оценку по нормам.
        from app.agents.draft_agent import _build_established_section

        section = _build_established_section(
            {"key": "established", "name": "Установлено"}, self._pack_with_sources()
        )
        lower = section.text.lower()
        assert "isk" in lower
        assert "dogovor" in lower
        # Должна присутствовать
        assert "относим" in lower
        assert check_evidence_assessment(section.text, []) == []

    def test_criteria_all_four_present_in_rules_text(self) -> None:
        from app.agents.draft_agent import _build_established_section

        section = _build_established_section(
            {"key": "established", "name": "Установлено"}, self._pack_with_sources()
        )
        rows = assessment_of(section.text)
        by_name = {row.criterion: row.covered for row in rows}
        assert by_name["относимость"] is True
        assert by_name["допустимость"] is True
        assert by_name["достоверность"] is True
        assert by_name["достаточность в совокупности"] is True
