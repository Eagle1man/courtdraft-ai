"""Каркас решения: разделы, смещения, отказ от догадок."""

from __future__ import annotations

from adapters.sudact import SudactAdapter
from decision_template import build_template
from models import DocCandidate
from tests.helpers import FIXTURES, fixture_response

DOC_URL = "https://sudact.ru/regular/doc/JdA111111/"
DOC_REF = "docs_00001"


def _adapter() -> SudactAdapter:
    return SudactAdapter(fixture_index=FIXTURES / "sudact_judge.html")


def _civil_document() -> DocCandidate:
    document = _adapter().parse(
        fixture_response(url=DOC_URL, name="sudact_civil_decision.html")
    )
    assert document is not None
    return document


def _text_document(text: str) -> DocCandidate:
    return DocCandidate(
        url=DOC_URL,
        kind="practice",
        text=text,
        trust="official",
    )


def test_civil_decision_has_all_sections() -> None:
    document = _civil_document()

    template = build_template(document, DOC_REF, judge_key="jg_0123456789abcdef")

    assert template.kind == "civil"
    assert [section.name for section in template.sections] == [
        "header",
        "facts",
        "motivation",
        "operative",
    ]
    assert template.missing == ()
    text = document.text
    assert text[template.sections[0].start :].startswith("Именем")
    assert text[template.sections[1].start :].startswith("УСТАНОВИЛ")
    assert text[template.sections[2].start :].startswith("Руководствуясь")
    assert text[template.sections[3].start :].startswith("РЕШИЛ")


def test_missing_section_is_reported_not_invented() -> None:
    text = (
        "Именем Российской Федерации\n"
        "Суд рассмотрел дело.\n"
        "УСТАНОВИЛ:\n"
        "Обстоятельства дела.\n"
        "РЕШИЛ:\n"
        "Иск удовлетворить.\n"
    )

    template = build_template(_text_document(text), DOC_REF)

    assert template.missing == ("motivation",)
    assert [section.name for section in template.sections] == [
        "header",
        "facts",
        "operative",
    ]


def test_criminal_decision_is_marked_by_operative_marker() -> None:
    text = (
        "Именем Российской Федерации\n"
        "УСТАНОВИЛ:\n"
        "Обстоятельства.\n"
        "ПРИГОВОРИЛ:\n"
        "Назначить наказание.\n"
    )

    template = build_template(_text_document(text), DOC_REF)

    assert template.kind == "criminal"
    assert [section.name for section in template.sections][-1] == "operative"


def test_unknown_structure_yields_no_sections() -> None:
    template = build_template(_text_document("Просто текст без структуры решения."), DOC_REF)

    assert template.kind == "unknown"
    assert template.sections == []
    assert set(template.missing) == {"header", "facts", "motivation", "operative"}


def test_template_contains_structure_only() -> None:
    template = build_template(_civil_document(), DOC_REF)

    payload = template.model_dump()
    assert set(payload) == {"doc_ref", "judge_key", "kind", "sections", "missing"}
    assert all(set(section) == {"name", "start", "end"} for section in payload["sections"])
