"""Оценка качества поиска норм (RAG) на корпусе.

Строит in-memory индекс из корпуса тем же механизмом, что приложение
(`index_law_chunks` + `VectorStore` + mock-эмбеддинги), выполняет запросы
из JSONL и считает hit@1/hit@k/MRR/долю пустых. Без сети, без Ollama.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from qdrant_client import QdrantClient  # noqa: E402

from app.datasets.law_corpus import LawArticle, LawChunk, chunk_article  # noqa: E402
from app.embeddings.mock import MockEmbeddingProvider  # noqa: E402
from app.rag.laws import index_law_chunks, search_laws  # noqa: E402
from app.rag.store import SearchFilters, VectorStore  # noqa: E402

DEFAULT_CORPUS = (
    Path(__file__).resolve().parents[2]
    / "artifacts"
    / "corpus"
    / "official-unverified"
    / "rag"
    / "laws.jsonl"
)
DEFAULT_DIM = 384
_ARTICLE_FROM_CHUNK = re.compile(r":art([^:]+):")
_ARTICLE_FROM_FILENAME = re.compile(r"Статья\s+(\S+?)(?:\.|\s|$)")


@dataclass(frozen=True)
class QueryCase:
    """Один запрос оценки."""

    id: str
    text: str
    expect_code: str
    expect_article: str
    group: str
    branch: str
    expect_absent: bool
    filters_raw: dict[str, Any] | None


def _iso_date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _law_chunks_from_rows(rows: Sequence[dict[str, Any]]) -> list[LawChunk]:
    """Тот же механизм, что build_corpus_rag._law_chunks: чанкинг + даты редакции."""
    chunks: list[LawChunk] = []
    for row in rows:
        code = str(row["code"])
        article = LawArticle(
            number=str(row["article"]),
            title=str(row.get("title", "")),
            part=str(row.get("part", "")),
            text=str(row.get("text", "")),
        )
        pieces = chunk_article(article, code=code, max_chars=1800, overlap=180)
        if not pieces:
            pieces = [
                LawChunk(
                    chunk_id=f"{code}:art{row['article']}:0",
                    code=code,
                    article=str(row["article"]),
                    title=article.title,
                    part=article.part,
                    text=article.text,
                    order=0,
                )
            ]
        effective_from = _iso_date(row.get("effective_from"))
        effective_to = _iso_date(row.get("effective_to"))
        chunks.extend(
            LawChunk(
                chunk_id=piece.chunk_id,
                code=piece.code,
                article=piece.article,
                title=piece.title,
                part=piece.part,
                text=piece.text,
                order=piece.order,
                effective_from=effective_from,
                effective_to=effective_to,
            )
            for piece in pieces
        )
    return chunks


def load_corpus(path: Path) -> list[dict[str, Any]]:
    """Прочитать корпус JSONL. Битая строка — ошибка с номером строки."""
    if not path.exists():
        raise FileNotFoundError(f"corpus not found: {path}")
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"broken corpus line {line_no}: {exc.msg}") from exc
        if not isinstance(obj, dict):
            raise ValueError(f"broken corpus line {line_no}: expected object")
        for key in ("code", "article", "text"):
            if key not in obj:
                raise ValueError(f"broken corpus line {line_no}: missing {key!r}")
        rows.append(obj)
    return rows


def load_queries(path: Path) -> list[QueryCase]:
    """Прочитать запросы JSONL."""
    if not path.exists():
        raise FileNotFoundError(f"queries not found: {path}")
    cases: list[QueryCase] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"broken query line {line_no}: {exc.msg}") from exc
        if not isinstance(obj, dict):
            raise ValueError(f"broken query line {line_no}: expected object")
        try:
            cases.append(
                QueryCase(
                    id=str(obj["id"]),
                    text=str(obj["text"]),
                    expect_code=str(obj["expect_code"]),
                    expect_article=str(obj["expect_article"]),
                    group=str(obj.get("group", "unknown")),
                    branch=str(obj.get("branch", obj.get("group", "unknown"))),
                    expect_absent=bool(obj.get("expect_absent", False)),
                    filters_raw=(
                        obj.get("filters") if isinstance(obj.get("filters"), dict) else None
                    ),
                )
            )
        except KeyError as exc:
            raise ValueError(f"broken query line {line_no}: missing {exc.args[0]!r}") from exc
    return cases


def _parse_article(result: Any) -> str:
    chunk_id = str(result.embedding.chunk_id)
    match = _ARTICLE_FROM_CHUNK.search(chunk_id)
    if match:
        return match.group(1)
    filename = str(result.embedding.filename or "")
    match = _ARTICLE_FROM_FILENAME.search(filename)
    if match:
        return match.group(1).rstrip(".")
    return ""


def _actual_ref(result: Any) -> dict[str, str]:
    return {
        "code": str(result.embedding.document_id),
        "article": _parse_article(result),
    }


def _filters_from_raw(raw: dict[str, Any] | None) -> SearchFilters | None:
    if not raw:
        return None
    effective_on = _iso_date(raw.get("effective_on"))
    return SearchFilters(
        case_id=raw.get("case_id"),
        document_id=raw.get("document_id"),
        document_type=raw.get("document_type"),
        court=raw.get("court"),
        category=raw.get("category"),
        instance=raw.get("instance"),
        region=raw.get("region"),
        composition=raw.get("composition"),
        year=raw.get("year"),
        official=raw.get("official"),
        kind=raw.get("kind"),
        effective_on=effective_on,
    )


def _is_hit(actual: dict[str, str], case: QueryCase) -> bool:
    return actual["code"] == case.expect_code and actual["article"] == case.expect_article


def _empty_metrics() -> dict[str, Any]:
    return {
        "total": 0,
        "hit_at_1": 0.0,
        "hit_at_k": 0.0,
        "mrr": 0.0,
        "no_result_rate": 0.0,
        "no_result_count": 0,
    }


def _finalize_metrics(
    total: int, hit1: int, hitk: int, rr_sum: float, no_result: int
) -> dict[str, Any]:
    if total == 0:
        return _empty_metrics()
    return {
        "total": total,
        "hit_at_1": round(hit1 / total, 6),
        "hit_at_k": round(hitk / total, 6),
        "mrr": round(rr_sum / total, 6),
        "no_result_rate": round(no_result / total, 6),
        "no_result_count": no_result,
    }


async def evaluate(
    *,
    corpus_rows: Sequence[dict[str, Any]],
    cases: Sequence[QueryCase],
    top_k: int = 5,
    dimension: int = DEFAULT_DIM,
) -> dict[str, Any]:
    """Построить индекс и посчитать метрики."""
    chunks = _law_chunks_from_rows(corpus_rows)
    store = VectorStore(QdrantClient(":memory:"), dimension=dimension)
    embedder = MockEmbeddingProvider(dimension=dimension)
    written = await index_law_chunks(store, embedder, chunks)

    per_query: list[dict[str, Any]] = []
    totals = {"total": 0, "hit1": 0, "hitk": 0, "rr": 0.0, "no_result": 0}
    by_group: dict[str, dict[str, Any]] = {}
    by_branch: dict[str, dict[str, Any]] = {}

    def bucket(store_map: dict[str, dict[str, Any]], key: str) -> dict[str, Any]:
        if key not in store_map:
            store_map[key] = {"total": 0, "hit1": 0, "hitk": 0, "rr": 0.0, "no_result": 0}
        return store_map[key]

    for case in cases:
        filters = _filters_from_raw(case.filters_raw)
        results = await search_laws(
            store, embedder, case.text, top_k=max(1, top_k), filters=filters
        )
        actual = [_actual_ref(r) for r in results]
        no_result = len(results) == 0
        # Для expect_absent "попаданием" считаем отсутствие ожидаемой нормы в top-k.
        if case.expect_absent:
            hit_at_1 = 1 if (not actual or not _is_hit(actual[0], case)) else 0
            hit_at_k = 1 if not any(_is_hit(a, case) for a in actual) else 0
            rr = 1.0 if hit_at_k == 1 else 0.0
        else:
            hit_at_1 = 1 if (actual and _is_hit(actual[0], case)) else 0
            hit_at_k = 1 if any(_is_hit(a, case) for a in actual) else 0
            rr = 0.0
            for idx, item in enumerate(actual, start=1):
                if _is_hit(item, case):
                    rr = 1.0 / idx
                    break

        per_query.append(
            {
                "id": case.id,
                "group": case.group,
                "branch": case.branch,
                "expect_absent": case.expect_absent,
                "expected": {"code": case.expect_code, "article": case.expect_article},
                "actual_top1": actual[0] if actual else None,
                "actual_topk": actual,
                "hit_at_1": bool(hit_at_1),
                "hit_at_k": bool(hit_at_k),
                "reciprocal_rank": round(rr, 6),
                "no_result": no_result,
            }
        )

        for b in (bucket(by_group, case.group), bucket(by_branch, case.branch), totals):
            b["total"] += 1
            b["hit1"] += hit_at_1
            b["hitk"] += hit_at_k
            b["rr"] += rr
            b["no_result"] += 1 if no_result else 0

    def pack(b: dict[str, Any]) -> dict[str, Any]:
        return _finalize_metrics(b["total"], b["hit1"], b["hitk"], b["rr"], b["no_result"])

    return {
        "corpus_rows": len(corpus_rows),
        "indexed_chunks": written,
        "top_k": max(1, top_k),
        "embedding_provider": "mock-deterministic",
        "dimension": dimension,
        "metrics": pack(totals),
        "by_group": {k: pack(v) for k, v in sorted(by_group.items())},
        "by_branch": {k: pack(v) for k, v in sorted(by_branch.items())},
        "queries": per_query,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS, help="Путь к laws.jsonl")
    parser.add_argument("--queries", type=Path, required=True, help="JSONL с запросами")
    parser.add_argument("--top-k", type=int, default=5, help="Размер top-k")
    parser.add_argument("--report", type=Path, default=None, help="Куда записать JSON-отчёт")
    parser.add_argument(
        "--min-hit-at-k",
        type=float,
        default=0.0,
        help="Порог hit@k; если метрика ниже, выход с --fail-exit-code",
    )
    parser.add_argument(
        "--fail-exit-code",
        type=int,
        default=3,
        help="Код выхода при провале порога",
    )
    parser.add_argument(
        "--dimension",
        type=int,
        default=DEFAULT_DIM,
        help="Размерность mock-эмбеддинга",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    corpus_rows = load_corpus(args.corpus)
    cases = load_queries(args.queries)
    report = asyncio.run(
        evaluate(
            corpus_rows=corpus_rows,
            cases=cases,
            top_k=args.top_k,
            dimension=args.dimension,
        )
    )

    # Консоль: только метрики, без текстов запросов/норм.
    print(f"corpus_rows:    {report['corpus_rows']}")
    print(f"indexed_chunks: {report['indexed_chunks']}")
    print(f"top_k:          {report['top_k']}")
    m = report["metrics"]
    print(f"hit@1:          {m['hit_at_1']:.3f}")
    print(f"hit@{report['top_k']}:          {m['hit_at_k']:.3f}")
    print(f"MRR:            {m['mrr']:.3f}")
    print(f"no_result_rate: {m['no_result_rate']:.3f}")
    for name, gm in report["by_group"].items():
        print(
            f"  [{name}] n={gm['total']} hit@1={gm['hit_at_1']:.3f} "
            f"hit@k={gm['hit_at_k']:.3f} mrr={gm['mrr']:.3f} no_result={gm['no_result_rate']:.3f}"
        )

    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        print(f"report:         {args.report}")

    if args.min_hit_at_k > 0 and m["hit_at_k"] < args.min_hit_at_k:
        print(
            f"FAIL: hit@{report['top_k']} {m['hit_at_k']:.3f} < {args.min_hit_at_k:.3f}",
            file=sys.stderr,
        )
        return int(args.fail_exit_code)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
