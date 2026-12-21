"""Тест того, что резолютивная часть собирается правилами, а не моделью.

Проверяется не сам модуль сборки (он покрыт в test_operative.py), а
граница между ним и агентом: раздел должен уходить модели в том числе
тогда, когда модель ответила бы иначе. Иначе правило легко сломать
правкой цикла и никто этого не заметит.
"""

from __future__ import annotations

import pytest

from app.agents.draft_agent import (
    RULES_BUILT_SECTIONS,
    generate_draft,
)
from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.llm.base import LLMProvider, LLMRequest, LLMResponse


class WrongLLM(LLMProvider):
    """Модель, которая пишет в резолютивную часть ерунду.

    Нужна, чтобы доказать: агент вообще не спрашивает её про раздел
    «РЕШИЛ», и текст модели не может попасть в результат.
    """

    name = "wrong"
    calls: list[str] = []

    async def generate(self, request: LLMRequest) -> LLMResponse:
        type(self).calls.append(request.messages[-1].content)
        return LLMResponse(
            text="Ответчик ничего не должен истцу, всё выдумано.",
            is_mock=False,
            model="wrong",
        )

    async def health(self) -> bool:
        return True

    @property
    def model_name(self) -> str:
        return "wrong"


@pytest.fixture
def pack() -> EvidencePack:
    result = EvidencePack(case_number="5-1/2019", court_name="Суд")
    for text in (
        "Истец требует взыскать с ответчика задолженность по договору "
        "поставки в размере 150000 рублей.",
        "Истец требует взыскать неустойку за просрочку оплаты "
        "в размере 90000 рублей.",
    ):
        result.items.append(
            EvidenceItem(
                category="claims",
                text=text,
                source_document="исковое заявление.txt",
                source_type="CLAIM",
            )
        )
    return result


@pytest.fixture
def template() -> dict[str, object]:
    return {
        "sections": [
            {"key": "operative", "name": "РЕШИЛ", "purpose": "", "required_fields": []},
        ]
    }


class TestOperativeIsNotModelGenerated:
    @pytest.mark.asyncio
    async def test_llm_not_called_for_operative(
        self, pack: EvidencePack, template: dict[str, object]
    ) -> None:
        WrongLLM.calls = []
        await generate_draft(pack, template, provider=WrongLLM())

        assert WrongLLM.calls == [], (
            "резолютивная часть не должна запрашиваться у модели"
        )

    @pytest.mark.asyncio
    async def test_model_text_never_appears(
        self, pack: EvidencePack, template: dict[str, object]
    ) -> None:
        result = await generate_draft(pack, template, provider=WrongLLM())
        text = result.sections[0].text
        assert "ничего не должен" not in text
        assert "выдумано" not in text

    @pytest.mark.asyncio
    async def test_section_has_amounts_from_materials(
        self, pack: EvidencePack, template: dict[str, object]
    ) -> None:
        result = await generate_draft(pack, template, provider=WrongLLM())
        text = result.sections[0].text
        assert "150 000" in text
        assert "90 000" in text

    @pytest.mark.asyncio
    async def test_direction_of_payment_is_explicit(
        self, pack: EvidencePack, template: dict[str, object]
    ) -> None:
        """Именно тот дефект, ради которого всё затевалось."""
        result = await generate_draft(pack, template, provider=WrongLLM())
        assert "взыскать с ответчика в пользу истца" in result.sections[0].text

    def test_section_key_is_registered(self) -> None:
        """Ключ раздела обязан быть в списке правильных.

        Иначе правило молча перестанет работать при переименовании
        раздела в шаблоне — и это заметят только по резолюции.
        """
        assert "operative" in RULES_BUILT_SECTIONS


