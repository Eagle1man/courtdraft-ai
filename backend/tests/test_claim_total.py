"""Регресс цены иска: исторические суммы займа не должны раздувать claim_total."""

from __future__ import annotations

from app.agents.draft_agent import DraftResult, SectionDraft
from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.drafting.operative import MoneyClaim
from app.drafting.requirements import confirm_claim_amounts, extract_requirements
from app.verification.engine import Severity, verify_draft
from app.verification.laws import extract_claim_price


def _pack(*items: EvidenceItem, documents: dict[str, str] | None = None) -> EvidencePack:
    pack = EvidencePack(
        case_number="2-115/2026",
        court_name="Районный суд",
        category="взыскание долга по договору займа",
        documents=documents or {},
    )
    pack.items.extend(items)
    return pack


def _draft(text: str, *, key: str = "operative") -> DraftResult:
    return DraftResult(
        case_number="2-115/2026",
        sections=[SectionDraft(key=key, name="Резолютивная часть", text=text, is_mock=False)],
        model="test",
        provider="mock",
    )


def _loan_case_pack() -> EvidencePack:
    claim_text = (
        "Исковое заявление. "
        "По договору займа истец передал ответчику 500 000 руб. "
        "Ответчик возвратил 200 000 руб. "
        "Задолженность составляет 300 000 руб. "
        "Проценты за пользование чужими денежными средствами составляют 12 500 руб. "
        "Госпошлина 9 200 руб. "
        "Цена иска: 312 500 руб. "
        "ПРОСИТ СУД: взыскать задолженность 300 000 руб., проценты 12 500 руб."
    )
    contract_text = "Договор займа. Сумма займа 500 000 руб. Заемщик обязуется вернуть сумму займа."
    return _pack(
        EvidenceItem(
            category="claims",
            text=claim_text,
            source_document="iskovoe.docx",
            source_type="CLAIM",
            order=1,
        ),
        EvidenceItem(
            category="evidence",
            text=contract_text,
            source_document="dogovor_zayma.docx",
            source_type="CONTRACT",
            order=2,
        ),
        documents={
            "iskovoe.docx": claim_text,
            "dogovor_zayma.docx": contract_text,
        },
    )


def _fee_issue_codes(report) -> list[str]:
    codes: list[str] = []
    for issue in report.issues:
        text = (issue.reason or "") + " " + (issue.text or "")
        if "512500" in text.replace(" ", "") or "512 500" in text:
            codes.append(issue.type.value)
    return codes


def test_loan_partial_repayment_total_is_debt_plus_interest() -> None:
    pack = _loan_case_pack()
    draft = _draft(
        "Взыскать с ответчика в пользу истца задолженность по договору займа "
        "300 000 руб., проценты за пользование чужими денежными средствами 12 500 руб., "
        "расходы по уплате государственной пошлины 9 200 руб. "
        "Цена иска 312 500 руб."
    )
    report = verify_draft(draft, pack)
    reasons = [issue.reason for issue in report.issues]
    assert not any("512500" in r.replace(" ", "") or "512 500" in r for r in reasons)
    assert not any("по цене иска 512500" in r.replace("\xa0", " ") for r in reasons)


def test_explicit_claim_price_from_materials_has_priority() -> None:
    pack = _loan_case_pack()
    draft = _draft(
        "Взыскать задолженность 300 000 руб. и проценты 12 500 руб. Цена иска 312 500 руб."
    )
    report = verify_draft(draft, pack)
    # Не должно быть ложного противоречия цены иска с "итогом требований".
    assert not any(
        issue.type.value == "CONTRADICTION" and "312 500" in issue.reason
        for issue in report.issues
    )
    assert not _fee_issue_codes(report)


