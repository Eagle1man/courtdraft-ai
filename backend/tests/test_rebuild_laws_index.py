"""Тесты скрипта переиндексации корпуса норм (rebuild_laws_index.py)."""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import sys
from pathlib import Path

from app.config import EmbeddingProviderName, QdrantMode, Settings
from app.embeddings import build_embedding_provider
from app.rag.store import CollectionName, VectorStore

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "rebuild_laws_index.py"


def _module():
    spec = importlib.util.spec_from_file_location("rebuild_laws_index", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _settings() -> Settings:
    return Settings(
        app_env="development",
        qdrant_mode=QdrantMode.MEMORY,
        embedding_provider=EmbeddingProviderName.MOCK,
        embedding_dim=8,
    )


def _store() -> VectorStore:
    return VectorStore.from_settings(_settings())


def _corpus(path: Path, rows: list[dict[str, object]]) -> Path:
    corpus = path / "laws.jsonl"
    corpus.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )
    return corpus


def _row(
    *,
    code: str = "ГК РФ",
    article: str = "395",
    title: str = "Ответственность за неисполнение денежного обязательства",
    text: str = "За пользование чужими денежными средствами подлежат уплате проценты. Размер процентов определяется ключевой ставкой.",
    part: str = "",
    effective_from: str = "2024-01-01",
    effective_to: str | None = None,
    edition: str = "ред. 2024-01-01",
) -> dict[str, object]:
    return {
        "code": code,
        "article": article,
        "title": title,
        "text": text,
        "part": part,
        "effective_from": effective_from,
        "effective_to": effective_to,
        "edition": edition,
        "source_url": "https://pravo.gov.ru/proxy/ips/?doc=1",
        "source": {"locator": "art:" + article},
    }


def _run(module, args: argparse.Namespace, *, settings: Settings | None = None, store: VectorStore | None = None):
    return asyncio.run(module.run_rebuild(args, settings=settings or _settings(), store=store))


