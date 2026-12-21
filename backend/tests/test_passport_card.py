from __future__ import annotations

import asyncio
import json
from pathlib import Path

from app.passport_ai.assembler import assemble
from app.passport_ai.extract import extract_facts_det
from app.passport_ai.llmclient import MockPassportLLM
from app.passport_ai.models import (
    DocClass,
    DocIntake,
    FactCandidate,
    FactStatus,
    Fragment,
    Locator,
)
from app.passport_ai.service import PassportService

ARTIFACTS = Path(__file__).parents[2] / "artifacts" / "passport"


def test_party_card_and_court_are_extracted_without_llm(tmp_path: Path) -> None:
    contract = json.loads((ARTIFACTS / "passport_contract.json").read_text("utf-8"))
    field_map = json.loads((ARTIFACTS / "field_map.json").read_text("utf-8"))
    source = (
        "КАРТОЧКА СТОРОН\n"
        "Судебный участок:\n"
        "Центральный районный суд г. Москвы\n"
        "━━ ИСТЕЦ ━━\n"
        "Воронцова Мария Андреевна\n"
        "━━ ОТВЕТЧИК ━━\n"
        "Соколов Артём Викторович\n"
        "Дата подачи искового заявления:\n"
        "20.03.2025\n"
        "━━ ДЕНЕЖНЫЕ ПОКАЗАТЕЛИ ━━\n"
        "Сумма займа: 250 000,00 руб.\n"
        "Частичный возврат: 50 000,00 руб.\n"
    )
    service = PassportService(tmp_path, MockPassportLLM(), contract, field_map)
    status = asyncio.run(service.run("card", [("01-Карточка-сторон.docx", source.encode())]))
    analysis = service.analysis("card")
    fields = {item["role"]: item for item in analysis["fields"]}

    assert status["conflicts"] == 0
    assert fields["court_name"]["value"] == "Центральный районный суд г. Москвы"
    assert fields["plaintiff_name"]["value"] == "Воронцова Мария Андреевна"
    assert fields["defendant_name"]["value"] == "Соколов Артём Викторович"
    assert fields["plaintiff_genitive"]["value"] == "Воронцовой Марии Андреевны"
    assert fields["defendant_instrumental"]["value"] == "Соколовым Артёмом Викторовичем"
    assert fields["suit_date"]["value"] == "20.03.2025"


def test_rpo_in_parentheses_is_split_between_pretension_and_suit() -> None:
    field_map = json.loads((ARTIFACTS / "field_map.json").read_text("utf-8"))
    roles = {name: spec["kind"] for name, spec in field_map["fields"].items()}
    intake = DocIntake(
        document_id="pret",
        filename="05-Претензия.docx",
        size=1,
        sha256="0" * 64,
    )
    fragment = Fragment(
        locator=Locator(document_id="pret", filename="05-Претензия.docx"),
        text=(
            "Почтовый идентификатор (РПО): 10900000001234\n"
            "копия искового заявления направлена ответчику (РПО 10900000005678)"
        ),
    )
    facts = extract_facts_det(intake, [fragment], roles, roles)
    by_role = {item.role: item.value_norm for item in facts}
    assert by_role["pretrial_rpo"] == "10900000001234"
    assert by_role["suit_rpo"] == "10900000005678"


def test_payment_order_requisites_get_into_document_title() -> None:
    field_map = json.loads((ARTIFACTS / "field_map.json").read_text("utf-8"))
    locator = Locator(document_id="pay", filename="04-Платёжное-поручение.docx")
    number = FactCandidate(
        role="payment_order_number",
        value_raw="78",
        value_norm="78",
        quote="ПЛАТЁЖНОЕ ПОРУЧЕНИЕ № 78",
        locator=locator,
        status=FactStatus.SUPPORTED,
    )
    payment_date = FactCandidate(
        role="payment_order_date",
        value_raw="05 сентября 2024 года",
        value_norm="2024-09-05",
        quote="от 05 сентября 2024 года",
        locator=locator,
        status=FactStatus.SUPPORTED,
    )
    document = DocIntake(
        document_id="pay",
        filename="04-Платёжное-поручение.docx",
        size=1,
        sha256="0" * 64,
        read_ok=True,
    )

    draft, _ = assemble(
        {"payment_order_number": number, "payment_order_date": payment_date},
        field_map["fields"],
        [],
        field_map=field_map,
        documents=[document],
        classes={"pay": DocClass(doc_type="payment")},
    )
    assert draft["documents"][0]["title"] == "Платёжное поручение № 78 от 05.09.2024"