def test_multiple_requirements_sum() -> None:
    pack = _pack(
        EvidenceItem(
            category="claims",
            text=(
                "ПРОСИТ СУД: взыскать основной долг 100 000 руб., "
                "проценты 20 000 руб., неустойку 5 000 руб."
            ),
            source_document="isk.docx",
            source_type="CLAIM",
        ),
        documents={"isk.docx": "Цена иска: 125 000 руб."},
    )
    draft = _draft(
        "Взыскать основной долг 100 000 руб., проценты 20 000 руб., неустойку 5 000 руб. "
        "Цена иска 125 000 руб."
    )
    report = verify_draft(draft, pack)
    assert not any("125000" in i.reason.replace(" ", "") and "не совпадает" in i.reason for i in report.issues)


def test_only_debt_amount() -> None:
    pack = _pack(
        EvidenceItem(
            category="claims",
            text="ПРОСИТ СУД: взыскать задолженность по договору займа в размере 300 000 руб.",
            source_document="isk.docx",
            source_type="CLAIM",
        ),
        documents={"isk.docx": "Цена иска 300 000 руб. Взыскать задолженность 300 000 руб."},
    )
    draft = _draft("Взыскать задолженность по договору займа 300 000 руб. Цена иска 300 000 руб.")
    report = verify_draft(draft, pack)
    assert not any("не совпадает" in i.reason and "300" in i.reason for i in report.issues)


def test_amounts_without_claim_requirements_do_not_create_total() -> None:
    pack = _pack(
        EvidenceItem(
            category="evidence",
            text="Справка: сумма займа 500 000 руб., возврат 200 000 руб., задолженность 300 000 руб.",
            source_document="spravka.txt",
            source_type="OTHER",
        ),
    )
    draft = _draft("Взыскать задолженность 300 000 руб.")
    report = verify_draft(draft, pack)
    # Нет уверенной цены иска/требований - не должно появиться ложной суммы 1 000 000/800 000.
    assert not any("1000000" in i.reason.replace(" ", "") for i in report.issues)


def test_state_fee_not_counted_as_claim() -> None:
    pack = _loan_case_pack()
    money_claims, _, _ = extract_requirements(pack)
    assert all(c.amount != 9200 for c in money_claims if c.amount is not None)
    draft = _draft(
        "Взыскать задолженность 300 000 руб., проценты 12 500 руб., госпошлину 9 200 руб. "
        "Цена иска 312 500 руб."
    )
    report = verify_draft(draft, pack)
    assert not any("321700" in i.reason.replace(" ", "") for i in report.issues)


def test_original_loan_amount_not_included_when_repayment_exists() -> None:
    pack = _loan_case_pack()
    claims = [
        MoneyClaim(amount=500000, basis="задолженность по договору займа", source="iskovoe.docx"),
        MoneyClaim(
            amount=12500,
            basis="проценты за пользование чужими денежными средствами",
            source="iskovoe.docx",
        ),
    ]
    confirmed = confirm_claim_amounts(pack, claims)
    amounts = [c.amount for c in confirmed]
    assert 500000 not in amounts
    assert 12500 in amounts


def test_original_loan_amount_kept_when_no_repayment_evidence() -> None:
    pack = _pack(
        EvidenceItem(
            category="claims",
            text="ПРОСИТ СУД взыскать сумму займа 500 000 руб.",
            source_document="isk.docx",
            source_type="CLAIM",
        ),
        EvidenceItem(
            category="evidence",
            text="Договор займа. Сумма займа 500 000 руб.",
            source_document="dogovor.docx",
            source_type="CONTRACT",
        ),
        documents={"isk.docx": "Сумма займа 500 000 руб.", "dogovor.docx": "Сумма займа 500 000 руб."},
    )
    claims = [MoneyClaim(amount=500000, basis="задолженность по договору займа", source="isk.docx")]
    confirmed = confirm_claim_amounts(pack, claims)
    assert confirmed[0].amount == 500000


