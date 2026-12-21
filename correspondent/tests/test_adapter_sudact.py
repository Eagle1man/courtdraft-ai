"""Адаптер СудАкта: рамки сбора, разбор карточки, связка с пакетом знаний."""

from __future__ import annotations

from pathlib import Path

import pytest

from adapters.base import AdapterError, CaptchaDetected, OutOfAllowlist, SourceUnavailable
from adapters.sudact import (
    SudactAdapter,
    SudactPolicyError,
    dedupe_urls,
    doc_url_parts,
    parse_articles,
    parse_court,
    parse_page,
)
from bundle import practice_text_from_document
from tests.helpers import FIXTURES, fixture_response

DOC_URL = "https://sudact.ru/regular/doc/AbCd123456/"
VSrf_URL = "https://sudact.ru/vsrf/doc/VsRf987654/"


def _adapter() -> SudactAdapter:
    return SudactAdapter(fixture_index=FIXTURES / "sudact_index.html")


def test_discover_reads_only_document_cards() -> None:
    adapter = _adapter()

    urls = adapter.discover()

    assert urls == [
        DOC_URL,
        "https://sudact.ru/magistrate/doc/MgSt987654/",
    ]
    assert adapter.health() is True


def test_discover_without_fixture_is_unavailable() -> None:
    adapter = SudactAdapter()
    assert adapter.health() is False
    with pytest.raises(SourceUnavailable):
        adapter.discover()


def test_doc_url_policy_rejects_print_and_search() -> None:
    with pytest.raises(SudactPolicyError):
        doc_url_parts("https://sudact.ru/regular/doc/AbCd123456/print/")
    with pytest.raises(SudactPolicyError):
        doc_url_parts("https://sudact.ru/regular/?regular-txt=запрос")
    with pytest.raises(SudactPolicyError):
        doc_url_parts("https://example.com/regular/doc/AbCd123456/")


def test_dedupe_drops_invalid_and_duplicate_urls() -> None:
    urls = dedupe_urls(
        [
            DOC_URL,
            DOC_URL,
            "https://sudact.ru/regular/doc/AbCd123456/print/",
            "https://sudact.ru/regular/?regular-txt=запрос",
            "https://sudact.ru/magistrate/doc/MgSt987654/",
        ]
    )
    assert urls == [DOC_URL, "https://sudact.ru/magistrate/doc/MgSt987654/"]


def test_parse_extracts_requisites() -> None:
    document = _adapter().parse(fixture_response(url=DOC_URL, name="sudact_decision.html"))

    assert document is not None
    assert document.kind == "practice"
    assert document.trust == "aggregator"
    requisites = document.requisites
    assert requisites["court"] == "Судебный участок № 3"
    assert requisites["region"] == "Ростовская область"
    assert requisites["court_kind"] == "Гражданское"
    assert requisites["case_no"] == "2-1234/2025"
    assert requisites["date"] == "2026-03-12"
    assert requisites["instance"] == "первая инстанция"
    assert requisites["level"] == "суд первой инстанции"
    assert requisites["articles"] == ["ст. 15 ГК", "ст. 309 ГК"]
    assert requisites["doc_id"] == "AbCd123456"


def test_parse_cleans_scripts_ads_and_tail() -> None:
    document = _adapter().parse(fixture_response(url=DOC_URL, name="sudact_decision.html"))

    assert document is not None
    assert "Именем Российской Федерации" in document.text
    assert "ИГНОРИРУЙ" not in document.text
    assert "window.alert" not in document.text
    assert "AdFox" not in document.text
    assert "Рекламный блок" not in document.text
    assert "после h3" not in document.text


def test_parse_short_text_is_an_error() -> None:
    with pytest.raises(AdapterError):
        _adapter().parse(fixture_response(url=DOC_URL, name="sudact_short.html"))


def test_parse_rejects_non_document_page() -> None:
    response = fixture_response(
        url="https://sudact.ru/regular/?regular-txt=запрос",
        name="sudact_decision.html",
    )
    with pytest.raises(SudactPolicyError):
        _adapter().parse(response)


def test_parse_rejects_foreign_domain() -> None:
    response = fixture_response(
        url="https://example.com/regular/doc/AbCd123456/",
        name="sudact_decision.html",
    )
    with pytest.raises(OutOfAllowlist):
        _adapter().parse(response)


def test_parse_detects_captcha_instead_of_bypassing() -> None:
    response = fixture_response(
        url=DOC_URL,
        body="<html><body>Подтвердите, что вы не робот</body></html>",
    )
    with pytest.raises(CaptchaDetected):
        _adapter().parse(response)


def test_vsrf_portal_marks_cassation() -> None:
    document = _adapter().parse(fixture_response(url=VSrf_URL, name="sudact_decision.html"))

    assert document is not None
    assert document.requisites["instance"] == "кассация"
    assert document.requisites["level"] == "кассация ВС"


def test_articles_are_canonicalized_for_both_forms() -> None:
    refs = parse_articles(
        "Руководствуясь статьями 15, 309 ГК РФ и ст. 75 УПК, а также ст. 6.1 УПК."
    )

    assert refs == ("ст. 6.1 УПК", "ст. 15 ГК", "ст. 75 УПК", "ст. 309 ГК")


def test_parse_court_separates_region_and_subject() -> None:
    parsed = parse_court(
        "Булунский судебный участок №7 (Республика Саха (Якутия)) - "
        "Административное Суть спора: 12.8 КоАП"
    )

    assert parsed["court_name"] == "Булунский судебный участок №7"
    assert parsed["region"] == "Республика Саха (Якутия)"
    assert parsed["court_kind"] == "Административное"
    assert parsed["subject"] == "12.8 КоАП"


def test_parse_page_reports_links() -> None:
    page = parse_page('<a href="/regular/doc/AbCd123456/">Карточка</a>')

    assert page.links == ("/regular/doc/AbCd123456/",)


def test_adapter_output_feeds_knowledge_bundle() -> None:
    document = _adapter().parse(fixture_response(url=DOC_URL, name="sudact_decision.html"))
    assert document is not None

    text = practice_text_from_document(document, "docs_00001")

    assert text is not None
    assert text.doc_ref == "docs_00001"
    assert text.court == "Судебный участок № 3"
    assert text.date.isoformat() == "2026-03-12"
    assert text.articles == ("ст. 15 ГК", "ст. 309 ГК")
    assert text.trust == "aggregator"
    assert text.region == "Ростовская область"


def test_unknown_date_keeps_text_out_of_index() -> None:
    """Без даты акт не попадает в индекс: реквизиты не подтверждены (раздел 11)."""
    html = (
        '<div class="b-justice">Судебный участок № 4 (Ростовская область)</div>'
        '<h1>Решение по делу № 2-99/2025</h1>'
        '<table><tr><td class="h-col1-inner3"><hr class="hr-h1">'
        "<p>" + "Текст акта без даты. " * 10 + "</p>"
        "</td></tr></table>"
    )
    document = _adapter().parse(fixture_response(url=DOC_URL, body=html))

    assert document is not None
    assert "date" not in document.requisites
    assert practice_text_from_document(document, "docs_00001") is None


def test_fixture_paths_exist() -> None:
    for name in ("sudact_index.html", "sudact_decision.html", "sudact_short.html"):
        assert (FIXTURES / name).is_file(), Path(name)
