"""Арифметическая согласованность сумм в резолютивной части.

Суд не может взыскать больше, чем просил истец; итог не может не сходиться
с перечисленными составляющими. Проверка обязана молчать на согласованном
проекте и на тексте без сумм.
"""
from __future__ import annotations

from app.agents.draft_agent import DraftResult, SectionDraft, _postprocess
from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.verification.engine import Issue, IssueType, Severity, VerificationReport, verify_draft
from app.verification.resol_checks import check_resolution

TEXT_HEAD = (
    "Взыскать с ООО «Ромашка» (ИНН: 7701234567) в пользу "
    "Иванова Ивана Ивановича (паспорт: 45 07 654321) "
)


def _ids(text: str, claim_price: float | None) -> set[str]:
    meta = {"claim_price": claim_price}
    return {defect.id for defect in check_resolution(text, meta)}


def _defect(text: str, claim_price: float | None, defect_id: str):
    meta = {"claim_price": claim_price}
    return next(d for d in check_resolution(text, meta) if d.id == defect_id)


def test_award_above_claim_is_high() -> None:
    text = TEXT_HEAD + "задолженность в размере 500 000 руб."
    defect = _defect(text, 300_000, "RESOL_AWARD_EXCEEDS_CLAIM")
    assert defect.severity == "HIGH"
    assert "500 000" in defect.fragment
    assert "300 000" in defect.reason
    assert "не может взыскать больше" in defect.reason


def test_total_does_not_match_components_is_high() -> None:
    text = (
        TEXT_HEAD + "задолженность 300 000 руб. и проценты 12 500 руб. "
        "Всего подлежит взысканию 400 000 руб."
    )
    defect = _defect(text, 312_500, "RESOL_TOTAL_MISMATCH")
    assert defect.severity == "HIGH"
    assert "400 000" in defect.reason
    assert "312 500" in defect.reason


def test_consistent_award_has_no_amount_issue() -> None:
    text = (
        TEXT_HEAD + "задолженность 300 000 руб., проценты 12 500 руб., "
        "расходы по уплате государственной пошлины 9 200 руб. "
        "Всего подлежит взысканию 321 700 руб."
    )
    assert not (_ids(text, 312_500) & {"RESOL_AWARD_EXCEEDS_CLAIM", "RESOL_TOTAL_MISMATCH"})


def test_text_without_amounts_has_no_amount_issue() -> None:
    text = "Признать право собственности на земельный участок."
    assert not (_ids(text, 300_000) & {"RESOL_AWARD_EXCEEDS_CLAIM", "RESOL_TOTAL_MISMATCH"})


def test_moral_harm_above_claim_price_is_not_excess() -> None:
    # Цена иска включает только имущественные требования; моральный вред
    # в неё не входит, поэтому его взыскание сверх цены — не дефект.
    text = (
        TEXT_HEAD + "задолженность 300 000 руб. и компенсацию морального вреда "
        "50 000 руб."
    )
    assert "RESOL_AWARD_EXCEEDS_CLAIM" not in _ids(text, 300_000)


def test_total_line_with_award_verb_is_not_counted_twice() -> None:
    text = (
        TEXT_HEAD + "задолженность 300 000 руб. и проценты 12 500 руб. "
        "А всего взыскать 312 500 руб."
    )
    assert "RESOL_TOTAL_MISMATCH" not in _ids(text, 312_500)


def test_composition_does_not_double_count_but_single_award_is_checked() -> None:    # «в том числе» означает, что 500 000 — итог, а 300 000 — его часть.
    # Складывать их нельзя, иначе согласованный проект стал бы дефектным.
    text = TEXT_HEAD + "задолженность 500 000 руб., в том числе долг 300 000 руб."
    assert "RESOL_AWARD_EXCEEDS_CLAIM" not in _ids(text, 500_000)
    # Но одиночная сумма больше цены иска — уже превышение.
    assert "RESOL_AWARD_EXCEEDS_CLAIM" in _ids(text, 300_000)


def test_engine_maps_new_defect_to_issue_type() -> None:
    claim = (
        "Исковое заявление. ПРОСИТ СУД: взыскать задолженность 300 000 руб. "
        "Цена иска: 300 000 руб."
    )
    pack = EvidencePack(
        case_number="2-115/2026",
        court_name="Районный суд",
        category="взыскание долга",
        documents={"isk.docx": claim},
    )
    pack.items.append(
        EvidenceItem(
            category="claims",
            text=claim,
            source_document="isk.docx",
            source_type="CLAIM",
            order=1,
        )
    )
    draft = DraftResult(
        case_number="2-115/2026",
        sections=[
            SectionDraft(
                key="operative",
                name="РЕШИЛ",
                text=TEXT_HEAD + "задолженность 500 000 руб.",
                is_mock=False,
            )
        ],
        model="test",
        provider="mock",
    )
    report = verify_draft(draft, pack)
    issues = [i for i in report.issues if i.type is IssueType.RESOL_AWARD_EXCEEDS_CLAIM]
    assert issues, [i.type.value for i in report.issues]
    assert issues[0].severity is Severity.HIGH