def test_arbitration_total_not_inflated_by_historical_amounts() -> None:
    claim_text = (
        "Исковое заявление в арбитражный суд. "
        "Цена иска: 312 500 руб. "
        "Сумма займа 500 000 руб., возвращено 200 000 руб., долг 300 000 руб., проценты 12 500 руб."
    )
    pack = EvidencePack(
        case_number="А40-1/2026",
        court_name="Арбитражный суд",
        category="взыскание долга",
        jurisdiction="arbitration",
        documents={"isk.docx": claim_text, "dogovor.docx": "Договор займа. Сумма займа 500 000 руб."},
    )
    pack.items.extend(
        [
            EvidenceItem(
                category="claims",
                text=claim_text,
                source_document="isk.docx",
                source_type="CLAIM",
            ),
            EvidenceItem(
                category="evidence",
                text="Договор займа. Сумма займа 500 000 руб.",
                source_document="dogovor.docx",
                source_type="CONTRACT",
            ),
        ]
    )
    draft = _draft(
        "Взыскать 300 000 руб. долга и 12 500 руб. процентов. Цена иска 312 500 руб. "
        "Госпошлина 10 625 руб."
    )
    report = verify_draft(draft, pack)
    assert not any("512500" in i.reason.replace(" ", "") for i in report.issues)


def test_no_amounts_no_false_total() -> None:
    pack = _pack(
        EvidenceItem(
            category="claims",
            text="Просит признать право собственности на земельный участок.",
            source_document="isk.docx",
            source_type="CLAIM",
        ),
    )
    draft = _draft("Признать право собственности.")
    report = verify_draft(draft, pack)
    assert not any("по цене иска 512500" in i.reason for i in report.issues)


def test_cyrillic_spaces_and_kopecks_price_parsing() -> None:
    # NBSP / narrow spaces and comma decimals should be parsed.
    text = "Цена иска: 312" + chr(160) + "500,00 руб. Госпошлина 9" + chr(160) + "200,00 руб."
    assert extract_claim_price(text) == 312500.0


def test_explicit_price_with_spaces_in_materials() -> None:
    claim_text = (
        "Цена иска: 312" + chr(160) + "500 руб. "
        "Взыскать долг 300" + chr(160) + "000 руб. и проценты 12" + chr(160) + "500 руб."
    )
    pack = _pack(
        EvidenceItem(category="claims", text=claim_text, source_document="isk.docx", source_type="CLAIM"),
        EvidenceItem(
            category="evidence",
            text="Договор займа. Сумма займа 500" + chr(160) + "000 руб. Возврат 200" + chr(160) + "000 руб.",
            source_document="dogovor.docx",
            source_type="CONTRACT",
        ),
        documents={
            "isk.docx": claim_text,
            "dogovor.docx": "Договор займа. Сумма займа 500" + chr(160) + "000 руб.",
        },
    )
    draft = _draft("Взыскать 300 000 руб. и 12 500 руб. Цена иска 312 500 руб.")
    report = verify_draft(draft, pack)
    assert not any("512500" in i.reason.replace(" ", "").replace("\xa0", "") for i in report.issues)


def test_fee_not_treated_as_claim_requirement_amount() -> None:
    pack = _loan_case_pack()
    draft = _draft(
        "Взыскать задолженность 300 000 руб., проценты 12 500 руб. "
        "Взыскать расходы по госпошлине 9 200 руб. Цена иска 312 500 руб."
    )
    report = verify_draft(draft, pack)
    # 9200 как госпошлина не должна превращать цену иска в 321700.
    assert not any("321700" in i.reason.replace(" ", "") for i in report.issues)


def test_no_explicit_price_uses_confirmed_requirements_not_loan_principal() -> None:
    # Цена иска в материалах не указана, но есть долг 300000 и проценты 12500.
    # Первоначальный заём 500000 и возврат 200000 - исторические суммы.
    claim_text = (
        "Прошу взыскать с ответчика задолженность по договору займа в размере 300 000 руб. "
        "Прошу взыскать проценты за пользование чужими денежными средствами в размере 12 500 руб. "
        "По договору займа передано 500 000 руб., возвращено 200 000 руб."
    )
    contract_text = "Договор займа. Сумма займа 500 000 руб."
    pack = _pack(
        EvidenceItem(category="claims", text=claim_text, source_document="iskovoe.docx", source_type="CLAIM"),
        EvidenceItem(
            category="evidence",
            text=contract_text,
            source_document="dogovor_zayma.docx",
            source_type="CONTRACT",
        ),
        documents={"iskovoe.docx": claim_text, "dogovor_zayma.docx": contract_text},
    )
    draft = _draft(
        "Взыскать задолженность по договору займа 300 000 руб., проценты 12 500 руб. "
        "Цена иска 312 500 руб. Госпошлина 8 200 руб."
    )
    report = verify_draft(draft, pack)
    # Не должно быть ложного завышения до 512500.
    assert not any("512500" in (issue.reason or "").replace(" ", "") for issue in report.issues)


