"""Регрессия: повторное добавление chunk_id не должно раздувать df в BM25."""

from __future__ import annotations

from app.rag.retrieval import BM25Index, Document


def _df_snapshot(index: BM25Index) -> dict[str, int]:
    # Снимок только ненулевых счётчиков: так сравнение не зависит от того,
    # хранит ли Counter нулевые ключи.
    return {term: count for term, count in index._df.items() if count != 0}


class TestBM25IdempotentAdd:
    def test_add_same_document_twice_keeps_len_and_df(self) -> None:
        doc = Document(chunk_id="c1", text="оплата произведена по договору")

        once = BM25Index()
        once.add(doc)

        twice = BM25Index()
        twice.add(doc)
        twice.add(doc)

        assert len(twice) == len(once)
        assert _df_snapshot(twice) == _df_snapshot(once)

    def test_readd_with_changed_text_removes_old_terms_from_df(self) -> None:
        index = BM25Index()
        index.add(Document(chunk_id="c1", text="альфа бета"))
        index.add(Document(chunk_id="c1", text="гамма дельта"))

        df = _df_snapshot(index)
        assert "альфа" not in df
        assert "бета" not in df
        assert df.get("гамма") == 1
        assert df.get("дельта") == 1

    def test_add_many_twice_matches_single_add_many(self) -> None:
        docs = [
            Document(chunk_id="c1", text="договор поставки товара"),
            Document(chunk_id="c2", text="оплата по договору подтверждена"),
            Document(chunk_id="c3", text="неустойка за просрочку поставки"),
        ]

        once = BM25Index()
        once.add_many(docs)

        twice = BM25Index()
        twice.add_many(docs)
        twice.add_many(docs)

        assert len(twice) == len(once)
        assert _df_snapshot(twice) == _df_snapshot(once)

    def test_search_ranking_same_after_repeated_add(self) -> None:
        docs = [
            Document(chunk_id="c1", text="оплата по договору произведена"),
            Document(chunk_id="c2", text="договор поставки заключён"),
            Document(chunk_id="c3", text="оплата неустойки по договору"),
        ]

        once = BM25Index()
        once.add_many(docs)

        twice = BM25Index()
        twice.add_many(docs)
        twice.add_many(docs)
        twice.add(Document(chunk_id="c1", text="оплата по договору произведена"))

        query = "оплата договору"
        ranking_once = [(hit.chunk_id, hit.score) for hit in once.search(query, limit=10)]
        ranking_twice = [(hit.chunk_id, hit.score) for hit in twice.search(query, limit=10)]

        assert ranking_twice == ranking_once

    def test_removed_term_counter_is_not_negative(self) -> None:
        index = BM25Index()
        index.add(Document(chunk_id="c1", text="уникальный термин сохраняется"))
        index.add(Document(chunk_id="c1", text="полностью другой текст"))

        assert index._df.get("уникальный", 0) >= 0
        assert index._df.get("термин", 0) >= 0
        assert index._df.get("сохраняется", 0) >= 0
        assert "уникальный" not in _df_snapshot(index)
        assert "термин" not in _df_snapshot(index)
        assert "сохраняется" not in _df_snapshot(index)