class TestBuiltByIsMarked:
    """Разделы помечаются тем, кто их собрал.

    Проверка «число отсутствует в материалах» написана для текста
    модели: в разделах правил итог, копейки и пошлина — арифметика
    проекта, и 8 CRITICAL на живом прогоне были именно ложными.
    Пометка — единственное, что отличает текст модели от собственной
    резолюции, и без теста она легко теряется.
    """

    @pytest.mark.asyncio
    async def test_rules_section_marked(
        self, pack: EvidencePack, template: dict[str, object]
    ) -> None:
        result = await generate_draft(pack, template, provider=WrongLLM())
        assert result.sections[0].built_by == "rules"

    @pytest.mark.asyncio
    async def test_model_section_marked(self, pack: EvidencePack) -> None:
        """Раздел не из списка правил остаётся модельным."""
        template = {
            "sections": [
                {"key": "motivating", "name": "Мотивировочная часть",
                 "purpose": "", "required_fields": []},
            ]
        }
        result = await generate_draft(pack, template, provider=WrongLLM())
        assert result.sections[0].built_by == "model"

    @pytest.mark.asyncio
    async def test_intro_and_objections_marked(self) -> None:
        """Вводная и доводы ответчика — тоже разделы правил."""
        pack = EvidencePack(case_number="5-1/2019", court_name="Суд")
        pack.items.append(
            EvidenceItem(
                category="claims",
                text="Истец требует взыскать задолженность 150000 рублей.",
                source_document="исковое заявление.txt",
                source_type="CLAIM",
            )
        )
        template = {
            "sections": [
                {"key": "introductory", "name": "Вводная часть",
                 "purpose": "", "required_fields": []},
                {"key": "objections", "name": "Доводы ответчика",
                 "purpose": "", "required_fields": []},
            ]
        }
        result = await generate_draft(pack, template, provider=WrongLLM())
        assert [s.built_by for s in result.sections] == ["rules", "rules"]



class TestLoanPrincipalNotUsedAsDebtAmount:
    @pytest.mark.asyncio
    async def test_contract_loan_amount_must_not_replace_claim_debt(self) -> None:
        """Регрессия P0: сумма займа из договора не должна подменять сумму долга из иска."""
        pack = EvidencePack(case_number="2-1/2026", court_name="Районный суд")
        pack.items.append(
            EvidenceItem(
                category="claims",
                text=(
                    "Прошу взыскать с ответчика задолженность по договору займа "
                    "в размере 300 000 рублей, проценты за пользование займом "
                    "в размере 12 500 рублей, расходы по уплате государственной "
                    "пошлины в размере 9 200 рублей."
                ),
                source_document="isk.docx",
                source_type="CLAIM",
            )
        )
        pack.items.append(
            EvidenceItem(
                category="evidence",
                text=(
                    "Договор займа от 01.01.2025. Займодавец передал заемщику "
                    "сумму займа 500 000 рублей. Заемщик обязался возвратить "
                    "сумму займа в срок до 01.06.2025."
                ),
                source_document="dogovor_zaima.pdf",
                source_type="CONTRACT",
            )
        )
        pack.items.append(
            EvidenceItem(
                category="procedural",
                text="Судебное заседание проведено, стороны явились.",
                source_document="protokol.pdf",
                source_type="PROTOCOL",
            )
        )
        template = {
            "sections": [
                {
                    "key": "operative",
                    "name": "Резолютивная часть",
                    "purpose": "",
                    "required_fields": [],
                },
            ]
        }
        result = await generate_draft(pack, template, provider=WrongLLM())
        text = result.sections[0].text

        # Сумма займа 500 000 не должна становиться взысканной суммой долга.
        assert "500 000 руб. 00 коп. (задолженность по договору)" not in text
        assert "509 200" not in text
        # Подтверждённые суммы из иска должны присутствовать.
        assert "300 000" in text
        assert "12 500" in text
        # В резолюции должна быть именно сумма долга, а не сумма займа.
        assert "взыскать" in text.lower()
        # Пошлина из иска присутствует (как расход/пошлина).
        assert "9 200" in text