# ── Остаток долга при подтверждённом частичном возврате ──────────────────
# Текст повторяет материалы дела 2-115/2026: в договоре пункт с суммой
# займа не попал в пакет (в items только преамбула и п.2–4), а иск называет
# и заём 500 000, и возврат 200 000, и остаток 300 000.


def _loan_items_without_contract_principal() -> list[EvidenceItem]:
    """Элементы пакета как их размечает build_evidence_pack для 2-115/2026."""
    return [
        EvidenceItem(
            category="claims",
            text="Исковое заявление о взыскании задолженности по договору займа",
            source_document="01-iskovoe.txt",
            source_type="CLAIM",
            order=1,
        ),
        EvidenceItem(
            category="evidence",
            text=(
                "заключен договор займа на сумму 500 000 рублей "
                "со сроком возврата до 12 июля 2025 года."
            ),
            source_document="01-iskovoe.txt",
            source_type="CLAIM",
            order=3,
        ),
        EvidenceItem(
            category="evidence",
            text=(
                "Ответчик частично возвратил 200 000 рублей, "
                "оставшаяся сумма долга составляет 300 000 рублей."
            ),
            source_document="01-iskovoe.txt",
            source_type="CLAIM",
            order=4,
        ),
        EvidenceItem(
            category="evidence",
            text=(
                "Проценты за пользование чужими денежными средствами "
                "за период с 13.07.2025 по 15.01.2026 составляют 12 500 рублей."
            ),
            source_document="01-iskovoe.txt",
            source_type="CLAIM",
            order=6,
        ),
        EvidenceItem(
            category="claims",
            text=(
                "1. Взыскать с ответчика задолженность по договору займа "
                "в размере 300 000 рублей, проценты 12 500 рублей, "
                "расходы по госпошлине 9 200 рублей."
            ),
            source_document="01-iskovoe.txt",
            source_type="CLAIM",
            order=9,
        ),
        EvidenceItem(
            category="evidence",
            text=(
                "г. Саратов, 12 января 2025 года Иванов Иван Иванович (Займодавец) "
                "и Петров Петр Петрович (Заемщик) заключили настоящий договор."
            ),
            source_document="02-dogovor.txt",
            source_type="CONTRACT",
            order=11,
        ),
        EvidenceItem(
            category="evidence",
            text="2. Заемщик обязуется возвратить сумму займа в срок до 12 июля 2025 года.",
            source_document="02-dogovor.txt",
            source_type="CONTRACT",
            order=12,
        ),
    ]


def _loan_pack_without_contract_principal() -> EvidencePack:
    items = _loan_items_without_contract_principal()
    return _pack(
        *items,
        documents={
            "01-iskovoe.txt": " ".join(
                item.text for item in items if item.source_document == "01-iskovoe.txt"
            ),
            "02-dogovor.txt": " ".join(
                item.text for item in items if item.source_document == "02-dogovor.txt"
            ),
        },
    )


def test_partial_repayment_reduces_claim_to_remainder() -> None:
    # Заём 500 000, подтверждённый возврат 200 000 → требование 300 000,
    # а не первоначальная сумма займа.
    pack = _loan_pack_without_contract_principal()
    money_claims, _, _ = extract_requirements(pack)
    confirmed = confirm_claim_amounts(pack, money_claims)
    amounts = {claim.amount for claim in confirmed if claim.amount is not None}
    assert amounts == {300_000, 12_500}
    assert 500_000 not in amounts