class TestRebuildLawsIndex:
    def test_corpus_to_index(self, tmp_path: Path) -> None:
        module = _module()
        corpus = _corpus(
            tmp_path,
            [
                _row(),
                _row(
                    article="309",
                    title="Общие положения",
                    text="Обязательства должны исполняться надлежащим образом. Односторонний отказ не допускается.",
                ),
            ],
        )
        store = _store()
        args = module._parser().parse_args(["--corpus", str(corpus), "--mode", "memory"])
        report = _run(module, args, store=store)
        assert report["counts"]["corpus_rows"] == 2
        assert report["counts"]["corpus_articles"] == 2
        assert report["counts"]["expected_chunks"] >= 2
        assert report["counts"]["written_chunks"] == report["counts"]["expected_chunks"]
        assert report["counts"]["collection_points_after"] == report["counts"]["expected_chunks"]

    def test_repeat_does_not_duplicate(self, tmp_path: Path) -> None:
        module = _module()
        corpus = _corpus(
            tmp_path,
            [
                _row(),
                _row(
                    article="309",
                    title="Общие положения",
                    text="Обязательства должны исполняться надлежащим образом. Односторонний отказ не допускается.",
                ),
            ],
        )
        store = _store()
        args = module._parser().parse_args(["--corpus", str(corpus), "--mode", "memory"])
        first = _run(module, args, store=store)
        second = _run(module, args, store=store)
        assert first["counts"]["collection_points_after"] == second["counts"]["collection_points_after"]
        assert second["counts"]["collection_points_after"] == first["counts"]["expected_chunks"]

    def test_verify_matches(self, tmp_path: Path) -> None:
        module = _module()
        corpus = _corpus(tmp_path, [_row()])
        store = _store()
        args = module._parser().parse_args(["--corpus", str(corpus), "--mode", "memory", "--verify"])
        report = _run(module, args, store=store)
        assert report["verify"]["enabled"] is True
        assert report["verify"]["mismatch"] is False

    def test_verify_mismatch(self, tmp_path: Path) -> None:
        module = _module()
        corpus = _corpus(
            tmp_path,
            [
                _row(),
                _row(
                    article="309",
                    title="Общие положения",
                    text="Обязательства должны исполняться надлежащим образом. Односторонний отказ не допускается.",
                ),
            ],
        )
        store = _store()
        # Пустой store => 0 точек, verify сравнивает с expected.
        args = module._parser().parse_args(
            ["--corpus", str(corpus), "--mode", "memory", "--dry-run", "--verify"]
        )
        report = _run(module, args, store=store)
        assert report["verify"]["mismatch"] is True
        assert report["counts"]["expected_chunks"] >= 2
        assert report["counts"]["collection_points_after"] == 0

    def test_dry_run_writes_nothing(self, tmp_path: Path) -> None:
        module = _module()
        corpus = _corpus(tmp_path, [_row()])
        store = _store()
        args = module._parser().parse_args(["--corpus", str(corpus), "--mode", "memory", "--dry-run"])
        report = _run(module, args, store=store)
        assert report["dry_run"] is True
        assert report["counts"]["written_chunks"] == 0
        assert store.stats(CollectionName.LAWS.value).exists is False

    def test_broken_line_returns_input_error(self, tmp_path: Path) -> None:
        module = _module()
        corpus = tmp_path / "laws.jsonl"
        corpus.write_text('{"code":"ГК РФ","article":"1","text":"ok"}\n{broken\n', encoding="utf-8")
        code = module.main(["--corpus", str(corpus), "--mode", "memory"])
        assert code == 2

    def test_empty_corpus_returns_input_error(self, tmp_path: Path) -> None:
        module = _module()
        corpus = tmp_path / "laws.jsonl"
        corpus.write_text("\n\n", encoding="utf-8")
        code = module.main(["--corpus", str(corpus), "--mode", "memory"])
        assert code == 2

    def test_recreate_clears_old_points(self, tmp_path: Path) -> None:
        module = _module()
        corpus = _corpus(tmp_path, [_row()])
        store = _store()

        args = module._parser().parse_args(["--corpus", str(corpus), "--mode", "memory"])
        first = _run(module, args, store=store)
        assert first["counts"]["collection_points_after"] > 0

        extra = module.LawChunk(
            chunk_id="GK:art999:000",
            code="ГК РФ",
            article="999",
            title="Лишняя",
            part="",
            text="Лишняя норма для проверки recreate.",
            order=0,
        )
        embedder = build_embedding_provider(_settings())
        asyncio.run(module.index_law_chunks(store, embedder, [extra]))
        points_with_extra = store.stats(CollectionName.LAWS.value).points
        assert points_with_extra == first["counts"]["collection_points_after"] + 1

        args2 = module._parser().parse_args(
            ["--corpus", str(corpus), "--mode", "memory", "--recreate"]
        )
        second = _run(module, args2, store=store)
        assert second["counts"]["collection_points_after"] == first["counts"]["expected_chunks"]
        assert store.stats(CollectionName.LAWS.value).points == first["counts"]["expected_chunks"]

    def test_report_has_no_norm_texts(self, tmp_path: Path) -> None:
        module = _module()
        secret = "СЕКРЕТНЫЙ_ТЕКСТ_НОРМЫ"
        corpus = _corpus(tmp_path, [_row(text=secret + " Достаточно длинный текст нормы для чанка.")])
        report_path = tmp_path / "report.json"
        code = module.main(
            [
                "--corpus",
                str(corpus),
                "--mode",
                "memory",
                "--dry-run",
                "--report",
                str(report_path),
            ]
        )
        assert code == 0
        payload = report_path.read_text(encoding="utf-8")
        assert secret not in payload
        report = json.loads(payload)
        assert report["counts"]["corpus_rows"] == 1
        assert "issues" in report
        assert report["verify"]["enabled"] is False

    def test_missing_file_returns_code_2(self, tmp_path: Path) -> None:
        module = _module()
        missing = tmp_path / "nope.jsonl"
        code = module.main(["--corpus", str(missing), "--mode", "memory"])
        assert code == 2

    def test_verify_mismatch_returns_code_3(self, tmp_path: Path) -> None:
        module = _module()
        corpus = _corpus(tmp_path, [_row()])
        code = module.main(["--corpus", str(corpus), "--mode", "memory", "--dry-run", "--verify"])
        assert code == 3

    def test_missing_required_field_returns_code_2(self, tmp_path: Path) -> None:
        module = _module()
        corpus = tmp_path / "laws.jsonl"
        corpus.write_text(json.dumps({"code": "ГК РФ", "article": "1"}) + "\n", encoding="utf-8")
        code = module.main(["--corpus", str(corpus), "--mode", "memory"])
        assert code == 2

    def test_dry_run_does_not_create_collection(self, tmp_path: Path) -> None:
        module = _module()
        corpus = _corpus(tmp_path, [_row()])
        store = _store()
        args = module._parser().parse_args(["--corpus", str(corpus), "--mode", "memory", "--dry-run"])
        report = _run(module, args, store=store)
        assert report["counts"]["written_chunks"] == 0
        assert store.stats(CollectionName.LAWS.value).exists is False
