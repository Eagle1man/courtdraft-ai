"""Профиль судьи: разбор актов, пометка ключом, пакет с каркасом решения."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from adapters.sudact import SudactAdapter
from adapters.sudact_judge import SudactJudgeAdapter
from bundle import BundleError, build_bundle, practice_text_from_document
from decision_template import build_template
from exchange import read_bundle, write_bundle
from judge_practice import JudgePracticeError, select_relevant
from tests.helpers import FIXTURES, fixture_response

KEY = "jg_0123456789abcdef"
ENC_KEY = b"k" * 32
JUDGE_URL = "https://sudact.ru/regular/doc/JdA111111/"
GENERATED_AT = datetime(2026, 12, 11, 6, 10, tzinfo=UTC)


def _adapter() -> SudactJudgeAdapter:
    return SudactJudgeAdapter(
        judge_key=KEY,
        fixture_index=FIXTURES / "sudact_judge.html",
    )


def test_discover_returns_judge_cards() -> None:
    urls = _adapter().discover()

    assert urls == [
        "https://sudact.ru/regular/doc/JdA111111/",
        "https://sudact.ru/regular/doc/JdB222222/",
        "https://sudact.ru/regular/doc/JdC333333/",
    ]


def test_parse_tags_document_with_judge_key() -> None:
    document = _adapter().parse(
        fixture_response(url=JUDGE_URL, name="sudact_civil_decision.html")
    )

    assert document is not None
    assert document.trust == "aggregator"
    assert document.requisites["judge_key"] == KEY
    assert document.requisites["court"] == "Ленинский районный суд г. Ростова-на-Дону"
    assert document.requisites["case_no"] == "2-4567/2025"


def test_base_adapter_does_not_tag_judge() -> None:
    adapter = SudactAdapter(fixture_index=FIXTURES / "sudact_judge.html")
    document = adapter.parse(
        fixture_response(url=JUDGE_URL, name="sudact_civil_decision.html")
    )

    assert document is not None
    assert "judge_key" not in document.requisites


def test_invalid_judge_key_fails_closed() -> None:
    adapter = SudactJudgeAdapter(
        judge_key="судья-иванов",
        fixture_index=FIXTURES / "sudact_judge.html",
    )
    with pytest.raises(JudgePracticeError):
        adapter.parse(fixture_response(url=JUDGE_URL, name="sudact_civil_decision.html"))


def test_judge_cases_are_selected_by_norm_overlap() -> None:
    document = _adapter().parse(
        fixture_response(url=JUDGE_URL, name="sudact_civil_decision.html")
    )
    assert document is not None
    text = practice_text_from_document(document, "docs_00001")
    assert text is not None

    selected = select_relevant([text], ["ст. 309 ч.1 ГК"])

    assert len(selected) == 1
    assert selected[0][1] == 1
    assert selected[0][0].judge_key == KEY


def test_bundle_with_template_roundtrip(tmp_path: Path) -> None:
    document = _adapter().parse(
        fixture_response(url=JUDGE_URL, name="sudact_civil_decision.html")
    )
    assert document is not None
    text = practice_text_from_document(document, "docs_00001")
    assert text is not None
    template = build_template(document, "docs_00001", judge_key=KEY)

    bundle = build_bundle(
        package_id="pkg_week_2026-W50",
        generated_at=GENERATED_AT,
        practice=[text],
        templates=[template],
    )
    path = write_bundle(tmp_path, bundle, ENC_KEY)
    restored = read_bundle(path, ENC_KEY)

    assert restored.practice[0].judge_key == KEY
    assert restored.templates[0].kind == "civil"
    assert restored.templates[0].sections[0].name == "header"


def test_template_offsets_point_into_shipped_text() -> None:
    document = _adapter().parse(
        fixture_response(url=JUDGE_URL, name="sudact_civil_decision.html")
    )
    assert document is not None
    text = practice_text_from_document(document, "docs_00001")
    assert text is not None
    template = build_template(document, "docs_00001", judge_key=KEY)

    facts = next(section for section in template.sections if section.name == "facts")
    assert text.text[facts.start :].startswith("УСТАНОВИЛ")


def test_practice_text_rejects_invalid_judge_key() -> None:
    document = _adapter().parse(
        fixture_response(url=JUDGE_URL, name="sudact_civil_decision.html")
    )
    assert document is not None
    broken = document.model_copy(
        update={"requisites": {**document.requisites, "judge_key": "bad"}}
    )
    with pytest.raises(BundleError):
        practice_text_from_document(broken, "docs_00001")
