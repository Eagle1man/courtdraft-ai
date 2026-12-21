"""Case number preservation in practice bundles (case_no)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from adapters.http import AdapterRunResult
from bundle import build_bundle, practice_text_from_document
from exchange import read_bundle, write_bundle
from harvest import HarvestConfig, run_harvest
from models import DocCandidate, KnowledgeBundle, PracticeText

KEY = b"k" * 32
GENERATED_AT = datetime(2026, 12, 11, 6, 10, tzinfo=UTC)
NOW = datetime(2026, 12, 11, 10, 0, tzinfo=UTC)


def _candidate(
    *, case_no: str | None = "2-123/2026", url: str = "https://vsrf.ru/doc/1"
) -> DocCandidate:
    requisites: dict[str, object] = {
        "title": "Определение суда по делу 2-123/2026",
        "court": "Верховный Суд РФ",
        "instance": "кассация",
        "level": "кассация ВС",
        "date": "2026-11-18",
        "articles": ["ст. 75 УПК"],
        "region": "ЮФО",
    }
    if case_no is not None:
        requisites["case_no"] = case_no
    return DocCandidate(
        url=url,
        kind="practice",
        requisites=requisites,
        text="Определение суда. Суд рассмотрел материалы дела и вынес решение.",
        trust="official",
    )


def test_practice_text_roundtrip_with_case_no(tmp_path: Path) -> None:
    doc = _candidate(case_no="2-123/2026")
    item = practice_text_from_document(doc, "docs_00001")
    assert item is not None
    assert item.case_no == "2-123/2026"

    bundle = build_bundle(package_id="pkg_case_1", generated_at=GENERATED_AT, practice=[item])
    path = write_bundle(tmp_path, bundle, KEY)
    restored = read_bundle(path, KEY)

    assert restored.practice[0].case_no == "2-123/2026"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["practice"][0]["case_no"] == "2-123/2026"


def test_practice_text_roundtrip_without_case_no(tmp_path: Path) -> None:
    doc = _candidate(case_no=None)
    item = practice_text_from_document(doc, "docs_00001")
    assert item is not None
    assert item.case_no is None

    bundle = build_bundle(package_id="pkg_case_2", generated_at=GENERATED_AT, practice=[item])
    path = write_bundle(tmp_path, bundle, KEY)
    restored = read_bundle(path, KEY)

    assert restored.practice[0].case_no is None


def test_old_json_without_case_no_field_reads() -> None:
    old_payload = {
        "doc_ref": "docs_00001",
        "content_hash": "a" * 64,
        "title": "Определение суда по делу 2-123/2026",
        "text": "Суд рассмотрел материалы дела.",
        "source_url": "https://vsrf.ru/doc/1",
        "court": "Верховный Суд РФ",
        "instance": "кассация",
        "date": "2026-11-18",
        "level": "кассация ВС",
        "trust": "official",
        "articles": ["ст. 75 УПК"],
        "region": "ЮФО",
        "judge_key": None,
    }
    item = PracticeText.model_validate(old_payload)
    assert item.case_no is None
    assert item.doc_ref == "docs_00001"


def test_practice_text_from_document_fills_case_no() -> None:
    doc = _candidate(case_no="А40-12345/2025")
    item = practice_text_from_document(doc, "docs_00007")

    assert item is not None
    assert item.case_no == "А40-12345/2025"
    assert item.doc_ref == "docs_00007"


def test_practice_text_from_document_empty_case_no_becomes_none() -> None:
    doc = _candidate(case_no="   ")
    item = practice_text_from_document(doc, "docs_00001")

    assert item is not None
    assert item.case_no is None


def test_practice_text_from_document_case_ref_fallback() -> None:
    requisites: dict[str, object] = {
        "title": "Определение суда по делу 2-123/2026",
        "court": "Верховный Суд РФ",
        "instance": "кассация",
        "level": "кассация ВС",
        "date": "2026-11-18",
        "articles": ["ст. 75 УПК"],
        "region": "ЮФО",
        "case_ref": "2-555/2024",
    }
    doc = DocCandidate(
        url="https://vsrf.ru/doc/2",
        kind="practice",
        requisites=requisites,
        text="Определение суда. Суд рассмотрел материалы дела и вынес решение.",
        trust="official",
    )
    item = practice_text_from_document(doc, "docs_00001")

    assert item is not None
    assert item.case_no == "2-555/2024"


class _FakeAdapter:
    domain = "fake.example"

    def __init__(self, url: str, candidate: DocCandidate) -> None:
        self._url = url
        self._candidate = candidate

    def discover(self) -> list[str]:
        return [self._url]

    def fetch_and_parse(self, url: str) -> AdapterRunResult:
        return AdapterRunResult(status="ok", reason="parsed", items=(self._candidate,))


def test_harvest_fills_case_no_in_bundle(tmp_path: Path) -> None:
    url = "https://vsrf.ru/documents/act-1001/"
    doc = _candidate(case_no="5-КГ25-100", url=url)
    adapter = _FakeAdapter(url, doc)

    report = run_harvest(HarvestConfig(exchange=tmp_path, adapters=[adapter], now=NOW))

    assert report.package_path is not None
    bundle = KnowledgeBundle.model_validate_json(
        Path(report.package_path).read_text(encoding="utf-8")
    )
    assert len(bundle.practice) == 1
    assert bundle.practice[0].case_no == "5-КГ25-100"
    # case_no must not replace doc_ref identity
    assert bundle.practice[0].doc_ref == "docs_00001"
