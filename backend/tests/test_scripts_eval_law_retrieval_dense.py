"""Тесты для scripts/eval_law_retrieval_dense.py."""

from __future__ import annotations

import asyncio
import importlib.util
import io
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

from app.config import EmbeddingProviderName, Settings
from app.embeddings.base import EmbeddingStatus
from app.embeddings.mock import MockEmbeddingProvider

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "eval_law_retrieval_dense.py"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("eval_law_retrieval_dense_script", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _small_corpus() -> list[dict[str, object]]:
    return [
        {
            "code": "УК",
            "article": "105",
            "title": "Убийство",
            "text": "Убийство, то есть умышленное причинение смерти другому человеку, наказывается лишением свободы.",
        },
        {
            "code": "УК",
            "article": "158",
            "title": "Кража",
            "text": "Кража, то есть тайное хищение чужого имущества, наказывается штрафом или лишением свободы.",
        },
        {
            "code": "ГПК",
            "article": "131",
            "title": "Форма и содержание искового заявления",
            "text": "Исковое заявление подается в суд в письменной форме и должно содержать обязательные сведения.",
        },
    ]


class _UnavailableProvider:
    name = "local"

    @property
    def status(self) -> EmbeddingStatus:
        return EmbeddingStatus.UNAVAILABLE

    @property
    def dimension(self) -> int:
        return 1024

    async def embed(self, texts: list[str]) -> list[list[float]]:
        raise AssertionError("embed() не должен вызываться для недоступного провайдера")

    async def health(self) -> bool:
        return False


def test_mock_provider_exits_nonzero_with_explicit_message(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    script = _load_script()
    corpus = tmp_path / "corpus.jsonl"
    corpus.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in _small_corpus()) + "\n",
        encoding="utf-8",
    )
    output = tmp_path / "dense.json"
    report = tmp_path / "dense.md"

    monkeypatch.setattr(script, "get_settings", lambda: Settings())
    monkeypatch.setattr(script, "build_embedding_provider", lambda _settings: MockEmbeddingProvider())

    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr)

    code = script.main(
        [
            "--corpus",
            str(corpus),
            "--sample-size",
            "2",
            "--seed",
            "42",
            "--output",
            str(output),
            "--report",
            str(report),
        ]
    )

    assert code != 0
    message = stderr.getvalue()
    assert "dense-поиск недоступен:" in message
    assert "mock" in message.lower()
    assert not output.exists()
    assert not report.exists()


def test_unavailable_provider_exits_nonzero_with_explicit_message(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    script = _load_script()
    corpus = tmp_path / "corpus.jsonl"
    corpus.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in _small_corpus()) + "\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(
        script,
        "get_settings",
        lambda: Settings(embedding_provider=EmbeddingProviderName.LOCAL),
    )
    monkeypatch.setattr(script, "build_embedding_provider", lambda _settings: _UnavailableProvider())

    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr)

    code = script.main(
        ["--corpus", str(corpus), "--sample-size", "2", "--seed", "42", "--output", str(tmp_path / "o.json")]
    )

    assert code != 0
    message = stderr.getvalue()
    assert "dense-поиск недоступен:" in message
    assert "недоступен" in message.lower()
    assert not (tmp_path / "o.json").exists()


def test_ensure_dense_provider_rejects_hash_fallback() -> None:
    script = _load_script()

    class _HashFallback:
        name = "hash-fallback"
        status = EmbeddingStatus.UNAVAILABLE
        dimension = 1024

        async def health(self) -> bool:
            return False

        async def embed(self, texts: list[str]) -> list[list[float]]:
            return [[0.0] * 1024 for _ in texts]

    with pytest.raises(script.DenseUnavailableError, match="dense-поиск|fallback"):
        asyncio.run(script.ensure_dense_provider(_HashFallback()))


def test_cosine_and_ranking_basic() -> None:
    script = _load_script()
    rows = _small_corpus()
    chunk_ids, texts, chunk_meta, indexed = script.build_chunk_index(rows)
    assert len(chunk_ids) == len(texts) == 3

    # Вектор запроса совпадает с первым чанком (УК ст.105), остальные дальше.
    vectors_by_article = {
        ("УК", "105"): [1.0, 0.0],
        ("УК", "158"): [0.0, 1.0],
        ("ГПК", "131"): [0.5, 0.5],
    }
    chunk_vectors = [vectors_by_article[chunk_meta[cid]] for cid in chunk_ids]
    query = [1.0, 0.0]
    rank = script._rank_dense(query, chunk_ids, chunk_vectors, chunk_meta, "УК", "105")
    assert rank == 1

    metrics = script._metrics([1, 2, 0, 5])
    assert metrics["sample_size"] == 4
    assert metrics["recall_at_1"] == 0.25
    assert metrics["recall_at_5"] == 0.75
    assert metrics["recall_at_10"] == 0.75
    assert metrics["found_count"] == 3
