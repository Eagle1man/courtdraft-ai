"""Собрать эталон релевантности из таблицы эталонов и текстов решений.

В репозитории нет и не должно быть реальных текстов дел: скрипт читает их
из локального каталога (по умолчанию data/relevance/texts) и пишет
benchmark.json туда же, за пределы git. В коде остаётся только разбор
форматов и очистка сайтовой обвязки.

Два режима:
  * сборка эталона — --table (xlsx) --texts (каталог) --out (json);
  * скачивание решений по ссылкам — --download --sources (json) --texts.

Режимы можно совместить: сначала скачать, затем сразу собрать эталон.
"""
from __future__ import annotations

import argparse
import html as html_lib
import json
import re
import sys
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from xml.etree import ElementTree as ET

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from scripts.relevance.score import (  # noqa: E402
    DEFAULT_BENCHMARK,
    DEFAULT_DATA_DIR,
    ReferenceCase,
)

_SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REQUIRED_COLUMNS = ("case_id", "key_facts", "norm_mandatory")
#: Обвязка сайтов sudact/zakonrf, которая идёт после текста решения.
_SITE_STOPS = frozenset(
    {
        "Суд:",
        "Судьи дела:",
        "Последние документы по делу:",
        "Помощь",
        "Истцы:",
        "Ответчики:",
    }
)
_DECISION_HEADER = re.compile(r"^(Решение|Определение|Постановление) от .* по делу")
_MIN_CASE_CHARS = 300
_MIN_GAP_SEC = 1.0


def _column_index(reference: str) -> int:
    """Номер колонки из ссылки Excel: A -> 1, AA -> 27."""
    letters = re.match(r"[A-Z]+", reference)
    index = 0
    for char in letters.group(0) if letters else "A":
        index = index * 26 + (ord(char) - 64)
    return index


def _shared_strings(archive: zipfile.ZipFile) -> list[str]:
    """Строковая таблица xlsx; в простых файлах её может не быть."""
    try:
        payload = archive.read("xl/sharedStrings.xml")
    except KeyError:
        return []
    root = ET.fromstring(payload)  # noqa: S314 - локальный xlsx пользователя
    return [
        "".join(node.text or "" for node in item.iter(f"{{{_SHEET_NS}}}t"))
        for item in root.findall(f"{{{_SHEET_NS}}}si")
    ]


def parse_table(path: Path) -> list[dict[str, str]]:
    """Прочитать первый лист таблицы эталонов как список строк-словарей.

    xlsx — это zip с XML, поэтому отдельная зависимость не нужна. Ошибки
    разбора превращаются в ValueError с путём: иначе пользователь видит
    трассировку из недр zipfile и не понимает, что не так с таблицей.
    """
    if not path.is_file():
        raise ValueError(f"таблица эталонов не найдена: {path}")
    try:
        with zipfile.ZipFile(path) as archive:
            shared = _shared_strings(archive)
            sheet_payload = archive.read("xl/worksheets/sheet1.xml")
    except (KeyError, zipfile.BadZipFile, OSError) as exc:
        raise ValueError(f"не удалось прочитать xlsx {path}: {exc}") from exc

    sheet = ET.fromstring(sheet_payload)  # noqa: S314 - локальный xlsx пользователя
    rows: list[list[str]] = []
    for row in sheet.iter(f"{{{_SHEET_NS}}}row"):
        cells: dict[int, str] = {}
        for cell in row.iter(f"{{{_SHEET_NS}}}c"):
            kind = cell.get("t")
            node = cell.find(f"{{{_SHEET_NS}}}v")
            inline = cell.find(f"{{{_SHEET_NS}}}is")
            value = ""
            if kind == "s" and node is not None:
                index = int(node.text or "0")
                value = shared[index] if 0 <= index < len(shared) else ""
            elif kind == "inlineStr" and inline is not None:
                value = "".join(
                    item.text or "" for item in inline.iter(f"{{{_SHEET_NS}}}t")
                )
            elif node is not None:
                value = node.text or ""
            cells[_column_index(cell.get("r") or "A1") - 1] = value
        if cells:
            rows.append([cells.get(index, "") for index in range(max(cells) + 1)])

    if not rows:
        raise ValueError(f"таблица {path} пуста")
    header = [name.split(" (")[0].strip() for name in rows[0]]
    missing = [name for name in _REQUIRED_COLUMNS if name not in header]
    if missing:
        raise ValueError(
            f"в таблице {path} нет колонок {missing}; найдены: {header}"
        )
    return [
        dict(zip(header, row, strict=False))
        for row in rows[1:]
        if any(value.strip() for value in row)
    ]


