"""Разбор выгрузки дела одним Markdown-файлом на документы.

Зачем. Материалы приходят то папкой с TXT, то DOCX, то одним файлом, где
документы разделены заголовками. Странице нужны отдельные документы с
понятными именами: по ним она показывает цитату в контексте.

Что важно:

* раздел «контрольные цифры» и «проверка соответствия» — это **ответы**, а
  не материалы дела. Они уходят в `CONTROL.md`, который нарезчик
  кандидатов пропускает: иначе разметчик видит готовый ответ прямо в тексте;
* персональные данные маскируются до записи. Если после маскировки остаётся
  номер паспорта или телефон, дело не пишется — лучше остановиться, чем
  положить ПИИ в разметку.

Скрипт не печатает текст документов — только имена файлов и счётчики.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.masking import mask_text  # noqa: E402

DOC_HEADING_RE = re.compile(r"^##\s+ДОКУМЕНТ\s+(\d+)[.:]?\s*(.*)$", re.IGNORECASE)
CASE_NO_RE = re.compile(r"дел[оау]\s*№\s*([^\s,;()]{2,30})", re.IGNORECASE)
#: Служебные пометки составителя в тексте документа. Это не материал дела.
META_PREFIXES = ("связь с делом:", "проверка типовых ошибок", "допустимые ответы:")
#: Узкая проверка остатков: паспорт рядом со словом «паспорт» и телефон.
#: Широкий шаблон «2+2+6 цифр» ловил номера банковских счетов (л/с, ИНН) и
#: останавливал импорт на ровном месте.
RAW_PASSPORT_RE = re.compile(r"паспорт[^\d\n]{0,24}\d{2}\s?\d{2}\s?\d{6}", re.IGNORECASE)
RAW_PHONE_RE = re.compile(r"\+7[\s\-]?\(?\d{3}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}")


def _configure_stdio() -> None:
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "cp1251"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError(f"не удалось прочитать {path.name}")


def split_documents(text: str) -> tuple[list[tuple[int, str, str]], list[str]]:
    """Разделить файл на документы и служебные разделы (ответы, проверки)."""
    documents: list[tuple[int, str, str]] = []
    control: list[str] = []
    current: list[str] = []
    current_kind = "control"
    current_number = 0
    current_title = ""

    def flush() -> None:
        body = "\n".join(current).strip()
        if not body:
            return
        if current_kind == "document":
            documents.append((current_number, current_title, body))
        else:
            control.append(body)

    for line in text.splitlines():
        if line.startswith("## "):
            flush()
            current = []
            match = DOC_HEADING_RE.match(line)
            if match is not None:
                current_kind = "document"
                current_number = int(match.group(1))
                current_title = match.group(2).strip() or f"документ-{current_number}"
            else:
                current_kind = "control"
                control.append(line[3:].strip())
            continue
        current.append(line)
    flush()
    return documents, [part for part in control if part.strip()]


def slugify(title: str) -> str:
    lowered = title.lower().replace("ё", "е")
    cleaned = re.sub(r"[^\wа-я\- ]+", "", lowered)
    return re.sub(r"[\s_]+", "-", cleaned).strip("-")[:60] or "документ"


def case_id_from_text(text: str) -> str | None:
    match = CASE_NO_RE.search(text)
    if match is None:
        return None
    slug = re.sub(r"[^\w]+", "-", match.group(1)).strip("-").lower()
    return f"case-{slug}" if slug else None


def clean_markdown(text: str) -> str:
    """Убрать разметку Markdown и служебные пометки составителя.

    «**Цена иска:** 103 163» превращается в «Цена иска: 103 163» — юрист
    видит текст документа, а не вёрстку. Блоки «Связь с делом: …» — это
    комментарий к документу, а не документ; в разметку они попадать не
    должны.
    """
    cleaned = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    lines: list[str] = []
    for line in cleaned.splitlines():
        stripped = re.sub(r"^\s*#{1,6}\s*", "", line)
        if stripped.strip().lower().startswith(META_PREFIXES):
            continue
        if re.fullmatch(r"\s*\|?[\s:|-]+\|?\s*", stripped) and "-" in stripped:
            continue
        lines.append(stripped)
    return "\n".join(lines)


def mask(text: str, secret: str) -> str:
    result = mask_text(text, secret=secret)
    leaked = RAW_PASSPORT_RE.search(result.text) or RAW_PHONE_RE.search(result.text)
    if not result.safe or leaked is not None:
        raise ValueError("обезличивание не подтвердило безопасность")
    return result.text


def import_markdown(
    source: Path, out_dir: Path, secret: str, case_id: str | None = None
) -> dict[str, object]:
    text = read_text(source)
    documents, control = split_documents(text)
    if not documents:
        raise ValueError("в файле нет разделов «## ДОКУМЕНТ N»")
    resolved_case = case_id or case_id_from_text(text) or source.stem
    if not re.fullmatch(r"[A-Za-z0-9-]{3,64}", resolved_case):
        raise ValueError(f"идентификатор дела не годится для пути: {resolved_case!r}")

    prepared: list[dict[str, object]] = []
    for number, title, body in documents:
        cleaned = clean_markdown(body)
        masked = mask(cleaned, secret)
        prepared.append(
            {
                "name": f"{number:02d}-{slugify(title)}.txt",
                "text": masked,
                "chars": len(cleaned),
            }
        )

    control_text = mask(clean_markdown("\n\n".join(control)), secret) if control else ""
    return {"case_id": resolved_case, "documents": prepared, "control": control_text}


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = argparse.ArgumentParser(description="Разобрать дело из Markdown на документы")
    parser.add_argument("--source", required=True, type=Path, help="Файл .md")
    parser.add_argument("--out", required=True, type=Path, help="Каталог data/gold/source")
    parser.add_argument("--case", default=None, help="Идентификатор дела (иначе из текста)")
    parser.add_argument("--secret", default="gold-local-masking")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    try:
        result = import_markdown(args.source, args.out, args.secret, args.case)
    except (ValueError, OSError) as error:
        print(f"не разобрано: {error}")
        return 1

    case_id = str(result["case_id"])
    documents = result["documents"]
    assert isinstance(documents, list)
    target = args.out / case_id

    for document in documents:
        print(f"  {document['name']}: {document['chars']} знаков")
    if result["control"]:
        print("  CONTROL.md: служебный раздел, в разметку не попадает")
    print(f"документов: {len(documents)}, дело: {case_id}")
    if args.dry_run:
        return 0

    target.mkdir(parents=True, exist_ok=True)
    for document in documents:
        (target / str(document["name"])).write_text(str(document["text"]), encoding="utf-8")
    if result["control"]:
        (target / "CONTROL.md").write_text(str(result["control"]), encoding="utf-8")
    (target / "manifest.json").write_text(
        json.dumps(
            {"case_id": case_id, "source": args.source.name, "docs": len(documents)},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"записано: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
