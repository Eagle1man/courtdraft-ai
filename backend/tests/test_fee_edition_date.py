"""Дата редакции госпошлины: берём дату подачи/рассмотрения, а не случайную дату из текста."""

from __future__ import annotations

from datetime import date

from app.agents.draft_agent import DraftResult, SectionDraft
from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.verification.engine import verify_draft
from app.verification.resol_checks import check_resolution

# Текст резолютива: пошлина 4000 руб. при цене 200 000 руб. (числа в тексте не используются _wrong_fee_edition,
# он берёт значения из meta; текст нужен как валидный резолютив).
TEXT = """
Взыскать с Иванова Ивана Ивановича (паспорт 45 01 123456) в пользу ООО «Ромашка» (ИНН 7701234567)
задолженность в размере 200 000,00 руб.
Взыскать с Иванова Ивана Ивановича (паспорт 45 01 123456) в пользу ООО «Ромашка» (ИНН 7701234567)
расходы по уплате государственной пошлины в размере 4 000,00 руб.
Решение может быть обжаловано в апелляционном порядке в Московский городской суд через Тверской районный суд города Москвы в течение месяца со дня принятия решения суда в окончательной форме.
"""


def _ids(meta: dict[str, object]) -> list[str]:
    return [d.id for d in check_resolution(TEXT, meta)]


def test_claim_date_uses_correct_edition() -> None:
    # Подача после 09.09.2024 -> новая редакция, 4000 руб. при цене 100 000 верно.
    assert "RESOL_WRONG_FEE_EDITION" not in _ids(
        {"claim_date": "2025-03-01", "claim_price": 100000.0, "paid_fee": 4000.0}
    )


def test_old_edition_selected_by_filing_date() -> None:
    # Подача до 09.09.2024 -> старая редакция (3200), а уплачено 4000 (сумма новой редакции).
    ids = _ids({"claim_date": "2023-03-01", "claim_price": 100000.0, "paid_fee": 4000.0})
    assert "RESOL_WRONG_FEE_EDITION" in ids


def test_no_date_no_finding() -> None:
    assert "RESOL_WRONG_FEE_EDITION" not in _ids(
        {"claim_date": None, "claim_price": 100000.0, "paid_fee": 4000.0}
    )


def test_birth_date_not_used_when_filing_date_missing_in_engine() -> None:
    # В документах есть дата рождения (ранняя) и дата договора, но нет даты подачи.
    pack = EvidencePack(
        case_number="2-1/2025",
        court_name="Тверской районный суд",
        category="взыскание задолженности",
        dates=["5 июля 1975 года", "10 января 2024 года"],
        amounts=["100000"],
        items=[
            EvidenceItem(
                category="claims",
                text="Иванов Иван Иванович, 05.07.1975 года рождения, просит взыскать долг 100 000 руб.",
                source_document="isk.pdf",
                source_type="statement_of_claim",
                amounts=["100000"],
            )
        ],
    )
    draft = DraftResult(
        case_number="2-1/2025",
        sections=[
            SectionDraft(
                key="operative",
                name="Резолютивная часть",
                text=TEXT,
                is_mock=False,
            )
        ],
        model="test",
        provider="mock",
    )
    report = verify_draft(draft, pack)
    codes = [i.type.value for i in report.issues]
    assert "RESOL_WRONG_FEE_EDITION" not in codes
    # И движковая проверка пошлины тоже не должна угадывать дату.
    assert not any("05.07.1975" in i.reason for i in report.issues)


def test_filing_date_from_pack_used_by_engine() -> None:
    pack = EvidencePack(
        case_number="2-1/2025",
        court_name="Тверской районный суд",
        category="взыскание задолженности",
        filing_date=date(2023, 3, 1),
        dates=["5 июля 1975 года"],
        amounts=["100000"],
        items=[
            EvidenceItem(
                category="claims",
                text="Просит взыскать задолженность 100 000 руб.",
                source_document="isk.pdf",
                source_type="statement_of_claim",
                amounts=["100000"],
            )
        ],
    )
    draft = DraftResult(
        case_number="2-1/2025",
        sections=[
            SectionDraft(
                key="operative",
                name="Резолютивная часть",
                text=TEXT,
                is_mock=False,
            )
        ],
        model="test",
        provider="mock",
    )
    report = verify_draft(draft, pack)
    reasons = [i.reason for i in report.issues]
    # Дата подачи (2023) использована, дата рождения (1975) — нет.
    assert any("01.03.2023" in r for r in reasons)
    assert not any("05.07.1975" in r for r in reasons)


def test_multiple_dates_in_text_do_not_override_filing_date() -> None:
    # Даже если в тексте много дат, явная filing_date из meta используется.
    meta = {
        "filing_date": "2025-03-01",
        "claim_price": 100000.0,
        "paid_fee": 4000.0,
    }
    assert "RESOL_WRONG_FEE_EDITION" not in _ids(meta)


def test_filing_date_alias_supported() -> None:
    ids = _ids({"filing_date": "2023-03-01", "claim_price": 100000.0, "paid_fee": 4000.0})
    assert "RESOL_WRONG_FEE_EDITION" in ids


def test_wrong_amount_same_edition_not_flagged_as_edition_error() -> None:
    # Сумма неверна, но не совпадает ни с одной известной "чужой" редакцией — это не ошибка редакции.
    ids = _ids({"claim_date": "2025-03-01", "claim_price": 100000.0, "paid_fee": 1234.0})
    assert "RESOL_WRONG_FEE_EDITION" not in ids


def test_clean_text_no_fee_edition_issue() -> None:
    # Текст намеренно взыскивает больше цены иска — это отдельная находка
    # RESOL_AWARD_EXCEEDS_CLAIM; здесь проверяется только редакция пошлины.
    assert "RESOL_WRONG_FEE_EDITION" not in _ids(
        {"claim_date": "2025-03-01", "claim_price": 100000.0, "paid_fee": 4000.0}
    )


def test_org_without_inn_reported() -> None:
    text = """
Взыскать с ООО «Ромашка» в пользу Иванова Ивана Ивановича 300 000 руб.
Решение может быть обжаловано в апелляционном порядке.
"""
    ids = [d.id for d in check_resolution(text, {})]
    assert "RESOL_NO_ID" in ids


def test_physical_person_without_passport_not_reported() -> None:
    text = """
Взыскать с Петрова Петра Петровича в пользу Иванова Ивана Ивановича 300 000 руб.
Решение может быть обжаловано в апелляционном порядке.
"""
    ids = [d.id for d in check_resolution(text, {})]
    assert "RESOL_NO_ID" not in ids


def test_same_surname_ambiguity_reported() -> None:
    text = """
Взыскать с Петрова Петра Петровича в пользу Сидорова Сидора Сидоровича 100 руб.
Взыскать с Петрова Сергея Михайловича в пользу Сидорова Сидора Сидоровича 100 руб.
Решение может быть обжаловано в апелляционном порядке.
"""
    ids = [d.id for d in check_resolution(text, {})]
    assert ids.count("RESOL_NO_ID") == 2
