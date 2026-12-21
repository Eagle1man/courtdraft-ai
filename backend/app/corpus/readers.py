"""Чтение выгрузки в единый набор записей.

Форматы намеренно поддерживаются широко: CSV, JSON, JSONL, XML, TXT,
DOCX, PDF. Экспорт правовой системы может прийти в любом из них, и
заставлять пользователя конвертировать вручную — значит терять
происхождение и плодить ошибки.

Правило разбора: неизвестное поле сохраняется, а не отбрасывается;
неизвестный формат и запись без текста — ошибка, а не молчаливый
пропуск. Молчаливый пропуск опаснее: корпус выглядит полным, хотя
часть документов исчезла.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import UnsupportedFormatError
from .models import Provenance, RawRecord

#: Расширения, которые импортёр берётся читать.
SUPPORTED_FORMATS = (
    ".json",
    ".jsonl",
    ".ndjson",
    ".csv",
    ".xml",
    ".txt",
    ".docx",
    ".odt",
    ".pdf",
)

#: Каноническое имя поля и его варианты в выгрузках (латиница и кириллица).
_ALIASES: dict[str, tuple[str, ...]] = {
    "text": (
        "text",
        "content",
        "body",
        "document_text",
        "doc_text",
        "текст",
        "содержание",
        "текст_документа",
        "текст_статьи",
    ),
    "code": ("code", "law", "codex", "code_name", "кодекс", "код", "закон"),
    "article": (
        "article",
        "article_number",
        "article_no",
        "номер_статьи",
        "статья",
        "статья_номер",
    ),
    "title": ("title", "heading", "name", "название", "заголовок", "наименование"),
    "part": ("part", "chapter", "часть", "раздел", "глава"),
    "effective_from": (
        "effective_from",
        "valid_from",
        "date_from",
        "start_date",
        "дата_начала",
        "дата_вступления",
        "вступает_в_силу",
    ),
    "effective_to": (
        "effective_to",
        "valid_to",
        "date_to",
        "end_date",
        "дата_окончания",
        "дата_прекращения",
    ),
    "court": ("court", "court_name", "суд", "наименование_суда"),
    "case_number": ("case_number", "case_no", "number", "номер_дела", "дело"),
    "decision_date": ("decision_date", "date", "judgment_date", "дата_решения", "дата"),
    "external_id": ("id", "document_id", "doc_id", "guid", "идентификатор"),
    "edition": ("edition", "revision", "редакция", "редакция_от"),
    "source_url": ("url", "source_url", "ссылка", "источник"),
    "kind": ("kind", "type", "document_type", "тип", "вид_документа"),
}

_ALIAS_TO_CANONICAL: dict[str, str] = {
    alias: canonical for canonical, aliases in _ALIASES.items() for alias in aliases
}

#: Теги XML, которые считаются документом выгрузки.
_XML_CONTAINERS = frozenset({"document", "doc", "article", "record", "item", "decision"})

_WHITESPACE = re.compile(r"[ \t]+")
_BLANK_LINES = re.compile(r"\n{3,}")


@dataclass(frozen=True, slots=True)
class ReadResult:
    """Результат чтения одного файла."""

    records: tuple[RawRecord, ...]
    sha256: str
    size: int
    format: str
    encoding: str = ""


def normalize_key(raw: str) -> str:
    """Привести заголовок поля к сравнимому виду."""
    key = raw.strip().lower().replace("ё", "е")
    key = re.sub(r"[\s./-]+", "_", key)
    return key.strip("_")


def canonical_fields(raw: Mapping[str, Any]) -> dict[str, str]:
    """Разложить поля выгрузки по каноническим именам.

    Неизвестные поля остаются под своим нормализованным именем: они
    могут понадобиться для аудита. Если два разных поля дают одно
    каноническое имя и разные значения, это ошибка выгрузки — выбирать
    одно из них наугад нельзя.
    """
    fields: dict[str, str] = {}
    for raw_key, raw_value in raw.items():
        if raw_value is None:
            continue
        value = str(raw_value).strip()
        if not value:
            continue
        key = normalize_key(str(raw_key))
        canonical = _ALIAS_TO_CANONICAL.get(key, key)
        previous = fields.get(canonical)
        if previous is not None and previous != value:
            raise UnsupportedFormatError(
                f"поля {canonical!r} заданы дважды с разными значениями: "
                f"{previous!r} и {value!r}"
            )
        fields[canonical] = value
    return fields


def clean_text(text: str) -> str:
    """Убрать технический мусор, не меняя текст документа.

    Схлопываются только повторные пробелы и пустые строки. Переносы
    строк сохраняются: в решении они разделяют части, а в кодексе —
    заголовки статей.
    """
    cleaned = (
        text.replace("\ufeff", "")
        .replace("\u00a0", " ")
        .replace("\u200b", "")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
    )
    cleaned = _WHITESPACE.sub(" ", cleaned)
    cleaned = _BLANK_LINES.sub("\n\n", cleaned)
    return cleaned.strip()


def _decode(raw: bytes, name: str) -> tuple[str, str]:
    """Декодировать текст выгрузки.

    Garant на Windows нередко отдаёт cp1251, а современные выгрузки —
    UTF-8. Порядок фиксирован: UTF-8 (с BOM и без), затем cp1251.
    """
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return raw.decode(encoding), encoding.replace("-sig", "")
        except UnicodeDecodeError:
            continue
    raise UnsupportedFormatError(f"не удалось определить кодировку файла {name}")


def _strip_html(text: str) -> str:
    """Убрать HTML-разметку, если текст пришёл как фрагмент страницы."""
    if "<" not in text or ">" not in text:
        return text
    try:
        from bs4 import BeautifulSoup
    except ImportError as error:  # pragma: no cover - зависимость проекта
        raise UnsupportedFormatError(
            "текст похож на HTML, но beautifulsoup4 не установлен"
        ) from error
    return BeautifulSoup(text, "html.parser").get_text(" ")


def _record(
    fields: Mapping[str, Any],
    *,
    provenance: Provenance,
    name: str,
) -> RawRecord:
    canonical = canonical_fields(fields)
    text = canonical.get("text", "")
    if not text:
        raise UnsupportedFormatError(
            f"{name}: запись {provenance.locator} без текста — "
            "поле text/content/текст обязательно"
        )
    return RawRecord(
        text=clean_text(_strip_html(text)),
        provenance=provenance,
        metadata=canonical,
    )


def _read_json(text: str, *, provenance: Provenance, name: str) -> list[RawRecord]:
    try:
        payload: Any = json.loads(text)
    except json.JSONDecodeError as error:
        raise UnsupportedFormatError(f"{name}: некорректный JSON: {error}") from error

    rows: list[Mapping[str, Any]] = []
    if isinstance(payload, list):
        rows = [_as_mapping(item, name) for item in payload]
    elif isinstance(payload, dict):
        for key in ("documents", "articles", "items", "records", "data"):
            value = payload.get(key)
            if isinstance(value, list):
                rows = [_as_mapping(item, name) for item in value]
                break
        else:
            rows = [payload]
    else:
        raise UnsupportedFormatError(f"{name}: JSON должен содержать объект или массив")

    if not rows:
        raise UnsupportedFormatError(f"{name}: в JSON нет ни одного документа")

    return [
        _record(
            row,
            provenance=Provenance(
                source_name=provenance.source_name,
                source_sha256=provenance.source_sha256,
                locator=f"record:{index}",
                encoding=provenance.encoding,
            ),
            name=name,
        )
        for index, row in enumerate(rows, start=1)
    ]


def _as_mapping(item: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(item, dict):
        raise UnsupportedFormatError(f"{name}: элемент выгрузки должен быть объектом")
    return item


def _read_jsonl(text: str, *, provenance: Provenance, name: str) -> list[RawRecord]:
    records: list[RawRecord] = []
    for index, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError as error:
            raise UnsupportedFormatError(
                f"{name}: строка {index} не является JSON: {error}"
            ) from error
        row = _as_mapping(payload, name)
        records.append(
            _record(
                row,
                provenance=Provenance(
                    source_name=provenance.source_name,
                    source_sha256=provenance.source_sha256,
                    locator=f"line:{index}",
                    encoding=provenance.encoding,
                ),
                name=name,
            )
        )
    if not records:
        raise UnsupportedFormatError(f"{name}: в JSONL нет ни одной записи")
    return records


def _read_csv(text: str, *, provenance: Provenance, name: str) -> list[RawRecord]:
    header = text.splitlines()[0] if text.splitlines() else ""
    delimiter = ";" if header.count(";") >= header.count(",") else ","
    if "\t" in header and header.count("\t") > max(header.count(";"), header.count(",")):
        delimiter = "\t"
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not reader.fieldnames:
        raise UnsupportedFormatError(f"{name}: в CSV нет строки заголовков")

    records: list[RawRecord] = []
    for line_number, row in enumerate(reader, start=2):
        if not any((value or "").strip() for value in row.values()):
            continue
        records.append(
            _record(
                {key: value for key, value in row.items() if key is not None},
                provenance=Provenance(
                    source_name=provenance.source_name,
                    source_sha256=provenance.source_sha256,
                    locator=f"row:{line_number}",
                    encoding=provenance.encoding,
                ),
                name=name,
            )
        )
    if not records:
        raise UnsupportedFormatError(f"{name}: в CSV нет ни одной записи с текстом")
    return records


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _read_xml(text: str, *, provenance: Provenance, name: str) -> list[RawRecord]:
    # Вход — локальный файл человека, но объявления сущностей запрещены
    # всё равно: разворачивание ENTITY раздувает объём корпуса и память.
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, re.IGNORECASE):
        raise UnsupportedFormatError(
            f"{name}: XML с DOCTYPE/ENTITY не принимается — "
            "разворачивание сущностей опасно"
        )
    try:
        # DTD/ENTITY отклонены выше, файл локальный и без сети.
        root = ET.fromstring(text)  # noqa: S314
    except ET.ParseError as error:
        raise UnsupportedFormatError(f"{name}: некорректный XML: {error}") from error

    all_elements = list(root.iter())
    candidates = [
        element for element in all_elements if _local_name(element.tag) in _XML_CONTAINERS
    ]
    # Вложенные контейнеры не отдельные документы: в выгрузке статья
    # (<article>) лежит внутри документа (<document>), и без этого фильтра
    # одна статья превращалась бы в два документа.
    parents = {child: parent for parent in all_elements for child in parent}
    containers: list[ET.Element] = []
    for element in candidates:
        ancestor = parents.get(element)
        while ancestor is not None:
            if ancestor in candidates:
                break
            ancestor = parents.get(ancestor)
        else:
            containers.append(element)
    if not containers:
        containers = [root]

    records: list[RawRecord] = []
    for index, element in enumerate(containers, start=1):
        fields: dict[str, Any] = dict(element.attrib)
        if element.text and element.text.strip():
            fields.setdefault("text", element.text)
        for child in element:
            child_text = "".join(child.itertext()).strip()
            if child_text:
                fields[_local_name(child.tag)] = child_text
        records.append(
            _record(
                fields,
                provenance=Provenance(
                    source_name=provenance.source_name,
                    source_sha256=provenance.source_sha256,
                    locator=f"xml:{index}",
                    encoding=provenance.encoding,
                ),
                name=name,
            )
        )
    return records


def _read_txt(text: str, *, provenance: Provenance, name: str) -> list[RawRecord]:
    cleaned = clean_text(text)
    if not cleaned:
        raise UnsupportedFormatError(f"{name}: файл пуст")
    return [
        RawRecord(
            text=cleaned,
            provenance=Provenance(
                source_name=provenance.source_name,
                source_sha256=provenance.source_sha256,
                locator="text",
                encoding=provenance.encoding,
            ),
            metadata={},
        )
    ]


def _read_docx(path: Path, *, provenance: Provenance, name: str) -> list[RawRecord]:
    try:
        from docx import Document
    except ImportError as error:  # pragma: no cover - зависимость проекта
        raise UnsupportedFormatError("python-docx не установлен") from error

    document = Document(str(path))
    blocks = [paragraph.text for paragraph in document.paragraphs if paragraph.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                blocks.append(" | ".join(cells))
    text = clean_text("\n".join(blocks))
    if not text:
        raise UnsupportedFormatError(f"{name}: в DOCX нет текста")
    return [
        RawRecord(
            text=text,
            provenance=Provenance(
                source_name=provenance.source_name,
                source_sha256=provenance.source_sha256,
                locator="docx",
                encoding=provenance.encoding,
            ),
            metadata={},
        )
    ]


def _read_odt(path: Path, *, provenance: Provenance, name: str) -> list[RawRecord]:
    """Прочитать OpenDocument Text.

    ODT — ZIP с `content.xml`. Берём только этот файл и проверяем объём
    распакованных данных: выгрузка дел доверенная, но zip-bomb всё равно
    не должен положить ноутбук с 8 ГБ.
    """
    import zipfile

    with zipfile.ZipFile(path) as archive:
        if sum(item.file_size for item in archive.infolist()) > 100_000_000:
            raise UnsupportedFormatError(f"{name}: слишком большой распакованный ODT")
        if "content.xml" not in archive.namelist():
            raise UnsupportedFormatError(f"{name}: в ODT нет content.xml")
        raw = archive.read("content.xml")

    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", raw.decode("utf-8", errors="ignore"), re.I):
        raise UnsupportedFormatError(f"{name}: ODT с DOCTYPE/ENTITY не принимается")
    # DTD/ENTITY отклонены выше; ODT — локальный файл человека.
    root = ET.fromstring(raw)  # noqa: S314
    lines = [
        "".join(element.itertext()).strip()
        for element in root.iter()
        if _local_name(element.tag) in ("p", "h")
    ]
    text = clean_text("\n".join(line for line in lines if line))
    if not text:
        raise UnsupportedFormatError(f"{name}: в ODT нет текста")
    return [
        RawRecord(
            text=text,
            provenance=Provenance(
                source_name=provenance.source_name,
                source_sha256=provenance.source_sha256,
                locator="odt",
                encoding=provenance.encoding,
            ),
            metadata={},
        )
    ]


def _read_pdf(path: Path, *, provenance: Provenance, name: str) -> list[RawRecord]:
    try:
        import pymupdf
    except ImportError as error:  # pragma: no cover - зависимость проекта
        raise UnsupportedFormatError("pymupdf не установлен") from error

    document = pymupdf.open(str(path))  # type: ignore[no-untyped-call]
    try:
        # pymupdf без аннотаций: итерация по объекту документа не типируется.
        pages = [
            document.load_page(index).get_text()  # type: ignore[no-untyped-call]
            for index in range(document.page_count)
        ]
    finally:
        document.close()  # type: ignore[no-untyped-call]
    text = clean_text("\n\n".join(pages))
    if not text:
        raise UnsupportedFormatError(
            f"{name}: в PDF нет текстового слоя. Скан нужно распознать OCR "
            "до импорта: иначе в корпус попадёт пустой документ."
        )
    return [
        RawRecord(
            text=text,
            provenance=Provenance(
                source_name=provenance.source_name,
                source_sha256=provenance.source_sha256,
                locator=f"pages:1-{len(pages)}",
                encoding="",
            ),
            metadata={},
        )
    ]


def _source_name(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.name


def read_source(path: Path, *, root: Path | None = None) -> ReadResult:
    """Прочитать один файл выгрузки.

    ``root`` — каталог, относительно которого записывается имя файла в
    происхождении. Абсолютный путь намеренно не сохраняется.
    """
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_FORMATS:
        raise UnsupportedFormatError(
            f"{path.name}: формат {suffix or '(без расширения)'} не поддерживается. "
            f"Допустимые: {', '.join(SUPPORTED_FORMATS)}"
        )
    if not path.is_file():
        raise UnsupportedFormatError(f"файл не найден: {path}")

    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    name = _source_name(path, root or path.parent)
    format_name = suffix.lstrip(".")

    if suffix == ".docx":
        provenance = Provenance(source_name=name, source_sha256=digest, locator="docx")
        records = _read_docx(path, provenance=provenance, name=name)
        return ReadResult(tuple(records), digest, len(data), format_name)
    if suffix == ".odt":
        provenance = Provenance(source_name=name, source_sha256=digest, locator="odt")
        records = _read_odt(path, provenance=provenance, name=name)
        return ReadResult(tuple(records), digest, len(data), format_name)
    if suffix == ".pdf":
        provenance = Provenance(source_name=name, source_sha256=digest, locator="pdf")
        records = _read_pdf(path, provenance=provenance, name=name)
        return ReadResult(tuple(records), digest, len(data), format_name)

    text, encoding = _decode(data, name)
    provenance = Provenance(
        source_name=name,
        source_sha256=digest,
        locator="text",
        encoding=encoding,
    )
    if suffix == ".json":
        records = _read_json(text, provenance=provenance, name=name)
    elif suffix in (".jsonl", ".ndjson"):
        records = _read_jsonl(text, provenance=provenance, name=name)
    elif suffix == ".csv":
        records = _read_csv(text, provenance=provenance, name=name)
    elif suffix == ".xml":
        records = _read_xml(text, provenance=provenance, name=name)
    else:
        records = _read_txt(text, provenance=provenance, name=name)

    return ReadResult(tuple(records), digest, len(data), format_name, encoding)


def iter_source_files(
    paths: list[Path],
    *,
    exclude: frozenset[Path] = frozenset(),
) -> list[Path]:
    """Развернуть каталоги в список файлов поддерживаемых форматов.

    Скрытые файлы и каталоги пропускаются: в них обычно служебный мусор
    (``.DS_Store``, ``~$документ.docx``). Неподдерживаемые расширения в
    каталоге не считаются ошибкой, но и не читаются. ``exclude`` — файлы
    служебные для самой сборки (например, JSON с основанием использования):
    они лежат рядом с выгрузкой, но не являются её документами.
    """
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            files.extend(
                sorted(
                    item
                    for item in path.rglob("*")
                    if item.is_file()
                    and item.resolve() not in exclude
                    and item.suffix.lower() in SUPPORTED_FORMATS
                    and not any(part.startswith(".") for part in item.relative_to(path).parts)
                    and not item.name.startswith("~$")
                )
            )
        elif path.is_file():
            if path.resolve() not in exclude:
                files.append(path)
        else:
            raise UnsupportedFormatError(f"путь не найден: {path}")
    if not files:
        raise UnsupportedFormatError("во входных данных нет файлов поддерживаемых форматов")
    return files