def test_loan_principal_taken_from_claim_when_contract_item_missing() -> None:
    # Пункта договора с суммой займа в пакете нет: сумма берётся из иска
    # («заключен договор займа на сумму 500 000»), иначе возврат не из чего
    # вычитать и первоначальная сумма попадёт в требование.
    pack = _loan_pack_without_contract_principal()
    claims = [
        MoneyClaim(
            amount=500000,
            basis="задолженность по договору",
            source="01-iskovoe.txt",
        )
    ]
    confirmed = confirm_claim_amounts(pack, claims)
    assert confirmed[0].amount == 300_000


def test_no_repayment_keeps_declared_loan_amount() -> None:
    # Возврата в материалах нет — вычитать нечего, заявленные 500 000
    # остаются требованием.
    pack = _pack(
        EvidenceItem(
            category="claims",
            text="Прошу взыскать сумму займа 500 000 рублей.",
            source_document="isk.txt",
            source_type="CLAIM",
            order=1,
        ),
        EvidenceItem(
            category="evidence",
            text="Договор займа. Заемщик обязуется возвратить сумму займа.",
            source_document="dogovor.txt",
            source_type="CONTRACT",
            order=2,
        ),
        documents={"isk.txt": "Прошу взыскать сумму займа 500 000 рублей."},
    )
    claims = [MoneyClaim(amount=500000, basis="задолженность по договору", source="isk.txt")]
    confirmed = confirm_claim_amounts(pack, claims)
    assert confirmed[0].amount == 500_000


def test_repayment_without_amount_does_not_invent_remainder() -> None:
    # Протокол: «денежные средства возвращены, однако доказательств
    # возврата не представил» — сумма возврата не названа. Остаток не
    # вычисляется: сумма уходит на ручную проверку, а не занижается на
    # выдуманную величину.
    pack = _pack(
        EvidenceItem(
            category="claims",
            text="Прошу взыскать сумму займа 500 000 рублей.",
            source_document="isk.txt",
            source_type="CLAIM",
            order=1,
        ),
        EvidenceItem(
            category="protocol_findings",
            text="Ответчик пояснил, что денежные средства возвращены, однако доказательств не представил.",
            source_document="protocol.txt",
            source_type="PROTOCOL",
            order=2,
        ),
        documents={"isk.txt": "Прошу взыскать сумму займа 500 000 рублей."},
    )
    claims = [MoneyClaim(amount=500000, basis="задолженность по договору", source="isk.txt")]
    confirmed = confirm_claim_amounts(pack, claims)
    assert confirmed[0].amount is None


def test_claim_price_is_remainder_plus_interest_without_fee() -> None:
    # Цена иска = остаток долга 300 000 + проценты 12 500 = 312 500.
    # Пошлина 9 200 в цену иска не входит.
    pack = _loan_pack_without_contract_principal()
    draft = _draft(
        "Взыскать задолженность по договору займа 300 000 руб., проценты 12 500 руб., "
        "расходы по уплате государственной пошлины 9 200 руб. "
        "Всего взыскать 321 700 руб."
    )
    report = verify_draft(draft, pack)
    assert not any(
        "512500" in (issue.reason or "").replace(" ", "")
        or "321700" in (issue.reason or "").replace(" ", "")
        for issue in report.issues
    )


def test_award_of_full_loan_exceeds_claim_price_end_to_end() -> None:
    # Сквозной случай: цена иска 312 500 (остаток 300 000 + проценты),
    # а резолютивная часть взыскивает первоначальные 500 000 → HIGH.
    pack = _loan_pack_without_contract_principal()
    draft = _draft(
        "Взыскать с ответчика в пользу истца задолженность по договору займа "
        "500 000 руб., проценты 12 500 руб., расходы по госпошлине 9 200 руб."
    )
    report = verify_draft(draft, pack)
    issues = [
        issue
        for issue in report.issues
        if issue.type.value == "RESOL_AWARD_EXCEEDS_CLAIM"
    ]
    assert issues, [issue.type.value for issue in report.issues]
    assert issues[0].severity is Severity.HIGH
    assert "312 500" in issues[0].reason
    assert "512 500" not in issues[0].reason
