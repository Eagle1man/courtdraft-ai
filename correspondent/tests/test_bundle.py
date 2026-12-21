"""Пакет знаний: тексты статей и актов для эмбеддингов контура А."""

from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

import exchange
from adapters.pravo import PravoAdapter
from bundle import (
    BundleError,
    BundleTooLarge,
    build_bundle,
    norms_from_document,
    practice_text_from_document,
)
from exchange import read_bundle, write_bundle
from manifest import build_manifest, make_stats
from models import DecisionTemplate, DocCandidate, NormText
from pravo_diff import anchor_hash, collect_fragments, normalize, seed_norm
from tests.helpers import FIXTURES, fixture_response

KEY = b"k" * 32
GENERATED_AT = datetime(2026, 12, 11, 6, 10, tzinfo=UTC)


def _norm_document() -> DocCandidate:
    adapter = PravoAdapter(fixture_index=FIXTURES / "pravo_index.html")
    document = adapter.parse(fixture_response(name="pravo_upk.html"))
    assert document is not None
    return document


def _practice_document() -> DocCandidate:
    return DocCandidate(
        url="https://vsrf.ru/document/0001",
        kind="practice",
        requisites={
            "title": "Кассационное определение Верховного Суда РФ № 5-УА26-12",
            "court": "Верховный Суд РФ",
            "instance": "кассация",
            "level": "кассация ВС",
            "date": "2026-11-18",
            "articles": ["ст. 75 УПК"],
            "region": "ЮФО",
        },
        text=(
            "Кассационное определение Верховного Суда РФ № 5-УА26-12\n"
            "Суд признал доказательство недопустимым и направил дело на новое рассмотрение."
        ),
        trust="official",
    )


def test_norms_from_document_hashes_fragments(db_path: Path) -> None:
    document = _norm_document()
    fragment = collect_fragments(document.text)["75"]

    texts = norms_from_document(db_path, document, ["ст. 75 УПК"], edition_as_of=date(2026, 3, 14))

    assert len(texts) == 1
    assert texts[0].ref == "ст. 75 УПК"
    assert texts[0].article == "75"
    assert texts[0].text == fragment
    assert texts[0].anchor_hash == anchor_hash(fragment)
    assert texts[0].source_url == document.url


def test_norms_from_document_skips_absent_articles(db_path: Path) -> None:
    texts = norms_from_document(
        db_path,
        _norm_document(),
        ["ст. 75 УПК", "ст. 158 УК", "ст. 199 УПК"],
    )

    assert [item.ref for item in texts] == ["ст. 75 УПК", "ст. 199 УПК"]


def test_norms_from_document_canonicalizes_ref(db_path: Path) -> None:
    texts = norms_from_document(db_path, _norm_document(), ["статья 75 УПК"])

    assert texts[0].ref == "ст. 75 УПК"


def test_norms_from_document_attaches_registry_edition(db_path: Path) -> None:
    document = _norm_document()
    fragment = collect_fragments(document.text)["75"]
    seed_norm(
        db_path,
        article="75",
        code="УПК",
        fragment=fragment,
        published_date=date(2018, 10, 30),
        in_force_from=date(2018, 10, 30),
        source_url=document.url,
    )

    texts = norms_from_document(db_path, document, ["ст. 75 УПК"])

    assert texts[0].edition_id == 1
    assert texts[0].in_force_from == date(2018, 10, 30)


def test_norms_from_document_rejects_practice_document(db_path: Path) -> None:
    with pytest.raises(BundleError):
        norms_from_document(db_path, _practice_document(), ["ст. 75 УПК"])


def test_practice_text_from_document() -> None:
    document = _practice_document()

    text = practice_text_from_document(document, "docs_00001")

    assert text is not None
    assert text.doc_ref == "docs_00001"
    assert text.content_hash == hashlib.sha256(
        normalize(document.text).encode("utf-8")
    ).hexdigest()
    assert text.court == "Верховный Суд РФ"
    assert text.region == "ЮФО"
    assert text.articles == ("ст. 75 УПК",)


def test_practice_text_without_requisites_is_skipped() -> None:
    document = _practice_document().model_copy(
        update={"requisites": {"title": "Кассационное определение № 5-УА26-12"}}
    )

    assert practice_text_from_document(document, "docs_00001") is None


