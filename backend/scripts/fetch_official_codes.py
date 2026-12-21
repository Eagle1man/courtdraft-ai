"""Скачать сведённые редакции УК/УПК с официального портала.

Заполняет JSONL в формате, который понимает ``scripts.import_corpus``.
Только read-only API actual.pravo.gov.ru, только две локально заданные
редакции, не чаще одного запроса в секунду. Никакого обхода поиска,
листания и капчи.

    python scripts/fetch_official_codes.py --out ../artifacts/official/uk-upk.jsonl

Проверка без записи:

    python scripts/fetch_official_codes.py --limit-articles 2 --dry-run
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

# Embedded Python игнорирует PYTHONPATH (python312._pth): путь добавляется явно.
_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.corpus.errors import CorpusError  # noqa: E402
from app.corpus.official import CODES, fetch_codes  # noqa: E402


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--code",
        action="append",
        choices=tuple(CODES),
        default=None,
        help="кодекс; можно повторить. По умолчанию УК и УПК",
    )
    parser.add_argument("--out", type=Path, help="JSONL вне git")
    parser.add_argument(
        "--limit-articles",
        type=int,
        default=0,
        help="только первые N статей каждого кодекса (для проверки)",
    )
    parser.add_argument("--dry-run", action="store_true", help="не записывать файлы")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if not args.dry_run and args.out is None:
        parser.error("нужен --out (или --dry-run)")
    if args.out is not None and args.out.exists():
        raise SystemExit(f"файл уже существует: {args.out}; удалите его вручную")

    codes = tuple(args.code or tuple(CODES))
    try:
        result = fetch_codes(codes, max_articles=args.limit_articles)
    except CorpusError as error:
        print(f"ЗАГРУЗКА ОТКЛОНЕНА: {error}", file=sys.stderr)
        return 2

    print(f"кодексов: {len(result.documents)}, статей: {len(result.records)}")
    for document in result.documents:
        print(
            f"{document.spec.code}: редакция от {document.edition_date} "
            f"(redid {document.redid}), источник: {document.source_url}"
        )
    print(
        "ВНИМАНИЕ: дата редакции — не дата вступления в силу каждой статьи. "
        "Для событий до этой даты норма требует проверки редакции."
    )

    if args.dry_run:
        print("dry-run: файлы не записаны")
        return 0

    assert args.out is not None  # noqa: S101
    args.out.parent.mkdir(parents=True, exist_ok=True)
    fetched_at = datetime.now(UTC).isoformat(timespec="seconds")
    with args.out.open("w", encoding="utf-8") as handle:
        for record in result.records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    manifest = {
        "format": "courtdraft-official-codes/v1",
        "fetched_at": fetched_at,
        "source": "actual.pravo.gov.ru API /api/ebpi/",
        "documents": [
            {
                "code": item.spec.code,
                "law_number": item.spec.law_number,
                "docid": item.docid,
                "document_hash": item.document_hash,
                "redid": item.redid,
                "edition_date": item.edition_date,
                "edition_caption": item.edition_caption,
                "source_url": item.source_url,
            }
            for item in result.documents
        ],
        "records": len(result.records),
    }
    manifest_path = args.out.with_suffix(".manifest.json")
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"записано: {args.out} ({manifest_path.name})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
