"""Перенос материалов дела в `data/gold/source` из каталога-хранилища.

Зачем отдельный шаг. Материалы приходят в разном виде: TXT из старых
выгрузок (cp1251), DOCX от юриста, каталоги-заглушки от нагрузочных
прогонов. Страница разметки ждёт простой набор TXT с понятными именами,
и делать это руками на каждом деле — та самая ручная работа, которую
инструмент должен убирать.

Почему PII маскируется здесь, а не «когда-нибудь потом». Материалы дел —
персональные данные (п.45). Между выгрузкой и разметкой нет человека,
который проверит каждую строку, поэтому обезличивание — обязательный шаг
конвейера, а не отдельная уборка. Если маскировка находит остаток, дело
не переносится: лучше пропустить дело, чем положить паспорт в разметку.

Скрипт не печатает текст документов — только идентификаторы и счётчики.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Iterable
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.masking import mask_text  # noqa: E402

DOC_SUFFIXES = {".txt", ".md", ".docx"}
STUB_RE = re.compile(r"^\s*(?:Строка|строка)\s+\d+\s+для генерации\.?\s*$")
CASE_NO_RE = re.compile(r"дел[оау]\s*№\s*([^\s,;)]{2,30})", re.IGNORECASE)
DOC_MARK_RE = re.compile(r"^\s*Документ\s+\d+[.:]?\s*")

DOC_TITLES: dict[str, str] = {
    "00_case_info": "00-сведения-о-деле",
    "01_claim": "01-иск",
    "02_response": "02-отзыв",
    "03_contract": "03-договор",
    "04_receipt": "04-расписка",
    "05_protocol": "05-протокол",
    "06_court_findings": "06-установленные-обстоятельства",
}

MIN_DOCS = 3
MIN_CHARS = 3000

# Признаки уже обезличенной выгрузки: судебная практика приходит с такими
# маркерами, и повторная маскировка портит текст — она принимает
# «Федерального Закона» за фамилию, а «дело № 2-7/2013» — за номер дела
# и заменяет их токенами. Проверяем маркеры и сырые PII-шаблоны.
ANON_MARKERS = ("ФИО", "<ОБЕЗЛИЧ", "Организация", "<НОМЕР>", "<ДОЛЖНОСТЬ>")
RAW_PII_PATTERNS = (
    re.compile(r"\b\d{2}\s?\d{2}\s?№?\s?\d{6}\b"),
    re.compile(r"\+7[\s\-]?\(?\d{3}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}"),
    re.compile(r"\b\d{3}-\d{3}-\d{3}[ -]?\d{2}\b"),
    re.compile(r"\b\d{3}\.\d{3}\.\d{3}[ -]?\d{2}\b"),
)


def has_raw_pii(text: str) -> bool:
    return any(pattern.search(text) for pattern in RAW_PII_PATTERNS)


def looks_anonymized(text: str) -> bool:
    return any(marker in text for marker in ANON_MARKERS) and not has_raw_pii(text)



def read_text_file(path: Path) -> str:
    """Прочитать TXT в одной из встречающихся кодировок."""
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "cp1251"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError(f"не удалось прочитать {path.name}")


def read_docx(path: Path) -> str:
    """Текст DOCX: абзацы и таблицы. Картинки не читаем — OCR не наш шаг."""
    from docx import Document  # type: ignore[import-not-found]

    document = Document(str(path))
    parts = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.extend(cell.text for cell in row.cells)
    return "\n".join(part for part in parts if part.strip())


def read_document(path: Path) -> str:
    if path.suffix.lower() == ".docx":
        return read_docx(path)
    return read_text_file(path)


def is_stub(text: str) -> bool:
    """Заглушка нагрузочного прогона: «Строка 12 для генерации»."""
    stripped = text.strip()
    if STUB_RE.match(stripped):
        return True
    return len(stripped) < 200


def strip_doc_mark(text: str) -> str:
    """Убрать служебную нумерацию «Документ 7.» из первой строки."""
    first, _, rest = text.partition("\n")
    return (DOC_MARK_RE.sub("", first) + "\n" + rest).strip()


def document_title(name: str, index: int) -> str:
    stem = Path(name).stem
    # Имя файла в хранилище: <хеш>_<имя>; хеш нужен только хранилищу.
    suffix = stem.split("_", 1)[-1] if "_" in stem else stem
    known = DOC_TITLES.get(suffix)
    if known is not None:
        return known
    cleaned = re.sub(r"[^\wа-яё\- ]+", "", suffix.lower()).strip().replace(" ", "-")
    return f"{index:02d}-{cleaned or 'документ'}"


def case_documents(case_dir: Path) -> list[tuple[str, str]]:
    files = sorted(
        path
        for path in case_dir.rglob("*")
        if path.is_file() and path.suffix.lower() in DOC_SUFFIXES
    )
    documents: list[tuple[str, str]] = []
    for index, path in enumerate(files, 1):
        try:
            text = read_document(path)
        except (ValueError, OSError):
            continue
        if is_stub(text):
            continue
        documents.append((document_title(path.name, index), strip_doc_mark(text)))
    return documents


def content_key(documents: Iterable[tuple[str, str]]) -> str:
    """Ключ дедупликации: одинаковый набор документов — одно дело."""
    digest = hashlib.sha256()
    for title, text in sorted(documents):
        digest.update(title.encode("utf-8"))
        digest.update(re.sub(r"\s+", " ", text).strip().lower().encode("utf-8"))
    return digest.hexdigest()[:16]


def case_id_from_text(documents: Iterable[tuple[str, str]], fallback: str) -> str:
    """Номер дела как идентификатор; заглушки вроде «<НОМЕР>» не годятся.

    В обезличенных выгрузках номер часто заменён на «<НОМЕР>». Такой
    идентификатор бесполезен юристу и совпадает у всех дел сразу.
    """
    for _, text in documents:
        match = CASE_NO_RE.search(text)
        if match is None:
            continue
        slug = re.sub(r"[^\w]+", "-", match.group(1)).strip("-").lower()
        if not slug or "номер" in slug or not re.search(r"\d", slug):
            continue
        return f"case-{slug}"
    return fallback


def prepare_documents(
    documents: Iterable[tuple[str, str]], secret: str
) -> list[tuple[str, str]]:
    """Обезличить только сырые документы; готовые выгрузки не искажать.

    Повторная маскировка ломает правовые тексты: детектор принимает
    «Федерального Закона» за фамилию. Поэтому уже обезличенная выгрузка
    проходит как есть, а сырая — через `mask_text` с проверкой остатка.
    """
    prepared: list[tuple[str, str]] = []
    for title, text in documents:
        if looks_anonymized(text):
            prepared.append((title, text))
            continue
        result = mask_text(text, secret=secret)
        if not result.safe or has_raw_pii(result.text):
            raise ValueError(f"{title}: обезличивание не подтвердило безопасность")
        prepared.append((title, result.text))
    return prepared


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Перенос материалов дел в data/gold/source")
    parser.add_argument("--source", required=True, help="Каталог с каталогами дел")
    parser.add_argument("--out", required=True, help="Куда положить (data/gold/source)")
    parser.add_argument("--min-docs", type=int, default=MIN_DOCS)
    parser.add_argument("--min-chars", type=int, default=MIN_CHARS)
    parser.add_argument("--secret", default="gold-local-masking")
    parser.add_argument("--dry-run", action="store_true", help="Только показать")
    args = parser.parse_args(argv)

    source = Path(args.source)
    if not source.is_dir():
        print(f"источник не найден: {source}")
        return 2

    seen: dict[str, str] = {}
    used_ids: dict[str, int] = {}
    imported: list[dict[str, object]] = []
    skipped_dup = 0
    skipped_small = 0
    skipped_unsafe = 0

    for case_dir in sorted(p for p in source.iterdir() if p.is_dir()):
        documents = case_documents(case_dir)
        total = sum(len(text) for _, text in documents)
        if len(documents) < args.min_docs or total < args.min_chars:
            skipped_small += 1
            continue
        key = content_key(documents)
        if key in seen:
            skipped_dup += 1
            continue
        seen[key] = case_dir.name
        case_id = case_id_from_text(documents, f"vm-{key}")
        # Номер дела не уникален: копии и разные дела с одним номером в
        # выгрузке встречаются. Второй каталог с тем же именем молча
        # перезаписал бы первый.
        if case_id in used_ids:
            used_ids[case_id] += 1
            case_id = f"{case_id}-{used_ids[case_id]}"
        else:
            used_ids[case_id] = 1
        try:
            prepared = prepare_documents(documents, args.secret)
        except (ValueError, RuntimeError):
            skipped_unsafe += 1
            continue

        imported.append({"case_id": case_id, "docs": len(prepared), "chars": total})
        if args.dry_run:
            continue
        target = Path(args.out) / case_id
        target.mkdir(parents=True, exist_ok=True)
        for title, text in prepared:
            (target / f"{title}.txt").write_text(text, encoding="utf-8")
        (target / "manifest.json").write_text(
            json.dumps(
                {"case_id": case_id, "source": case_dir.name, "docs": len(prepared)},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    for item in imported:
        print(f"{item['case_id']}: документов {item['docs']}, символов {item['chars']}")
    print(
        f"перенесено: {len(imported)}, пропущено мелких: {skipped_small}, "
        f"дублей: {skipped_dup}, не обезличено: {skipped_unsafe}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
