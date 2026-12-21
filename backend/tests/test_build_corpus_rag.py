"""Подготовка корпуса: чанкование практики перед эмбеддингом."""

from __future__ import annotations

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "build_corpus_rag.py"


def _module() -> object:
    spec = importlib.util.spec_from_file_location("build_corpus_rag", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestPracticeSplit:
    def test_short_text_unchanged(self) -> None:
        module = _module()
        split = module._split_text("Постановление Пленума о практике")  # type: ignore[attr-defined]
        assert split == ["Постановление Пленума о практике"]

    def test_empty_text(self) -> None:
        module = _module()
        assert module._split_text("   ") == []  # type: ignore[attr-defined]

    def test_long_text_is_chunked_with_overlap(self) -> None:
        module = _module()
        text = " ".join(f"слово{index}" for index in range(1200))
        parts = module._split_text(text, max_chars=200, overlap=50)  # type: ignore[attr-defined]
        assert len(parts) > 1
        assert all(len(part) <= 200 for part in parts)
        # Перекрытие: конец одного пассажа есть начало следующего.
        assert parts[0][-40:] in parts[1]

    def test_records_keep_provenance(self) -> None:
        module = _module()
        records = module._practice_embeddings(  # type: ignore[attr-defined]
            [
                {
                    "id": "p1",
                    "case_ref": "2-1/2026",
                    "case_kind": "criminal",
                    "court": "Верховный Суд РФ",
                    "text": "Постановление Пленума " + "текст " * 400,
                }
            ],
            dimension=8,
        )
        assert len(records) > 1
        assert {item.chunk_id for item in records} == {
            f"practice:p1:{index:03d}" for index in range(len(records))
        }
        assert all(item.court == "Верховный Суд РФ" for item in records)
        assert all(item.category == "criminal" for item in records)
        assert all(item.document_id == "2-1/2026" for item in records)


class TestPracticeMetadata:
    def test_explicit_metadata_reaches_payload(self) -> None:
        module = _module()
        records = module._practice_embeddings(  # type: ignore[attr-defined]
            [
                {
                    "id": "p1",
                    "case_ref": "2-1/2024",
                    "case_kind": "civil",
                    "court": "Суд",
                    "decision_date": "2024-03-12",
                    "text": "Решение суда.",
                    "official": True,
                    "kind": "CONTRA",
                    "instance": "кассация",
                    "region": "Республика Татарстан",
                    "composition": "коллегиально",
                    "outcome": "отклонено",
                    "summary": "Суд отказал.",
                    "quote": "В иске отказано.",
                }
            ],
            dimension=8,
        )

        metadata = records[0].metadata
        assert metadata["official"] is True
        assert metadata["kind"] == "CONTRA"
        assert metadata["instance"] == "кассация"
        assert metadata["region"] == "Республика Татарстан"
        assert metadata["composition"] == "коллегиально"
        assert metadata["outcome"] == "отклонено"
        assert metadata["summary"] == "Суд отказал."
        assert metadata["quote"] == "В иске отказано."
        assert metadata["case_ref"] == "2-1/2024"
        assert metadata["decision_date"] == "2024-03-12"
        assert metadata["year"] == 2024

    def test_official_and_kind_are_not_inferred(self) -> None:
        module = _module()
        records = module._practice_embeddings(  # type: ignore[attr-defined]
            [
                {
                    "id": "p2",
                    "case_ref": "2-2/2024",
                    "case_kind": "civil",
                    "court": "Верховный Суд РФ",
                    "decision_date": "12.03.2024",
                    "text": "Решение суда.",
                }
            ],
            dimension=8,
        )

        metadata = records[0].metadata
        assert "official" not in metadata
        assert "kind" not in metadata
        # Год — прямое чтение даты, а не вывод о характере практики.
        assert metadata["year"] == 2024
