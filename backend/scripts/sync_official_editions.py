"""Синхронизация официальных сведённых редакций норм с actual.pravo.gov.ru.

Источник — официальный интернет-портал правовой информации
(actual.pravo.gov.ru): только read-only API `/api/ebpi/`, не чаще одного
запроса в секунду. Скрипт:

1. находит карточки кодексов по точному названию и номеру закона;
2. выбирает официальную полную редакцию (актуальную или на дату `--as-of`);
3. сохраняет JSONL статей с текстом, редакцией, периодом, URL и SHA-256
   (формат совместим с `scripts/import_laws.py`);
4. по явному флагу `--confirm-official` заносит записи в локальный реестр
   `data/law_editions/registry.json` с источником и датой сверки.

Без `--confirm-official` реестр не меняется: автоматическая сверка с
официальным API — основание для записи, но включение в реестр делает
человек/оператор явным флагом. Тексты норм в лог не выводятся.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.corpus.official import (  # noqa: E402
    OFFICIAL_ACTS,
    PortalClient,
    fetch_official_edition,
)
from app.services.norm_editions import (  # noqa: E402
    DEFAULT_REGISTRY_PATH,
    NormEditionRegistry,
    save_registry,
)

PROJECT_ROOT = _BACKEND_DIR.parent
DEFAULT_OUT_DIR = PROJECT_ROOT / "artifacts" / "official_editions"
OFFICIAL_SOURCE_NAME = (
    "Официальный интернет-портал правовой информации "
    "(actual.pravo.gov.ru, API /api/ebpi/)"
)


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise SystemExit(f"--as-of: ожидается дата YYYY-MM-DD, получено {value!r}") from exc


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--act",
        action="append",
        choices=tuple(sorted(OFFICIAL_ACTS)),
        default=None,
        help="акт из справочника; можно повторять. По умолчанию все акты",
    )
    parser.add_argument(
        "--as-of",
        default=None,
        help="дата, на которую нужна редакция (YYYY-MM-DD); иначе актуальная",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="каталог для JSONL и manifest (вне git)",
    )
    parser.add_argument(
        "--limit-articles",
        type=int,
        default=0,
        help="только первые N статей (для дымовой проверки)",
    )
    parser.add_argument(
        "--registry",
        type=Path,
        default=DEFAULT_REGISTRY_PATH,
        help="путь к реестру подтверждённых редакций",
    )
    parser.add_argument(
        "--confirm-official",
        action="store_true",
        help=(
            "явно подтвердить оператором сверку с официальным API и записать "
            "записи в реестр (без флага реестр не меняется)"
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="выполнить запросы и проверки, но не писать файлы",
    )
    return parser


def _existing_keys(registry: NormEditionRegistry) -> set[tuple[str, str, str]]:
    return {
        (entry.code.strip().upper(), entry.article.strip(), entry.effective_from.isoformat())
        for entry in registry.entries
    }


def _registry_payload(
    registry: NormEditionRegistry,
    records: list[dict[str, Any]],
    *,
    confirmed_at: datetime,
) -> tuple[dict[str, Any], int]:
    keys = _existing_keys(registry)
    entries: list[dict[str, Any]] = list(
        registry.model_dump(mode="json").get("entries", [])
    )
    added = 0
    for record in records:
        code = str(record["code"]).strip()
        article = str(record["article"]).strip()
        effective_from = str(record["effective_from"])
        key = (code.upper(), article, effective_from)
        if key in keys:
            continue
        keys.add(key)
        entries.append(
            {
                "code": code,
                "article": article,
                "edition_label": str(record["edition"]) or f"redid {record['redid']}",
                "effective_from": effective_from,
                "effective_to": record["effective_to"],
                "source": {
                    "name": OFFICIAL_SOURCE_NAME,
                    "url_or_id": str(record["source_url"]),
                },
                "confirmed": True,
                "confirmed_at": confirmed_at.isoformat(),
            }
        )
        added += 1
    payload = {"schema_version": 1, "entries": entries}
    NormEditionRegistry.model_validate(payload)
    return payload, added


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    as_of = _parse_date(args.as_of)
    acts = list(args.act or sorted(OFFICIAL_ACTS))
    if args.limit_articles < 0:
        raise SystemExit("--limit-articles не может быть отрицательным")

    client = PortalClient(max_requests=max(20, len(acts) * 4))
    fetched_at = datetime.now(UTC)
    all_infos: list[dict[str, Any]] = []
    all_records: list[dict[str, Any]] = []
    for act_key in acts:
        result = fetch_official_edition(
            act_key,
            client=client,
            as_of=as_of,
            max_articles=args.limit_articles,
        )
        records = list(result.records)
        document = result.documents[0]
        first = records[0]
        info = {
            "act_key": act_key,
            "code": first["code"],
            "title": first["document_title"],
            "law_number": first["document_number"],
            "docid": document.docid,
            "document_hash": document.document_hash,
            "redid": document.redid,
            "effective_from": first["effective_from"],
            "effective_to": first["effective_to"],
            "edition": document.edition_caption,
            "source_url": document.source_url,
            "html_sha256": first["source_sha256"],
            "articles": len(records),
        }
        all_infos.append(info)
        all_records.extend(records)
        print(
            f"{act_key}: {first['code']} редакция от {first['effective_from']} "
            f"(до {first['effective_to'] or 'открыто'}), статей {len(records)}, "
            f"redid {document.redid}, sha256 {str(first['source_sha256'])[:12]}"
        )

    if args.dry_run:
        print(f"dry-run: получено записей {len(all_records)}, файлы не записаны")
        return 0

    stamp = as_of.isoformat() if as_of is not None else "actual"
    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    files: list[str] = []
    for act_key in acts:
        act_records = [r for r in all_records if r["act_key"] == act_key]
        path = out_dir / f"{act_key}_{stamp}.jsonl"
        path.write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in act_records),
            encoding="utf-8",
            newline="\n",
        )
        files.append(str(path))

    manifest = {
        "format": "courtdraft-official-editions/v1",
        "portal": "http://actual.pravo.gov.ru:8000/api/ebpi/",
        "fetched_at": fetched_at.isoformat(timespec="seconds"),
        "as_of": as_of.isoformat() if as_of is not None else None,
        "limit_articles": args.limit_articles,
        "acts": all_infos,
        "records_total": len(all_records),
        "files": files,
    }
    manifest_path = out_dir / f"manifest_{stamp}.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"записано файлов: {len(files)}, записей: {len(all_records)} → {out_dir}")
    print(f"manifest: {manifest_path}")

    if not args.confirm_official:
        print(
            "реестр не изменён: для записи в реестр нужен явный флаг "
            "--confirm-official после проверки выгрузки"
        )
        return 0

    registry_path: Path = args.registry
    existing = (
        NormEditionRegistry.model_validate_json(registry_path.read_text(encoding="utf-8"))
        if registry_path.exists()
        else NormEditionRegistry()
    )
    payload, added = _registry_payload(existing, all_records, confirmed_at=fetched_at)
    saved = save_registry(NormEditionRegistry.model_validate(payload), registry_path)
    print(f"реестр обновлён: {saved} (+{added} записей, всего {len(payload['entries'])})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