def split_items(value: str) -> list[str]:
    """Разбить ячейку по точке с запятой, сохранив порядок."""
    return [item.strip() for item in value.split(";") if item.strip()]


def facts_of(value: str) -> list[str]:
    """Факты в таблице записаны в «кавычках-ёлочках».

    Если разметка потеряна, ячейка всё равно остаётся полезной: делим её
    по точке с запятой, а не выбрасываем факты целиком.
    """
    quoted = [item.strip() for item in re.findall(r"«([^»]+)»", value)]
    return quoted or split_items(value)


def clean_case_text(text: str) -> str:
    """Убрать шапку сайта и служебный хвост вокруг опубликованного решения."""
    lines = [
        line.strip()
        for line in text.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    ]
    start = 0
    for index, line in enumerate(lines):
        if (
            re.match(r"^Дело\s*№\s*\d", line)
            and "::" not in line
            and len(line) < 90
        ):
            start = index
            break
    end = len(lines)
    for index in range(start, len(lines)):
        if lines[index] in _SITE_STOPS:
            end = index
            break
    cleaned = [line for line in lines[start:end] if line and line != "&#160;"]
    return "\n".join(cleaned)


def html_to_lines(markup: str) -> list[str]:
    """HTML страницы решения -> строки без разметки и скриптов."""
    body = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", markup)
    body = re.sub(r"(?is)<br\s*/?>", "\n", body)
    body = re.sub(r"(?is)</(p|div|td|tr|h\d|li)>", "\n", body)
    text = re.sub(r"(?s)<[^>]+>", " ", body)
    text = html_lib.unescape(text)
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]
    return [line for line in lines if line]


def decision_body(lines: Sequence[str]) -> str:
    """Вырезать из страницы само решение, а не навигацию и рекомендации."""
    start = next(
        (index for index, line in enumerate(lines) if line.startswith("Дело №")),
        0,
    )
    decided = max(
        (index for index, line in enumerate(lines) if line.lower().startswith("решил")),
        default=len(lines) - 1,
    )
    stop = min(len(lines), decided + 30)
    for index in range(decided + 1, stop):
        line = lines[index]
        if _DECISION_HEADER.match(line) or line.startswith("Судебные акты по делу"):
            stop = index
            break
    return "\n".join(lines[start:stop])


