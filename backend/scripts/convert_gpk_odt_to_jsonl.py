#!/usr/bin/env python3
"""Конвертер выгрузки ГПК РФ (ODT) в JSONL для import_laws.py.

Источник: локальный ODT-файл (выгрузка из правовой системы, например Гарант).
Скрипт извлекает статьи и формирует записи, совместимые с backend/scripts/import_laws.py.

Ограничения:
- stdlib only (zipfile + xml.etree.ElementTree)
- не придумывает текст: если тело статьи не извлечено, запись пропускается
- отбрасывает служебные пометки выгрузки (комментарии, ссылки "См.", сведения об изменениях)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CODE = "ГПК"
DEFAULT_EFFECTIVE_FROM = "2026-03-01"
DEFAULT_EDITION = (
    "Локальная выгрузка из файла пользователя (ГАРАНТ), "
    "требует проверки редакции специалистом"
)
DEFAULT_SOURCE_URL = "https://pravo.gov.ru/"

ARTICLE_HEADING_RE = re.compile(r"^Статья\s+(\d+(?:\.\d+)?)\.\s*(.*\S)?\s*$")
AMENDMENT_ARTICLE_RE = re.compile(
    r"^Статья\s+\d+(?:\.\d+)?\s+(?:изменена|дополнена|утратила|введена|исключена)\b",
    re.IGNORECASE,
)
STRUCTURAL_HEADING_RE = re.compile(
    r"^(?:Раздел|Глава|Подраздел)\s+([IVXLC]+\.?|\d+\.?)(\s|$)",
    re.IGNORECASE,
)
PART_HEADING_RE = re.compile(
    r"^Часть\s+([IVXLC]+\.?|первая|вторая|третья|четвертая|пятая)(\s|$)",
    re.IGNORECASE,
)

# Служебные строки выгрузки (не текст закона).
NOISE_EXACT = {
    "статья:",
    "информация об изменениях:",
    "комментарий:",
    "гарант:",
}
# Метка справочной системы в начале абзаца: снимаем, текст под ней сохраняем.
NOISE_LABEL_RE = re.compile(r"^(?:ГАРАНТ\s*:?)\s*", re.IGNORECASE)
NOISE_PREFIXES = (
    "см.",
    "комментарий",
    "консультантплюс:",
    "постатейный комментарий",
    "путеводитель",
    "о выявлении конституционно-правового смысла",
)
# Метаданные об изменениях (встречаются внутри блоков "Информация об изменениях").
AMENDMENT_META_RE = re.compile(
    r"^(?:"
    r"Статья\s+\d+(?:\.\d+)?\s+(?:изменена|дополнена|утратила|введена|исключена)\b"
    r"|Пункт\s+.*\b(?:изменен|дополнен|утратил|исключен|введен|в редакции)\b"
    r"|Часть\s+.*\b(?:изменена|дополнена|утратила|исключена|введена|в редакции)\b"
    r"|Абзац\s+.*\b(?:утратил|изменен|дополнен|исключен|признан)\b"
    r"|Федеральным\s+(?:конституционным\s+)?законом\b"
    r"|Законом\s+"
    r")",
    re.IGNORECASE,
)


@dataclass
class ArticleRaw:
    number: str
    title: str
    paragraphs: list[str]


def _local_name(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _iter_paragraphs(content_xml_bytes: bytes) -> list[tuple[str, str]]:
    """Возвращает список (tag, text) для p/h в порядке документа."""
    root = ET.fromstring(content_xml_bytes)  # noqa: S314 — локальный файл пользователя
    out: list[tuple[str, str]] = []
    for el in root.iter():
        name = _local_name(el.tag)
        if name not in {"p", "h"}:
            continue
        text = "".join(el.itertext())
        # Нормализуем переносы/неразрывные пробелы внутри абзаца, но сохраняем смысл.
        text = text.replace("\u00a0", " ").replace("\r\n", "\n").replace("\r", "\n")
        # Схлопываем пробелы внутри строки, оставляя непустой текст.
        text = re.sub(r"[ \t]+", " ", text).strip()
        # «ГАРАНТ:» — метка справочной системы, а не норма. Снимаем её,
        # текст под меткой оставляем: там может быть важное («Принят...»).
        text = NOISE_LABEL_RE.sub("", text).strip()
        out.append((name, text))
    return out


def _is_noise_line(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return True
    lowered = stripped.casefold()
    if lowered in NOISE_EXACT:
        return True
    for prefix in NOISE_PREFIXES:
        if lowered.startswith(prefix):
            return True
    return bool(AMENDMENT_META_RE.match(stripped))


def _is_structural_heading(tag: str, text: str) -> bool:
    stripped = text.strip()
    # h-теги в выгрузке ГПК - это структурные заголовки (Раздел/Глава).
    if tag == "h" and (
        STRUCTURAL_HEADING_RE.match(stripped)
        or PART_HEADING_RE.match(stripped)
        or stripped.lower().startswith(("раздел", "глава", "подраздел", "часть"))
    ):
        return True
    if STRUCTURAL_HEADING_RE.match(stripped):
        return True
    # "Часть первая/вторая..." как заголовок раздела, но не "Часть 2 изменена..." (это метаданные).
    return bool(PART_HEADING_RE.match(stripped) and not AMENDMENT_META_RE.match(stripped))


def _parse_articles(
    paragraphs: list[tuple[str, str]],
) -> tuple[list[ArticleRaw], list[dict[str, str]]]:
    articles: list[ArticleRaw] = []
    issues: list[dict[str, str]] = []
    current: ArticleRaw | None = None
    preamble_seen_article = False

    def flush_current() -> None:
        nonlocal current
        if current is None:
            return
        # Очистка тела: убираем шум, сохраняем порядок абзацев.
        cleaned: list[str] = []
        for para in current.paragraphs:
            if _is_noise_line(para):
                continue
            cleaned.append(para.strip())
        # Схлопываем последовательные пустые элементы (на всякий случай).
        final: list[str] = []
        for para in cleaned:
            if not para:
                continue
            if final and final[-1] == para:
                # точный дубль подряд - шум выгрузки
                continue
            final.append(para)
        current.paragraphs = final
        if not current.title:
            issues.append({"article": current.number, "reason": "missing_title"})
        if not final:
            issues.append({"article": current.number, "reason": "empty_body_after_cleanup"})
        else:
            articles.append(current)
        current = None

    for tag, text in paragraphs:
        if not text:
            # Пустую строку сохраняем только как разделитель внутри статьи.
            if current is not None:
                current.paragraphs.append("")
            continue

        # Служебная пометка об изменении статьи (не заголовок статьи).
        if AMENDMENT_ARTICLE_RE.match(text):
            # Не начинаем новую статью, просто игнорируем.
            continue

        m = ARTICLE_HEADING_RE.match(text)
        if m:
            number = m.group(1).strip()
            title = (m.group(2) or "").strip()
            # Нормализация номера: убираем лидирующие нули, но оставляем десятичные.
            number = _normalize_article_number(number)
            if not number:
                issues.append({"article": str(m.group(1)), "reason": "invalid_article_number"})
                continue
            flush_current()
            preamble_seen_article = True
            current = ArticleRaw(number=number, title=title, paragraphs=[])
            continue

        if not preamble_seen_article:
            # Преамбула/оглавление до первой статьи - пропускаем.
            continue

        # Структурные заголовки (Раздел/Глава/Подраздел/Часть) не входят в тело статьи.
        if _is_structural_heading(tag, text):
            continue

        if current is None:
            continue

        current.paragraphs.append(text)

    flush_current()
    return articles, issues


def _normalize_article_number(raw: str) -> str:
    raw = raw.strip().rstrip(".")
    if not raw:
        return ""
    # Разрешаем только цифры и одну точку для десятичных статей (например 446.1).
    if not re.fullmatch(r"\d+(?:\.\d+)?", raw):
        return ""
    if "." in raw:
        left, right = raw.split(".", 1)
        # Сохраняем десятичную часть как есть (446.1 != 446.10), но убираем лидирующие нули слева.
        left_norm = str(int(left))
        # Правая часть может быть "1" - оставляем как есть, но без пробелов.
        right_norm = right.lstrip("0") or "0"
        # Для случаев типа "222.1" -> "222.1". Не трогаем "222.10" если встретится.
        if right_norm != right and len(right) > 1:
            # неоднозначно, оставляем исходную правую часть
            right_norm = right
        return f"{left_norm}.{right_norm}"
    return str(int(raw))


def _build_record(article: ArticleRaw, *, source_file: str, source_sha256: str) -> dict[str, Any]:
    text = "\n".join(p for p in article.paragraphs if p != "")
    text = text.strip()
    title = article.title.strip()
    return {
        "code": CODE,
        "article": article.number,
        "text": text,
        "title": title,
        "effective_from": DEFAULT_EFFECTIVE_FROM,
        "effective_to": None,
        "part": "",
        "edition": DEFAULT_EDITION,
        "source_url": DEFAULT_SOURCE_URL,
        "source": {
            "file": source_file,
            "locator": f"art:{article.number}",
            "sha256": source_sha256,
        },
    }


def _dedupe_articles(articles: list[ArticleRaw]) -> tuple[list[ArticleRaw], list[dict[str, str]]]:
    seen: dict[str, ArticleRaw] = {}
    issues: list[dict[str, str]] = []
    order: list[str] = []
    for art in articles:
        if art.number in seen:
            issues.append({"article": art.number, "reason": "duplicate_article_number_skipped"})
            continue
        seen[art.number] = art
        order.append(art.number)
    return [seen[n] for n in order], issues


def convert_odt_to_jsonl(
    *,
    input_path: Path,
    output_path: Path,
    report_path: Path | None,
) -> dict[str, Any]:
    if not input_path.exists():
        raise FileNotFoundError(f"input not found: {input_path}")

    source_bytes = input_path.read_bytes()
    source_sha256 = hashlib.sha256(source_bytes).hexdigest()
    source_file = input_path.name

    with zipfile.ZipFile(input_path) as zf, zf.open("content.xml") as fh:
        content_xml = fh.read()

    paragraphs = _iter_paragraphs(content_xml)
    articles, parse_issues = _parse_articles(paragraphs)
    articles, dedupe_issues = _dedupe_articles(articles)

    records: list[dict[str, Any]] = []
    build_issues: list[dict[str, str]] = []
    for art in articles:
        rec = _build_record(art, source_file=source_file, source_sha256=source_sha256)
        # Финальная валидация минимальных требований задачи.
        if not rec["title"]:
            build_issues.append({"article": rec["article"], "reason": "missing_title_final"})
            continue
        if not rec["text"] or len(rec["text"]) < 5:
            build_issues.append({"article": rec["article"], "reason": "text_too_short_final"})
            continue
        # Защита от явных плейсхолдеров.
        lowered = rec["text"].casefold()
        if "todo" in lowered or "tbd" in lowered or "текст отсутствует" in lowered:
            build_issues.append({"article": rec["article"], "reason": "placeholder_text"})
            continue
        records.append(rec)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")

    report = {
        "tool": "convert_gpk_odt_to_jsonl/1",
        "input": str(input_path),
        "output": str(output_path),
        "source_file": source_file,
        "source_sha256": source_sha256,
        "counts": {
            "paragraphs_total": len(paragraphs),
            "articles_parsed_raw": len(articles) + len(
                [
                    i
                    for i in parse_issues
                    if i["reason"] in {"empty_body_after_cleanup", "missing_title"}
                ]
            ),
            "articles_after_dedupe": len(articles),
            "articles_emitted": len(records),
            "parse_issues": len(parse_issues),
            "dedupe_issues": len(dedupe_issues),
            "build_issues": len(build_issues),
        },
        "issues": parse_issues + dedupe_issues + build_issues,
    }

    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Конвертация ODT ГПК РФ в JSONL для import_laws.py"
    )
    parser.add_argument("--input", required=True, help="Путь к ODT файлу")
    parser.add_argument("--output", required=True, help="Путь к выходному JSONL")
    parser.add_argument("--report", default=None, help="Путь к JSON-отчёту (опционально)")
    args = parser.parse_args(argv)

    report = convert_odt_to_jsonl(
        input_path=Path(args.input),
        output_path=Path(args.output),
        report_path=Path(args.report) if args.report else None,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
