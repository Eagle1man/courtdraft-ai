"""Тесты скрипта замера качества BM25-поиска норм (scripts/eval_law_retrieval.py)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "eval_law_retrieval.py"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("eval_law_retrieval_quality_script", _SCRIPT)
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
            "text": (
                "Убийство, то есть умышленное причинение смерти другому "
                "человеку, наказывается лишением свободы."
            ),
        },
        {
            "code": "УК",
            "article": "158",
            "title": "Кража",
            "text": (
                "Кража, то есть тайное хищение чужого имущества, "
                "наказывается штрафом либо лишением свободы."
            ),
        },
        {
            "code": "УК",
            "article": "999",
            "title": "Короткая статья",
            "text": "Слишком короткий текст.",
        },
    ]


def test_load_corpus_broken_line_raises(tmp_path: Path) -> None:
    script = _load_script()
    path = tmp_path / "bad.jsonl"
    path.write_text('{"code":"УК","article":"1","text":"ok"}\n{broken\n', encoding="utf-8")
    with pytest.raises(ValueError, match="broken corpus line 2"):
        script.load_corpus(path)


def test_load_corpus_non_object_line_raises(tmp_path: Path) -> None:
    script = _load_script()
    path = tmp_path / "bad.jsonl"
    path.write_text("[1, 2, 3]\n", encoding="utf-8")
    with pytest.raises(TypeError, match="broken corpus line 1"):
        script.load_corpus(path)


def test_title_query_eval_is_deterministic_and_hides_texts() -> None:
    script = _load_script()
    rows = _small_corpus()
    index, chunk_meta, indexed, chunk_count = script.build_bm25_index(rows)
    assert chunk_count >= 2

    first = script.evaluate_corpus_title_queries(
        rows, index, chunk_meta, indexed, sample_size=2, seed=7
    )
    second = script.evaluate_corpus_title_queries(
        rows, index, chunk_meta, indexed, sample_size=2, seed=7
    )
    assert first == second
    assert first["sample_size"] == 2
    assert first["pool_size"] == 2
    assert first["recall_at_5"] == 1.0
    assert first["mrr"] == 1.0
    assert "Кража" not in json.dumps(first, ensure_ascii=False)
    assert "Убийство" not in json.dumps(first, ensure_ascii=False)


def test_sample_size_larger_than_pool_raises() -> None:
    script = _load_script()
    rows = _small_corpus()
    index, chunk_meta, indexed, _ = script.build_bm25_index(rows)
    with pytest.raises(ValueError, match="доступного пула"):
        script.evaluate_corpus_title_queries(
            rows, index, chunk_meta, indexed, sample_size=5, seed=1
        )