class TestLoanPrincipalDoesNotHideInterest:
    @pytest.mark.asyncio
    async def test_interest_present_total_correct_no_false_full_satisfaction(self) -> None:
        """Регрессия: проценты не теряются, итог корректен, нет ложного «в полном объёме»."""
        pack = EvidencePack(case_number="2-1/2026", court_name="Районный суд")
        pack.items.append(
            EvidenceItem(
                category="claims",
                text=(
                    "Истец просит взыскать с ответчика задолженность по договору займа "
                    "в размере 300 000 руб., проценты за пользование займом в размере 12 500 руб., "
                    "расходы по оплате государственной пошлины в размере 9 200 руб."
                ),
                source_document="isk.docx",
                source_type="CLAIM",
            )
        )
        pack.items.append(
            EvidenceItem(
                category="evidence",
                text=(
                    "Договор займа от 01.01.2025. Заёмщик получил займ 500 000 руб. "
                    "Заемщик обязался возвратить сумму займа."
                ),
                source_document="dogovor_zaima.pdf",
                source_type="CONTRACT",
            )
        )
        template = {
            "sections": [
                {"key": "operative", "name": "Резолютивная часть", "purpose": "", "required_fields": []},
            ]
        }
        result = await generate_draft(pack, template, provider=WrongLLM())
        text = result.sections[0].text
        gaps = result.sections[0].gaps

        # Проценты должны попасть в РЕШИЛ (или быть явно помечены gap'ом).
        has_interest = "12 500" in text
        has_interest_gap = any("\u043f\u0440\u043e\u0446\u0435\u043d\u0442" in g.lower() for g in gaps)
        assert has_interest or has_interest_gap, (text, gaps)

        # Если проценты подтверждены — итог 321 700.
        if has_interest and not has_interest_gap:
            assert "321 700" in text, text

        # Сумма займа по договору (500 000) не должна подменять долг/итог.
        assert "500 000" not in text

        # Нет ложного «в полном объёме» при неполном удовлетворении.
        if has_interest_gap or not has_interest:
            assert "\u0432 \u043f\u043e\u043b\u043d\u043e\u043c \u043e\u0431\u044a\u0451\u043c\u0435" not in text.lower()


class TestUnrecognisedClaimsAreVisible:
    @pytest.mark.asyncio
    async def test_unknown_requirement_shown_in_gaps(self) -> None:
        """Непознанное требование показывается судье, а не теряется.

        Оно не входит в текст акта (там нет пометок о нехватке данных),
        но попадает в блок «Не хватает данных» — судья видит, что
        требование осталось вне разбора.
        """
        pack = EvidencePack(case_number="5-1/2019")
        pack.items.append(
            EvidenceItem(
                category="claims",
                text="Истец требует привлечь ответчика к ответственности "
                     "за загрязнение окружающей среды.",
                source_document="исковое заявление.txt",
                source_type="CLAIM",
            )
        )
        template = {
            "sections": [
                {"key": "operative", "name": "РЕШИЛ",
                 "purpose": "", "required_fields": []},
            ]
        }
        result = await generate_draft(pack, template, provider=WrongLLM())
        section = result.sections[0]
        assert section.needs_review
        assert "загрязнение" not in section.text
        assert any("загрязнение" in gap for gap in section.gaps)

    @pytest.mark.asyncio
    async def test_missing_fee_marks_section_for_review(self) -> None:
        """Пошлина не указана в материалах — раздел требует проверки."""
        pack = EvidencePack(case_number="5-1/2019")
        pack.items.append(
            EvidenceItem(
                category="claims",
                text="Истец требует взыскать задолженность 150000 рублей.",
                source_document="исковое заявление.txt",
                source_type="CLAIM",
            )
        )
        template = {
            "sections": [
                {"key": "operative", "name": "РЕШИЛ",
                 "purpose": "", "required_fields": []},
            ]
        }
        result = await generate_draft(pack, template, provider=WrongLLM())
        section = result.sections[0]
        assert section.needs_review
        assert "ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ" not in section.text
        assert section.gaps


class TestOtherSectionsStillUseModel:
    @pytest.mark.asyncio
    async def test_motivating_still_generated(self, pack: EvidencePack) -> None:
        """Замена касается только резолютивной части."""
        template = {
            "sections": [
                {"key": "operative", "name": "РЕШИЛ",
                 "purpose": "", "required_fields": []},
                {"key": "motivating", "name": "Мотивировочная часть",
                 "purpose": "", "required_fields": []},
            ]
        }
        WrongLLM.calls = []
        result = await generate_draft(pack, template, provider=WrongLLM())

        assert WrongLLM.calls, "остальные разделы должны идти через модель"
        assert len(result.sections) == 2
        assert result.sections[1].key == "motivating"


class TestTimestamps:
    @pytest.mark.asyncio
    async def test_operative_section_has_no_latency(
        self, pack: EvidencePack, template: dict[str, object]
    ) -> None:
        """У раздела, собранного без модели, задержки обращения быть не
        должно: ноль миллисекунд честнее, чем выдуманное время."""
        result = await generate_draft(pack, template, provider=WrongLLM())
        assert result.sections[0].latency_ms == 0