def test_build_bundle_rejects_duplicate_refs(db_path: Path) -> None:
    texts = norms_from_document(db_path, _norm_document(), ["ст. 75 УПК"])

    with pytest.raises(ValidationError):
        build_bundle(
            package_id="pkg_week_2026-W50",
            generated_at=GENERATED_AT,
            norms=[texts[0], texts[0]],
        )


def test_build_bundle_enforces_size_limit(db_path: Path) -> None:
    texts = norms_from_document(db_path, _norm_document(), ["ст. 75 УПК"])

    with pytest.raises(BundleTooLarge):
        build_bundle(
            package_id="pkg_week_2026-W50",
            generated_at=GENERATED_AT,
            norms=texts,
            max_bytes=10,
        )


def test_bundle_roundtrip_through_exchange(db_path: Path, tmp_path: Path) -> None:
    norms = norms_from_document(db_path, _norm_document(), ["ст. 75 УПК"])
    practice = practice_text_from_document(_practice_document(), "docs_00001")
    assert practice is not None
    bundle = build_bundle(
        package_id="pkg_week_2026-W50",
        generated_at=GENERATED_AT,
        norms=norms,
        practice=[practice],
    )

    path = write_bundle(tmp_path, bundle, KEY)
    restored = read_bundle(path, KEY)

    assert path.name.endswith(".knowledge.json")
    assert restored == bundle


def test_tampered_bundle_is_rejected(db_path: Path, tmp_path: Path) -> None:
    norms = norms_from_document(db_path, _norm_document(), ["ст. 75 УПК"])
    bundle = build_bundle(
        package_id="pkg_week_2026-W50",
        generated_at=GENERATED_AT,
        norms=norms,
    )
    path = write_bundle(tmp_path, bundle, KEY)
    path.write_bytes(path.read_bytes().replace(b"pkg_week_2026-W50", b"pkg_week_2026-W51"))

    with pytest.raises(exchange.SignatureError):
        read_bundle(path, KEY)


def test_manifest_accepts_content_ref() -> None:
    manifest = build_manifest(
        package_id="pkg_week_2026-W50",
        generated_at=GENERATED_AT,
        results=[],
        stats=make_stats(fetched=0, new=0, duplicates=0, rejected=0),
        content_ref="pkg_week_2026-W50__20261211T061000+0300.knowledge.json",
    )

    assert manifest.content_ref is not None
    assert manifest.content_ref.endswith(".knowledge.json")


@pytest.mark.parametrize(
    "content_ref",
    ["../evil.knowledge.json", "/abs/evil.knowledge.json", "bundle.json", ".hidden.knowledge.json"],
)
def test_manifest_rejects_unsafe_content_ref(content_ref: str) -> None:
    with pytest.raises(ValidationError):
        build_manifest(
            package_id="pkg_week_2026-W50",
            generated_at=GENERATED_AT,
            results=[],
            stats=make_stats(fetched=0, new=0, duplicates=0, rejected=0),
            content_ref=content_ref,
        )


def test_norm_text_requires_https_source() -> None:
    with pytest.raises(ValidationError):
        NormText(
            ref="ст. 75 УПК",
            article="75",
            text="Статья 75. Недопустимые доказательства",
            anchor_hash="a" * 64,
            source_url="http://pravo.gov.ru/document/1",
        )


def test_practice_text_registered_in_exchange_module(tmp_path: Path) -> None:
    document = _practice_document()
    text = practice_text_from_document(document, "docs_00001")
    assert text is not None
    # Пакет без норм валиден: практика может быть единственным результатом.
    bundle = build_bundle(
        package_id="pkg_week_2026-W50",
        generated_at=GENERATED_AT,
        practice=[text],
    )
    path = write_bundle(tmp_path, bundle, KEY, name="pkg.knowledge.json")

    assert read_bundle(path, KEY).practice[0].doc_ref == "docs_00001"


def test_bundle_rejects_template_without_practice_text() -> None:
    template = DecisionTemplate(
        doc_ref="docs_00099",
        judge_key="jg_0123456789abcdef",
        kind="civil",
        sections=[],
        missing=(),
    )

    with pytest.raises(ValidationError):
        build_bundle(
            package_id="pkg_week_2026-W50",
            generated_at=GENERATED_AT,
            templates=[template],
        )
