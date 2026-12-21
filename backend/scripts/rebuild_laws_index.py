"""???????????? ??????? ???? (legal_laws) ?? corpus JSONL.

?????????? ??? end-to-end ????? ????? import_laws.py:
corpus JSONL -> ???????? -> ??????? -> ?????????? (???????) -> Qdrant upsert.

??? ??????, ??? Ollama-??????? ?? ??????? ???????: ????????? ??????????
??????????? ?????????? (? ??????/CI ???????????? MOCK + memory).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

# sys.path bootstrap: ?????? ??? `python scripts/rebuild_laws_index.py` ???
# `python backend/scripts/rebuild_laws_index.py`.
_BACKEND_DIR = Path(__file__).resolve().parents[1]
_PROJECT_DIR = _BACKEND_DIR.parent
for _path in (str(_BACKEND_DIR), str(_PROJECT_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from app.config import QdrantMode, Settings, get_settings  # noqa: E402
from app.datasets.law_corpus import LawArticle, LawChunk, chunk_article  # noqa: E402
from app.embeddings import build_embedding_provider  # noqa: E402
from app.rag.laws import index_law_chunks  # noqa: E402
from app.rag.store import CollectionName, VectorStore  # noqa: E402

TOOL_VERSION = "rebuild_laws_index/1"
DEFAULT_CORPUS = (
    Path(__file__).resolve().parents[2]
    / "artifacts"
    / "corpus"
    / "official-unverified"
    / "rag"
    / "laws.jsonl"
)
REQUIRED_FIELDS = ("code", "article", "text")


class RebuildInputError(ValueError):
    """???????????? ???? (????/??????/????)."""


@dataclass
class CorpusIssue:
    line: int
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {"line": self.line, "reason": self.reason}


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return " ".join(value.split()).strip()
    return " ".join(str(value).split()).strip()


def _parse_iso_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        return date.fromisoformat(text[:10])
    return None


def load_corpus_rows(path: Path) -> tuple[list[dict[str, Any]], list[CorpusIssue]]:
    """????????? ? ????????? JSONL ???????.

    ?????????? (????????_??????, ????????). ????? JSON-?????? ? ?????? ?
    ?????????????? ????????????? ?????? ???????? ? ????????.
    """
    if not path.exists():
        raise RebuildInputError(f"corpus_not_found:{path}")
    if not path.is_file():
        raise RebuildInputError(f"corpus_not_a_file:{path}")

    try:
        text = path.read_text(encoding="utf-8-sig")
        lines = text.splitlines()
    except OSError as exc:
        raise RebuildInputError(f"cannot_read_corpus:{path}: {exc}") from exc

    rows: list[dict[str, Any]] = []
    issues: list[CorpusIssue] = []
    for line_no, line in enumerate(lines, start=1):
        raw = line.strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            issues.append(CorpusIssue(line=line_no, reason=f"invalid_json:{exc.msg}"))
            continue
        if not isinstance(payload, dict):
            issues.append(CorpusIssue(line=line_no, reason="invalid_record:not_object"))
            continue

        missing: list[str] = []
        for field in REQUIRED_FIELDS:
            value = payload.get(field)
            if not isinstance(value, str) or not value.strip():
                missing.append(field)
        if missing:
            issues.append(
                CorpusIssue(line=line_no, reason="missing_fields:" + ",".join(missing))
            )
            continue
        rows.append(payload)
    return rows, issues


def build_chunks_from_rows(
    rows: list[dict[str, Any]],
    *,
    max_chars: int = 1200,
    overlap: int = 150,
) -> list[LawChunk]:
    """????????? LawChunk'? ?? ????? ??????? ? ??????????? ?????????? ???."""
    chunks: list[LawChunk] = []
    for row in rows:
        code = str(row.get("code", "")).strip()
        article = LawArticle(
            number=str(row.get("article", "")).strip(),
            title=str(row.get("title", "")).strip(),
            text=str(row.get("text", "")),
            part=str(row.get("part", "")).strip(),
        )
        effective_from = _parse_iso_date(row.get("effective_from"))
        effective_to = _parse_iso_date(row.get("effective_to"))
        court = _clean_text(row.get("court")) or None
        category = _clean_text(row.get("category")) or None

        for chunk in chunk_article(
            article, code=code, max_chars=max_chars, overlap=overlap
        ):
            chunks.append(
                LawChunk(
                    chunk_id=chunk.chunk_id,
                    code=chunk.code,
                    article=chunk.article,
                    title=chunk.title,
                    part=chunk.part,
                    text=chunk.text,
                    order=chunk.order,
                    effective_from=effective_from,
                    effective_to=effective_to,
                    court=court,
                    category=category,
                )
            )
    return chunks