class TestConfirmClaimAmountsRegressions:
    """Регрессии P0: подтверждение сумм не должно ломать законные данные."""

    def test_does_not_null_amount_when_no_claim_documents_at_all(self) -> None:
        """Если в пакете нет claim-документов, подтверждать не с чем —
        но и обнулять законную сумму нельзя (источник не contract-principal)."""
        from app.drafting.operative import MoneyClaim
        from app.drafting.requirements import confirm_claim_amounts

        pack = EvidencePack(case_number="2-1/2026")
        # Только договор в пакете, claim-документов нет.
        # Сумма 300 000 — не сумма займа из договора (500 000), а иной долг.
        pack.items.append(
            EvidenceItem(
                category="evidence",
                text=(
                    "Договор займа. Займодавец передал заемщику сумму займа "
                    "500 000 рублей. Заемщик обязался возвратить сумму займа."
                ),
                source_document="dogovor_zaima.pdf",
                source_type="CONTRACT",
            )
        )
        claims = [
            MoneyClaim(
                basis="задолженность по договору",
                amount=300000,
                kopecks=0,
                source="dogovor_zaima.pdf",
            )
        ]

        result = confirm_claim_amounts(pack, claims)

        assert len(result) == 1
        # 300 000 не равна сумме займа 500 000 и claim-доков нет — не обнуляем.
        assert result[0].amount == 300000
        assert result[0].kopecks == 0

    def test_contract_principal_from_contract_is_nulled_without_claim_docs(self) -> None:
        """P0-сценарий: сумма займа из договора не должна становиться долгом.
        Даже без claim-документов это подозрительная подмена, поэтому сумма
        обнуляется и уходит на проверку (безопасный исход)."""
        from app.drafting.operative import MoneyClaim
        from app.drafting.requirements import confirm_claim_amounts

        pack = EvidencePack(case_number="2-1/2026")
        pack.items.append(
            EvidenceItem(
                category="evidence",
                text=(
                    "Договор займа. Займодавец передал заемщику сумму займа "
                    "500 000 рублей. Заемщик обязался возвратить сумму займа."
                ),
                source_document="dogovor_zaima.pdf",
                source_type="CONTRACT",
            )
        )
        claims = [
            MoneyClaim(
                basis="задолженность по договору",
                amount=500000,
                kopecks=0,
                source="dogovor_zaima.pdf",
            )
        ]

        result = confirm_claim_amounts(pack, claims)

        assert len(result) == 1
        # Подозрительная сумма из договора обнуляется — нужен ручной контроль.
        assert result[0].amount is None

    def test_confirm_keeps_amount_when_claim_doc_confirms_it(self) -> None:
        """Позитивный случай: сумма подтверждена иском — не трогаем."""
        from app.drafting.operative import MoneyClaim
        from app.drafting.requirements import confirm_claim_amounts

        pack = EvidencePack(case_number="2-1/2026")
        pack.items.append(
            EvidenceItem(
                category="claims",
                text="Прошу взыскать задолженность по договору займа 300 000 рублей.",
                source_document="isk.docx",
                source_type="CLAIM",
            )
        )
        pack.items.append(
            EvidenceItem(
                category="evidence",
                text="Договор займа. Сумма займа 500 000 рублей.",
                source_document="dogovor_zaima.pdf",
                source_type="CONTRACT",
            )
        )
        claims = [
            MoneyClaim(
                basis="задолженность по договору",
                amount=300000,
                kopecks=0,
                source="isk.docx",
            )
        ]

        result = confirm_claim_amounts(pack, claims)

        assert len(result) == 1
        assert result[0].amount == 300000
        assert result[0].source == "isk.docx"


class TestJudgmentWithoutPassportUnaffected:
    @pytest.mark.asyncio
    async def test_generate_draft_works_without_passport(self) -> None:
        """P2 затрагивает только claim_draft. Обычный draft (решение) не
        зависит от паспорта и не должен ломаться."""
        pack = EvidencePack(case_number="2-1/2026", court_name="Районный суд")
        pack.items.append(
            EvidenceItem(
                category="claims",
                text="Истец просит взыскать задолженность 100 000 руб.",
                source_document="isk.pdf",
                source_type="CLAIM",
            )
        )
        template = {
            "sections": [
                {"key": "operative", "name": "РЕШИЛ", "purpose": "", "required_fields": []},
            ]
        }

        result = await generate_draft(pack, template, provider=WrongLLM())

        assert result.sections
        assert result.sections[0].key == "operative"
        assert "100 000" in result.sections[0].text