def fetch(url: str, *, timeout: float) -> str:
    """Скачать страницу и раскодировать её по meta charset."""
    # fetch — публичная функция: проверяем схему здесь, а не только в
    # load_sources, чтобы file:// не попал в urllib в обход валидации.
    if not url.startswith(("https://", "http://")):
        raise ValueError("ссылка должна начинаться с http:// или https://")
    request = urllib.request.Request(  # noqa: S310 - схема проверена выше
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
            "Accept-Language": "ru-RU,ru;q=0.9",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        raw: bytes = response.read()
    meta = re.search(rb"charset=[\"']?([\w-]+)", raw[:3000], re.I)
    encoding = meta.group(1).decode("ascii") if meta else "utf-8"
    if encoding.lower() in {"windows-1251", "cp1251"}:
        encoding = "cp1251"
    try:
        return raw.decode(encoding, "replace")
    except LookupError:
        return raw.decode("utf-8", "replace")


def load_sources(path: Path) -> dict[str, str]:
    """Прочитать карту «идентификатор дела -> ссылка на опубликованное решение»."""
    if not path.is_file():
        raise ValueError(f"файл источников не найден: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"не удалось прочитать источники {path}: {exc}") from exc
    if not isinstance(raw, dict) or not raw:
        raise ValueError(
            f"источники {path} должны быть непустым объектом "
            '{"case_id": "https://..."}'
        )
    sources: dict[str, str] = {}
    for case_id, url in raw.items():
        if not isinstance(case_id, str) or not case_id.strip():
            raise ValueError(f"источники {path}: пустой идентификатор дела")
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            raise ValueError(f"источники {path}: для {case_id} нужна ссылка http(s)")
        sources[case_id.strip()] = url.strip()
    return sources


def download_sources(
    sources: Mapping[str, str], texts_dir: Path, *, timeout: float
) -> tuple[int, int]:
    """Скачать решения в texts_dir и вернуть (успешно, с ошибками).

    В отчёт попадают только размер и тип ошибки: фрагменты решений не
    дублируются в служебных файлах.
    """
    texts_dir.mkdir(parents=True, exist_ok=True)
    report: list[dict[str, object]] = []
    succeeded = 0
    for position, (case_id, url) in enumerate(sorted(sources.items()), start=1):
        try:
            markup = fetch(url, timeout=timeout)
            text = decision_body(html_to_lines(markup))
            if len(text) < _MIN_CASE_CHARS:
                raise ValueError(
                    f"из страницы выделено {len(text)} знаков — "
                    "похоже, сайт изменил разметку или отдал заглушку"
                )
            (texts_dir / f"{case_id}.txt").write_text(text, encoding="utf-8")
            report.append({"case_id": case_id, "status": "ok", "chars": len(text)})
            succeeded += 1
            print(f"{case_id}: скачано {len(text)} знаков", flush=True)
        except (OSError, ValueError, urllib.error.URLError) as exc:
            report.append(
                {
                    "case_id": case_id,
                    "status": "error",
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            print(f"{case_id}: ошибка {type(exc).__name__}: {exc}", file=sys.stderr)
        if position < len(sources):
            time.sleep(_MIN_GAP_SEC)
    (texts_dir / "download-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return succeeded, len(sources) - succeeded


def build_benchmark(table: Path, texts_dir: Path, out: Path) -> int:
    """Собрать benchmark.json из таблицы эталонов и локальных текстов."""
    rows = parse_table(table)
    by_id = {
        row["case_id"].strip(): row
        for row in rows
        if row.get("case_id", "").strip()
    }
    if not by_id:
        raise ValueError(f"в таблице {table} нет ни одной строки с case_id")
    if not texts_dir.is_dir():
        raise ValueError(f"каталог текстов не найден: {texts_dir}")

    cases: list[ReferenceCase] = []
    for path in sorted(texts_dir.glob("*.txt")):
        case_id = path.stem
        row = by_id.get(case_id)
        if row is None:
            print(f"{case_id}: нет строки в таблице эталонов — пропущен")
            continue
        try:
            raw_text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            print(f"{case_id}: текст не прочитан ({exc}) — пропущен")
            continue
        text = clean_case_text(raw_text)
        if len(text) < _MIN_CASE_CHARS:
            print(
                f"{case_id}: после очистки {len(text)} знаков, "
                f"нужно не меньше {_MIN_CASE_CHARS} — пропущен"
            )
            continue
        cases.append(
            ReferenceCase(
                case_id=case_id,
                text=text,
                key_facts=tuple(facts_of(row.get("key_facts", ""))),
                norms=tuple(split_items(row.get("norm_mandatory", ""))),
                title=row.get("case_title", "").strip(),
                amounts=tuple(split_items(row.get("amounts", ""))),
                dates=tuple(split_items(row.get("dates", ""))),
            )
        )
        print(f"{case_id}: {len(text):6d} знаков, фактов {len(cases[-1].key_facts)}")

    if not cases:
        raise ValueError(
            "ни одного дела не собрано: проверьте, что имена файлов "
            "совпадают с case_id в таблице и тексты длиннее "
            f"{_MIN_CASE_CHARS} знаков"
        )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps([case.as_dict() for case in cases], ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )
    print(f"эталон: {out}, дел {len(cases)}")
    print("файл содержит тексты решений — в git он не попадает")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Собрать эталон релевантности или скачать опубликованные решения."
    )
    parser.add_argument("--table", type=Path, help="xlsx с эталонными фактами и нормами")
    parser.add_argument("--sources", type=Path, help="json вида {case_id: url}")
    parser.add_argument(
        "--texts",
        type=Path,
        default=DEFAULT_DATA_DIR / "texts",
        help="каталог с текстами решений (*.txt)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_BENCHMARK,
        help="куда записать benchmark.json",
    )
    parser.add_argument(
        "--download",
        action="store_true",
        help="скачать решения из --sources в --texts",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="таймаут одной загрузки, секунд",
    )
    args = parser.parse_args(argv)

    if not args.download and args.table is None:
        parser.error("укажите --table для сборки эталона или --download для загрузки")
    if args.download and args.sources is None:
        parser.error("для --download нужен --sources")

    if args.download:
        try:
            sources = load_sources(args.sources)
        except ValueError as exc:
            print(f"ошибка: {exc}", file=sys.stderr)
            return 2
        succeeded, failed = download_sources(
            sources, args.texts, timeout=args.timeout
        )
        print(f"скачано {succeeded}, ошибок {failed}")
        if succeeded == 0:
            print("ошибка: ни одно решение не скачано", file=sys.stderr)
            return 1

    if args.table is not None:
        try:
            return build_benchmark(args.table, args.texts, args.out)
        except ValueError as exc:
            print(f"ошибка: {exc}", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