def _settings_for_mode(mode: str | None, *, base: Settings | None = None) -> Settings:
    cfg = base or get_settings()
    if mode is None:
        return cfg
    qdrant_mode = QdrantMode(mode)
    return cfg.model_copy(update={"qdrant_mode": qdrant_mode})


def _count_collection_points(store: VectorStore, collection: str) -> int:
    stats = store.stats(collection)
    if not stats.exists:
        return 0
    return int(stats.points)


def _recreate_collection(store: VectorStore, collection: str) -> None:
    client = store.client
    try:
        if client.collection_exists(collection):
            client.delete_collection(collection)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"cannot_delete_collection:{collection}: {exc}") from exc
    # ensure_collection ???????? ??????????; ?????????? ??? ????c???????.
    ready = getattr(store, "_ready_collections", None)
    if isinstance(ready, set):
        ready.discard(collection)
    if not store.ensure_collection(collection):
        raise RuntimeError(f"cannot_create_collection:{collection}")


def _corpus_article_keys(rows: list[dict[str, Any]]) -> set[tuple[str, str, str, str, str]]:
    keys: set[tuple[str, str, str, str, str]] = set()
    for row in rows:
        keys.add(
            (
                _clean_text(row.get("code")).casefold(),
                _clean_text(row.get("article")).casefold(),
                _clean_text(row.get("part")).casefold(),
                _clean_text(row.get("effective_from")),
                _clean_text(row.get("edition")).casefold(),
            )
        )
    return keys


def _build_report(
    *,
    corpus_path: Path,
    mode: str,
    dry_run: bool,
    recreate: bool,
    rows: list[dict[str, Any]],
    issues: list[CorpusIssue],
    chunks: list[LawChunk],
    written: int,
    collection_points_before: int | None,
    collection_points_after: int | None,
    verify: bool,
    mismatch: bool | None,
) -> dict[str, Any]:
    article_keys = _corpus_article_keys(rows)
    codes = sorted({_clean_text(row.get("code")) for row in rows if _clean_text(row.get("code"))})
    report: dict[str, Any] = {
        "tool": TOOL_VERSION,
        "corpus": str(corpus_path),
        "mode": mode,
        "dry_run": dry_run,
        "recreate": recreate,
        "counts": {
            "corpus_rows": len(rows),
            "corpus_articles": len(article_keys),
            "corpus_codes": len(codes),
            "expected_chunks": len(chunks),
            "written_chunks": written,
            "collection_points_before": collection_points_before,
            "collection_points_after": collection_points_after,
        },
        "codes": codes,
        "issues": [issue.as_dict() for issue in issues],
        "issues_count": len(issues),
        "verify": {
            "enabled": verify,
            "mismatch": mismatch,
            "compared": "expected_chunks_vs_collection_points",
        },
    }
    return report


def _print_summary(report: dict[str, Any]) -> None:
    counts = report["counts"]
    mode = "dry-run" if report["dry_run"] else "index"
    print(f"[{mode}] corpus={report['corpus']} qdrant_mode={report['mode']}")
    print(
        "corpus_rows={corpus_rows} corpus_articles={corpus_articles} "
        "expected_chunks={expected_chunks} written_chunks={written_chunks}".format(
            **counts
        )
    )
    if counts.get("collection_points_after") is not None:
        print(
            "collection_points_before={collection_points_before} "
            "collection_points_after={collection_points_after}".format(**counts)
        )
    verify = report.get("verify", {})
    if verify.get("enabled"):
        if verify.get("mismatch"):
            print(
                "VERIFY: MISMATCH "
                f"expected_chunks={counts['expected_chunks']} "
                f"collection_points={counts.get('collection_points_after')}"
            )
        else:
            print(
                "VERIFY: OK "
                f"expected_chunks={counts['expected_chunks']} "
                f"collection_points={counts.get('collection_points_after')}"
            )
    if report.get("issues_count"):
        print(f"issues={report['issues_count']}")


