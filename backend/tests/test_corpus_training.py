"""Подготовка RAG-индекса и SFT-выборки: ответы только из источника."""

from __future__ import annotations

from scripts.build_corpus_rag import _law_chunks, _practice_embeddings
from scripts.build_sft_dataset import _law_pairs, _practice_pairs


class TestSftPairs:
    def test_law_answer_is_verbatim(self) -> None:
        rows = [
            {
                "code": "УК",
                "article": "105",
                "title": "Убийство",
                "text": "1. Дословный текст статьи.",
                "effective_from": "2026-08-15",
                "source": "http://actual.pravo.gov.ru/content/content.html#hash=x",
            }
        ]
        pairs = _law_pairs(rows)
        assert len(pairs) == 1
        assert pairs[0]["output"] == rows[0]["text"]
        assert "УК РФ, статья 105" in pairs[0]["input"]
        assert pairs[0]["provenance"]["article"] == "105"
        assert "pravo.gov.ru" in pairs[0]["provenance"]["source"]

    def test_empty_rows_skipped(self) -> None:
        assert _law_pairs([{"code": "УК", "article": "105", "text": ""}]) == []

    def test_practice_answer_is_masked_text(self) -> None:
        text = "Именем Российской Федерации. Гражданин <ФИО1> участвовал."
        pairs = _practice_pairs(
            [
                {
                    "id": "abc",
                    "text": text,
                    "case_kind": "criminal",
                    "case_ref": "hash",
                    "pii_tokens": ["<ФИО1>"],
                    "source": {"file": "decision.odt"},
                }
            ]
        )
        assert pairs[0]["output"] == text
        assert pairs[0]["provenance"]["case_ref"] == "hash"
        assert "Иванов" not in pairs[0]["output"]


class TestRagRecords:
    def test_law_chunks_keep_citation(self) -> None:
        chunks = _law_chunks(
            [
                {
                    "code": "УК",
                    "article": "105",
                    "title": "Убийство",
                    "part": "",
                    "text": "1. Текст нормы о убийстве и наказании. " * 40,
                }
            ]
        )
        assert chunks
        assert all(chunk.code == "УК" and chunk.article == "105" for chunk in chunks)
        assert all(chunk.chunk_id.startswith("УК:art105") for chunk in chunks)

    def test_short_article_kept_as_one_chunk(self) -> None:
        chunks = _law_chunks(
            [{"code": "УПК", "article": "1", "title": "Суд", "part": "", "text": "Короткая норма."}]
        )
        assert len(chunks) == 1
        assert chunks[0].text == "Короткая норма."

    def test_practice_embeddings_have_provenance(self) -> None:
        embeddings = _practice_embeddings(
            [
                {
                    "id": "abc",
                    "case_kind": "criminal",
                    "case_ref": "hash",
                    "text": "Обезличенный текст.",
                }
            ],
            dimension=8,
        )
        assert embeddings[0].document_type == "PRACTICE"
        assert embeddings[0].document_id == "hash"
        assert embeddings[0].chunk_id == "practice:abc:000"
        assert len(embeddings[0].vector) == 8
