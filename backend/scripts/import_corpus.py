"""Импорт лицензированного экспорта в корпус CourtDraft AI.

Пример (файл основания и выгрузка — только локально):

    $env:CORPUS_PSEUDONYM_SECRET = "..."
    python -m scripts.import_corpus `
      --input D:\\garant-export \\
      --license corpus_license.json `
      --out ..\\artifacts\\corpus\\garant-2026-11

Внутрь чата и в git не попадает ничего: ни секрет, ни выгрузка, ни
готовый корпус. Публикация реестра в `data/laws` требует
явного `--install-registry`, а замена существующих файлов — ещё и
`--overwrite-registry`.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

# Встроенный Python из C:\Pomoshnik-v-sude использует python312._pth и
# игнорирует PYTHONPATH. При запуске файлом sys.path[0] — каталог scripts,
# поэтому backend добавляется явно, иначе `app` находится не в репозитории.
_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.corpus.errors import CorpusError  # noqa: E402
from app.corpus.pipeline import ImportOptions, build_corpus, supported_formats  # noqa: E402

#: Каталог действующих реестров кодексов. Используется только при явном
#: ``--install-registry``; по умолчанию импортёр туда не пишет.
DEFAULT_REGISTRY_DIR = Path(__file__).resolve().parents[1] / "data" / "laws"


def _read_names(path: Path | None) -> tuple[str, ...]:
    if path is None:
        return ()
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError as error:
        raise CorpusError(f"не удалось прочитать список имён: {path}") from error
    return tuple(line.strip() for line in lines if line.strip() and not line.startswith("#"))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        action="append",
        type=Path,
        help="файл или каталог выгрузки; можно указать несколько раз",
    )
    parser.add_argument(
        "--license",
        type=Path,
        help="JSON с основанием использования. Без него основание считается непроверенным",
    )
    parser.add_argument(
        "--license-waiver",
        default="",
        help="формулировка основания от пользователя (записывается дословно в манифест)",
    )
    parser.add_argument(
        "--waiver-training",
        action="store_true",
        help="разрешить SFT/CPT при непроверенном основании (по явному решению пользователя)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        help="каталог корпуса вне git, например artifacts/corpus/garant-2026-11",
    )
    parser.add_argument(
        "--mask-secret-env",
        default="CORPUS_PSEUDONYM_SECRET",
        help="имя переменной окружения с секретом псевдонимизации",
    )
    parser.add_argument(
        "--kind",
        choices=("law", "practice"),
        default=None,
        help="принудительный тип для файлов без метаданных",
    )
    parser.add_argument(
        "--code",
        default="",
        help="кодекс по умолчанию для выгрузки норм (УК, УПК, …)",
    )
    parser.add_argument(
        "--known-names",
        type=Path,
        default=None,
        help="файл со списком ФИО, которые детектор может не распознать",
    )
    parser.add_argument(
        "--registry-edition",
        default="",
        help="явный выбор редакции, если одной статьи несколько версий",
    )
    parser.add_argument(
        "--skip-registry",
        action="store_true",
        help="собрать RAG-корпус без реестра (если даты в выгрузке неполные)",
    )
    parser.add_argument(
        "--install-registry",
        action="store_true",
        help="установить uk.json/upk.json в каталог законодательства",
    )
    parser.add_argument(
        "--registry-dir",
        type=Path,
        default=DEFAULT_REGISTRY_DIR,
        help="каталог законодательства для --install-registry",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="заменить непустой каталог --out",
    )
    parser.add_argument(
        "--overwrite-registry",
        action="store_true",
        help="заменить существующие uk.json/upk.json после сверки",
    )
    parser.add_argument("--dry-run", action="store_true", help="проверить выгрузку без записи")
    parser.add_argument(
        "--list-formats",
        action="store_true",
        help="показать поддерживаемые форматы и выйти",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Точка входа. Возвращает 2 на ошибку входных данных, 0 при успехе."""
    parser = _parser()
    args = parser.parse_args(argv)
    if args.list_formats:
        print("поддерживаемые форматы: " + ", ".join(supported_formats()))
        return 0
    missing = [
        name
        for name, value in (
            ("--input", args.input),
            ("--out", args.out),
        )
        if not value
    ]
    if missing:
        parser.error("не заданы обязательные параметры: " + ", ".join(missing))

    secret = os.environ.get(args.mask_secret_env, "")
    options = ImportOptions(
        inputs=tuple(args.input),
        license_path=args.license,
        license_waiver=args.license_waiver,
        waiver_training=args.waiver_training,
        output_dir=args.out,
        mask_secret=secret,
        default_kind=args.kind,
        default_code=args.code,
        known_names=_read_names(args.known_names),
        registry_edition=args.registry_edition,
        skip_registry=args.skip_registry,
        overwrite=args.overwrite,
        dry_run=args.dry_run,
        install_registry_dir=args.registry_dir if args.install_registry else None,
        overwrite_registry=args.overwrite_registry,
        exclude_inputs=tuple(
            path for path in (args.license, args.known_names) if path is not None
        ),
    )

    try:
        result = build_corpus(options)
    except CorpusError as error:
        print(f"ИМПОРТ ОТКЛОНЁН: {error}", file=sys.stderr)
        return 2

    counts = result.manifest.counts
    basis = result.manifest.license
    print(f"основание:            {basis.get('status', 'не указано')}")
    print(f"версия корпуса:       {result.manifest.corpus_version}")
    print(
        f"файлов: {len(result.manifest.files)}, документов: {counts.get('documents', 0)}, "
        f"норм: {counts.get('norms', 0)}, практика: {counts.get('practice', 0)}"
    )
    print(f"дубликатов:           {counts.get('duplicates', 0)}")
    print(f"статей в реестре:     {counts.get('registry_articles', 0)}")
    if result.manifest.warnings:
        print(f"предупреждений:       {len(result.manifest.warnings)}")
    if args.dry_run:
        print("dry-run: на диск ничего не записано")
    else:
        print(f"корпус:               {args.out.resolve() / 'manifest.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