def test_established_section_drops_service_instruction() -> None:
    text = (
        "Судом установлено, что по договору займа передано 500 000 руб. "
        "Установить точную дату и сумму возврата 200 000 рублей."
    )
    cleaned, needs_review = _postprocess(
        text, {"key": "established", "name": "УСТАНОВИЛ"}
    )
    assert "Установить точную дату" not in cleaned
    assert "передано 500 000 руб." in cleaned
    assert needs_review is True


# ── Цена иска: источник и приоритет ──────────────────────────────────────


def _claim_pack(claim_text: str) -> EvidencePack:
    """Пакет с одним исковым заявлением: просительная часть без «цены иска»."""
    pack = EvidencePack(
        case_number="2-115/2026",
        court_name="Районный суд",
        category="взыскание долга",
        documents={"iskovoe.docx": claim_text},
    )
    pack.items.append(
        EvidenceItem(
            category="claims",
            text=claim_text,
            source_document="iskovoe.docx",
            source_type="CLAIM",
            order=1,
        )
    )
    return pack


def _report(pack: EvidencePack, operative: str) -> VerificationReport:
    draft = DraftResult(
        case_number="2-115/2026",
        sections=[
            SectionDraft(key="operative", name="РЕШИЛ", text=operative, is_mock=False)
        ],
        model="test",
        provider="mock",
    )
    return verify_draft(draft, pack)


def _award_issue(report: VerificationReport) -> Issue | None:
    return next(
        (i for i in report.issues if i.type is IssueType.RESOL_AWARD_EXCEEDS_CLAIM),
        None,
    )


def test_claim_price_from_request_without_explicit_price() -> None:
    # «Цены иска» в заявлении нет. Цена — сумма требований просительной
    # части: 300 000 долга + 12 500 процентов (ст. 91 ГПК РФ). Прежде
    # сюда попадали 500 000 займа и цена становилась 512 500.
    pack = _claim_pack(
        "Исковое заявление. Прошу взыскать с ответчика основной долг "
        "300 000 руб., проценты за пользование чужими денежными средствами "
        "12 500 руб., а также расходы по уплате государственной пошлины 9 200 руб."
    )
    issue = _award_issue(_report(pack, TEXT_HEAD + "задолженность 500 000 руб."))
    assert issue is not None
    assert "312 500" in issue.reason
    assert "512 500" not in issue.reason


def test_explicit_claim_price_beats_request() -> None:
    # Явная строка «Цена иска» главнее суммы требований: истец мог
    # округлить или включить в неё уточнённые суммы.
    pack = _claim_pack(
        "Исковое заявление. Цена иска: 512 500 руб. Прошу взыскать основной "
        "долг 300 000 руб. и проценты 12 500 руб."
    )
    report = _report(pack, TEXT_HEAD + "задолженность 500 000 руб.")
    assert _award_issue(report) is None


def test_fee_costs_moral_harm_and_fine_not_in_claim_price() -> None:
    # Пошлина и издержки — расходы (ст. 98 ГПК РФ), моральный вред и
    # штраф — неимущественные суммы: в цену иска они не входят.
    pack = _claim_pack(
        "Исковое заявление. Прошу взыскать основной долг 300 000 руб., "
        "компенсацию морального вреда 50 000 руб., штраф 25 000 руб., "
        "расходы по уплате государственной пошлины 9 200 руб. и судебные "
        "расходы на представителя 5 000 руб."
    )
    issue = _award_issue(_report(pack, TEXT_HEAD + "задолженность 350 000 руб."))
    assert issue is not None
    assert "300 000" in issue.reason
    assert "389 200" not in issue.reason


def test_no_price_sources_checks_are_silent() -> None:
    # Ни «цены иска», ни требований с суммами: цену не выдумываем, и
    # проверка превышения молчит, а не падает.
    pack = EvidencePack(
        case_number="2-115/2026",
        court_name="Районный суд",
        category="взыскание долга",
        documents={"spravka.txt": "Справка: сумма займа 500 000 руб."},
    )
    pack.items.append(
        EvidenceItem(
            category="evidence",
            text="Справка: сумма займа 500 000 руб.",
            source_document="spravka.txt",
            source_type="OTHER",
            order=1,
        )
    )
    report = _report(pack, TEXT_HEAD + "задолженность 500 000 руб.")
    assert _award_issue(report) is None


def test_award_above_claim_price_is_high_end_to_end() -> None:
    # Сквозной случай: просили 300 000, взыскали 500 000 — HIGH.
    pack = _claim_pack(
        "Исковое заявление. Прошу взыскать с ответчика задолженность "
        "по договору займа 300 000 руб. и расходы по госпошлине 9 200 руб."
    )
    issue = _award_issue(_report(pack, TEXT_HEAD + "задолженность 500 000 руб."))
    assert issue is not None
    assert issue.severity is Severity.HIGH
    assert "300 000" in issue.reason
    assert "512 500" not in issue.reason

