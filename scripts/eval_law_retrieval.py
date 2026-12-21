"""Замер качества лексического поиска норм (BM25) на локальном корпусе.

Скрипт честно измеряет доступный на CPU режим: production-класс
`BM25Index` из `app.rag.retrieval` по чанкам корпуса `laws.jsonl`
(то же разбиение и тот же состав текста документа, что в
`backend/scripts/rebuild_laws_index.py` + `Retriever.index_bm25_from_store`).

Эмбеддинги не используются: локальная модель bge-m3 через Ollama на этой
машине недоступна, а mock-эмбеддинги не являются семантическими, поэтому
их метрики не выдаются за реальный dense-поиск.

Набор запросов строится из самого корпуса детерминированно:
случайная выборка N записей с фиксированным seed, запрос — `title`
(название статьи) без номера статьи, эталон — пара (code, article) этой
записи. recall@k — доля запросов, для которых эталонная статья попала
в первые k результатов (один эталон на запрос).

Дополнительно (если файл существует) считается вторичный замер на готовом
наборе `backend/data/eval/laws-retrieval-gk.jsonl` с той же выборкой seed.

Запуск из корня проекта:
    D:\\courtdraft-ai\\backend\\.venv\\Scripts\\python.exe scripts\\eval_law_retrieval.py
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_BACKEND_DIR = _PROJECT_ROOT / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.datasets.law_corpus import LawArticle, chunk_article
from app.rag.retrieval import BM25Index, Document

DEFAULT_CORPUS = (
    _PROJECT_ROOT
    / "artifacts"
    / "corpus"
    / "official-unverified"
    / "rag"
    / "laws.jsonl"
)
DEFAULT_PRIMARY_OUTPUT = _PROJECT_ROOT / "artifacts" / "retrieval_eval.json"
DEFAULT_REPORT_OUTPUT = _PROJECT_ROOT / "artifacts" / "retrieval_eval_report.md"
DEFAULT_SECONDARY_EVAL = _BACKEND_DIR / "data" / "eval" / "laws-retrieval-gk.jsonl"
DEFAULT_SAMPLE_SIZE = 300
DEFAULT_SEED = 42
TOP_K = 10
#: То же разбиение, что в backend/scripts/rebuild_laws_index.py.
CHUNK_MAX_CHARS = 1200
CHUNK_OVERLAP = 150
_PART_SUFFIX = re.compile(r"\s+ч\.\s*\d+\s*$")
_RF_SUFFIX = re.compile(r"\s+РФ$")


def load_corpus(path: Path) -> list[dict[str, Any]]:
    """Прочитать JSONL корпуса; битая строка — ошибка с номером строки."""
    if not path.exists():
        raise FileNotFoundError(f"corpus not found: {path}")
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"broken corpus line {line_no}: {exc.msg}") from exc
        if not isinstance(obj, dict):
            raise TypeError(f"broken corpus line {line_no}: expected object")
        for key in ("code", "article", "text"):
            if key not in obj:
                raise ValueError(f"broken corpus line {line_no}: missing {key!r}")
        rows.append(obj)
    return rows


def build_bm25_index(
    rows: Sequence[dict[str, Any]],
) -> tuple[BM25Index, dict[str, tuple[str, str]], set[tuple[str, str]], int]:
    """Собрать BM25-индекс так же, как production-индексатор норм.

    Возвращает индекс, карту chunk_id -> (code, article), множество
    проиндексированных пар (code, article) и число чанков.
    """
    index = BM25Index()
    documents: list[Document] = []
    chunk_meta: dict[str, tuple[str, str]] = {}
    indexed_articles: set[tuple[str, str]] = set()

    for row in rows:
        code = str(row.get("code", "")).strip()
        article_number = str(row.get("article", "")).strip()
        article = LawArticle(
            number=article_number,
            title=str(row.get("title", "")).strip(),
            text=str(row.get("text", "")),
            part=str(row.get("part", "")).strip(),
        )
        for chunk in chunk_article(
            article,
            code=code,
            max_chars=CHUNK_MAX_CHARS,
            overlap=CHUNK_OVERLAP,
        ):
            chunk_meta[chunk.chunk_id] = (chunk.code, chunk.article)
            indexed_articles.add((chunk.code, chunk.article))
            documents.append(
                Document(
                    chunk_id=chunk.chunk_id,
                    text=chunk.text,
                    document_id=chunk.code,
                    filename=f"Статья {chunk.article}. {chunk.title}",
                    document_type="LAW",
                )
            )
    index.add_many(documents)
    return index, chunk_meta, indexed_articles, len(documents)


def _first_relevant_rank(
    index: BM25Index,
    chunk_meta: dict[str, tuple[str, str]],
    query: str,
    expected_code: str,
    expected_article: str,
    *,
    top_k: int = TOP_K,
) -> int:
    results = index.search(query, limit=top_k)
    for rank, result in enumerate(results, start=1):
        ref = chunk_meta.get(result.embedding.chunk_id)
        if ref == (expected_code, expected_article):
            return rank
    return 0


def _metrics(ranks: Sequence[int]) -> dict[str, Any]:
    total = len(ranks)
    if total == 0:
        return {
            "sample_size": 0,
            "recall_at_1": 0.0,
            "recall_at_5": 0.0,
            "recall_at_10": 0.0,
            "mrr": 0.0,
            "found_count": 0,
        }
    hits = {k: sum(1 for rank in ranks if rank and rank <= k) for k in (1, 5, 10)}
    rr_sum = sum(1.0 / rank for rank in ranks if rank)
    return {
        "sample_size": total,
        "recall_at_1": round(hits[1] / total, 6),
        "recall_at_5": round(hits[5] / total, 6),
        "recall_at_10": round(hits[10] / total, 6),
        "mrr": round(rr_sum / total, 6),
        "found_count": sum(1 for rank in ranks if rank),
    }


def _by_code(
    samples: Sequence[dict[str, Any]],
    ranks: Sequence[int],
) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[int]] = {}
    for row, rank in zip(samples, ranks, strict=True):
        grouped.setdefault(str(row.get("code", "")), []).append(rank)
    return {code: _metrics(grouped[code]) for code in sorted(grouped)}


def _sample_pool(
    rows: Sequence[dict[str, Any]], indexed: set[tuple[str, str]]
) -> list[dict[str, Any]]:
    """Записи с непустым названием и хотя бы одним чанком в индексе."""
    return [
        row
        for row in rows
        if str(row.get("title", "")).strip()
        and (str(row.get("code", "")).strip(), str(row.get("article", "")).strip())
        in indexed
    ]


def evaluate_corpus_title_queries(
    rows: Sequence[dict[str, Any]],
    index: BM25Index,
    chunk_meta: dict[str, tuple[str, str]],
    indexed: set[tuple[str, str]],
    *,
    sample_size: int,
    seed: int,
) -> dict[str, Any]:
    pool = _sample_pool(rows, indexed)
    if sample_size > len(pool):
        raise ValueError(f"sample_size {sample_size} > доступного пула {len(pool)}")
    rng = random.Random(seed)
    sample = rng.sample(pool, sample_size)
    ranks: list[int] = []
    for row in sample:
        code = str(row["code"]).strip()
        article = str(row["article"]).strip()
        query = str(row["title"]).strip()
        ranks.append(_first_relevant_rank(index, chunk_meta, query, code, article))
    metrics = _metrics(ranks)
    return {
        **metrics,
        "seed": seed,
        "pool_size": len(pool),
        "by_code": _by_code(sample, ranks),
    }


def _normalize_eval_code(code: str) -> str:
    """«ГК РФ ч.2» -> «ГК»: в локальном корпусе коды без «РФ» и номера части."""
    cleaned = _PART_SUFFIX.sub("", code.strip())
    return _RF_SUFFIX.sub("", cleaned)


def evaluate_secondary_eval(
    eval_path: Path,
    index: BM25Index,
    chunk_meta: dict[str, tuple[str, str]],
    indexed: set[tuple[str, str]],
    *,
    sample_size: int,
    seed: int,
) -> dict[str, Any] | None:
    if not eval_path.exists():
        return None
    eval_rows: list[dict[str, Any]] = [
        json.loads(line)
        for line in eval_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    sample_size = min(sample_size, len(eval_rows))
    sample = random.Random(seed).sample(eval_rows, sample_size)
    ranks: list[int] = []
    covered_ranks: list[int] = []
    for row in sample:
        code = _normalize_eval_code(str(row["code"]))
        article = str(row["article"]).strip()
        covered = (code, article) in indexed
        rank = (
            _first_relevant_rank(index, chunk_meta, str(row["query"]), code, article)
            if covered
            else 0
        )
        ranks.append(rank)
        if covered:
            covered_ranks.append(rank)
    metrics = _metrics(ranks)
    covered_metrics = _metrics(covered_ranks)
    return {
        "dataset": str(eval_path).replace("\\", "/"),
        "seed": seed,
        "sample_size": metrics.pop("sample_size"),
        **metrics,
        "coverage_in_corpus": round(len(covered_ranks) / max(1, len(ranks)), 6),
        "covered_sample_size": len(covered_ranks),
        "covered_recall_at_1": covered_metrics["recall_at_1"],
        "covered_recall_at_5": covered_metrics["recall_at_5"],
        "covered_recall_at_10": covered_metrics["recall_at_10"],
        "covered_mrr": covered_metrics["mrr"],
    }


def _build_report_md(payload: dict[str, Any]) -> str:
    sec = payload.get("secondary_eval")
    sec_lines = ""
    if isinstance(sec, dict):
        sec_lines = (
            f"\n### Вторичный замер на готовом наборе\n\n"
            f"- Набор: `{sec['dataset']}`, выборка {sec['sample_size']} "
            f"(seed {sec['seed']}).\n"
            f"- Покрытие эталонных статей корпусом: {sec['coverage_in_corpus']:.3f} "
            f"({sec['covered_sample_size']} из {sec['sample_size']}).\n"
            f"- На всей выборке (непокрытые считаются промахом): "
            f"recall@1 {sec['recall_at_1']:.3f}, recall@5 {sec['recall_at_5']:.3f}, "
            f"recall@10 {sec['recall_at_10']:.3f}, MRR {sec['mrr']:.3f}.\n"
            f"- Только на покрытых эталонах ({sec['covered_sample_size']} запросов): "
            f"recall@1 {sec['covered_recall_at_1']:.3f}, "
            f"recall@5 {sec['covered_recall_at_5']:.3f}, "
            f"recall@10 {sec['covered_recall_at_10']:.3f}, "
            f"MRR {sec['covered_mrr']:.3f}.\n"
        )
    return (
        "# Замер качества поиска норм (retrieval eval)\n\n"
        f"- Дата: {payload['date']}\n"
        f"- Режим: `{payload['mode']}`\n"
        f"- Провайдер эмбеддингов: `{payload['provider']}`\n"
        f"- Корпус: `{payload['corpus']}` ({payload['corpus_rows']} записей, "
        f"{payload['indexed_chunks']} чанков)\n"
        f"- Выборка: {payload['sample_size']} (seed {payload['seed']})\n"
        f"- Длительность замера: {payload['duration_sec']} с\n\n"
        "## Методика\n\n"
        "1. Корпус `laws.jsonl` режется на чанки `chunk_article(max_chars=1200, "
        "overlap=150)` — как в `backend/scripts/rebuild_laws_index.py`.\n"
        "2. Индекс — production `BM25Index` из `app/rag/retrieval.py`; документ "
        "содержит текст чанка (заголовок статьи в текст BM25 не входит, как и в "
        "runtime `Retriever.index_bm25_from_store`).\n"
        "3. Запросы строятся из корпуса: случайная выборка записей с непустым "
        "названием и хотя бы одним чанком, `random.Random(seed).sample`; запрос — "
        "`title` без номера статьи; эталон — `(code, article)` этой записи.\n"
        "4. `recall@k` — доля запросов, где эталонная статья найдена в первых k "
        "выданных чанках (один эталон на запрос); `MRR` — среднее 1/rank первого "
        "попадания (0 при промахе).\n\n"
        "## Результаты\n\n"
        "| Метрика | Значение |\n|---|---:|\n"
        f"| recall@1 | {payload['recall_at_1']:.3f} |\n"
        f"| recall@5 | {payload['recall_at_5']:.3f} |\n"
        f"| recall@10 | {payload['recall_at_10']:.3f} |\n"
        f"| MRR | {payload['mrr']:.3f} |\n\n"
        "## Ограничения\n\n"
        "- Замерен только лексический BM25-режим. Реальная модель эмбеддингов "
        "(bge-m3 через Ollama) локально недоступна; mock-эмбеддинги не "
        "семантические и не выдаются за real-режим.\n"
        "- Запросы — названия статей из корпуса, а не перефразированные "
        "вопросы пользователя; BM25 не видит заголовок статьи, поэтому "
        "метрика отражает поиск по тексту чанка.\n"
        "- Готовый `artifacts/corpus/official-unverified/eval/laws_holdout.jsonl` "
        "(282 записи) целиком входит в основной корпус и не содержит запросов, "
        "поэтому как независимый набор запросов не использовался.\n"
        "- 3 записи корпуса не дают чанков (слишком короткий текст) и исключены "
        "из пула выборки; их число минимально и на метрику не влияет.\n"
        f"{sec_lines}\n"
        "## Воспроизведение\n\n"
        "```powershell\n"
        "$env:PYTHONUTF8=1\n"
        "D:\\courtdraft-ai\\backend\\.venv\\Scripts\\python.exe scripts\\eval_law_retrieval.py "
        f"--sample-size {payload['sample_size']} --seed {payload['seed']}\n"
        "```\n"
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--sample-size", type=int, default=DEFAULT_SAMPLE_SIZE)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--output", type=Path, default=DEFAULT_PRIMARY_OUTPUT)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT_OUTPUT)
    parser.add_argument(
        "--secondary-eval",
        type=Path,
        default=DEFAULT_SECONDARY_EVAL,
        help="Готовый eval-набор (если отсутствует — пропускается)",
    )
    parser.add_argument(
        "--secondary-sample-size", type=int, default=DEFAULT_SAMPLE_SIZE
    )
    parser.add_argument(
        "--skip-secondary",
        action="store_true",
        help="Не считать вторичный замер на готовом eval-наборе",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    started = time.perf_counter()
    rows = load_corpus(args.corpus)
    index, chunk_meta, indexed, chunk_count = build_bm25_index(rows)
    primary = evaluate_corpus_title_queries(
        rows,
        index,
        chunk_meta,
        indexed,
        sample_size=args.sample_size,
        seed=args.seed,
    )
    secondary = None
    if not args.skip_secondary:
        secondary = evaluate_secondary_eval(
            args.secondary_eval,
            index,
            chunk_meta,
            indexed,
            sample_size=args.secondary_sample_size,
            seed=args.seed,
        )

    duration = round(time.perf_counter() - started, 2)
    notes = (
        "Замерен только лексический BM25 (production BM25Index из app.rag.retrieval) "
        "на CPU. Реальная модель эмбеддингов (bge-m3 через Ollama) локально "
        "недоступна, .env отсутствует; mock-эмбеддинги не являются семантическими "
        "и не выдаются за real-режим. Чанкинг как в rebuild_laws_index.py "
        "(max_chars=1200, overlap=150). Запрос — title статьи без номера, эталон — "
        "(code, article). recall@k — доля запросов, где эталонная статья в top-k. "
        "laws_holdout.jsonl (282 записи) — подвыборка корпуса без запросов, "
        "как независимый набор не использовался."
    )
    payload: dict[str, Any] = {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "mode": "bm25_lexical",
        "provider": "none (BM25; embeddings unavailable locally)",
        "corpus": str(args.corpus).replace("\\", "/"),
        "corpus_rows": len(rows),
        "indexed_chunks": chunk_count,
        "sample_size": primary["sample_size"],
        "seed": args.seed,
        "recall_at_1": primary["recall_at_1"],
        "recall_at_5": primary["recall_at_5"],
        "recall_at_10": primary["recall_at_10"],
        "mrr": primary["mrr"],
        "duration_sec": duration,
        "notes": notes,
        "pool_size": primary["pool_size"],
        "by_code": primary["by_code"],
        "secondary_eval": secondary,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(
            _build_report_md(payload), encoding="utf-8", newline="\n"
        )

    print(f"corpus_rows: {len(rows)}")
    print(f"indexed_chunks: {chunk_count}")
    print(f"sample_size: {payload['sample_size']} (seed {args.seed})")
    print(f"recall@1:  {payload['recall_at_1']:.3f}")
    print(f"recall@5:  {payload['recall_at_5']:.3f}")
    print(f"recall@10: {payload['recall_at_10']:.3f}")
    print(f"MRR:       {payload['mrr']:.3f}")
    print(f"duration:  {duration:.2f}s")
    print(f"json:      {args.output}")
    if args.report is not None:
        print(f"report:    {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