async def run_rebuild(
    args: argparse.Namespace,
    *,
    settings: Settings | None = None,
    store: VectorStore | None = None,
) -> dict[str, Any]:
    corpus_path = Path(args.corpus)
    rows, issues = load_corpus_rows(corpus_path)
    if issues:
        # ????? ?????? / ????????????? ???????????? ???? ? ?????? ?????.
        raise RebuildInputError(
            "corpus_validation_failed:" + "; ".join(
                f"line {issue.line}: {issue.reason}" for issue in issues[:10]
            )
        )
    if not rows:
        raise RebuildInputError(f"corpus_empty:{corpus_path}")

    chunks = build_chunks_from_rows(rows)
    cfg = _settings_for_mode(getattr(args, "mode", None), base=settings)
    mode = cfg.qdrant_mode.value
    collection = CollectionName.LAWS.value
    dry_run = bool(args.dry_run)
    recreate = bool(args.recreate)
    verify = bool(args.verify)

    written = 0
    points_before: int | None = None
    points_after: int | None = None

    owns_store = store is None
    if dry_run:
        # ?????? ?? ?????. ??? verify ????? ????????? ??????? ?????????.
        if verify:
            local_store = store or VectorStore.from_settings(cfg)
            try:
                points_before = _count_collection_points(local_store, collection)
                points_after = points_before
            finally:
                if owns_store:
                    local_store.close()
    else:
        local_store = store or VectorStore.from_settings(cfg)
        try:
            points_before = _count_collection_points(local_store, collection)
            if recreate:
                _recreate_collection(local_store, collection)
                points_before = _count_collection_points(local_store, collection)
            embedder = build_embedding_provider(cfg)
            written = await index_law_chunks(
                local_store,
                embedder,
                chunks,
                batch_size=max(1, int(args.batch_size)),
            )
            points_after = _count_collection_points(local_store, collection)
        finally:
            if owns_store:
                local_store.close()

    mismatch: bool | None = None
    if verify:
        expected = len(chunks)
        actual = points_after
        mismatch = (actual != expected)

    return _build_report(
        corpus_path=corpus_path,
        mode=mode,
        dry_run=dry_run,
        recreate=recreate,
        rows=rows,
        issues=issues,
        chunks=chunks,
        written=written,
        collection_points_before=points_before,
        collection_points_after=points_after,
        verify=verify,
        mismatch=mismatch,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--corpus",
        type=Path,
        default=DEFAULT_CORPUS,
        help="???? ? laws.jsonl (?? ????????? artifacts/corpus/official-unverified/rag/laws.jsonl)",
    )
    parser.add_argument(
        "--mode",
        choices=[mode.value for mode in QdrantMode],
        default=None,
        help="????? Qdrant (?? ????????? ?? .env/QDRANT_MODE)",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=32,
        help="?????? ????? ??? ??????????????",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="????????? ?????? ? ????????? ????? ??? ?????? ? ??????",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="???????? ????????? ????? ?????? ? ??????????? ????? ? ?????????",
    )
    parser.add_argument(
        "--recreate",
        action="store_true",
        help="??????? ? ??????????? ????????? legal_laws ????? ????????",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=None,
        help="???? ??? JSON-?????? (??? ??????? ????)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="???????? JSON-????? ? stdout",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        report = asyncio.run(run_rebuild(args))
    except RebuildInputError as exc:
        print(f"??????: {exc}", file=sys.stderr)
        return 2
    except json.JSONDecodeError as exc:
        print(f"??????: invalid_json:{exc.msg}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"??????: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    if args.json_output:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_summary(report)

    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        if not args.json_output:
            print(f"report={args.report}")

    if args.verify and report.get("verify", {}).get("mismatch"):
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
