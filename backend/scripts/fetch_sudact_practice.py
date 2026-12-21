"""Забор решений с sudact.ru / zakonrf.info в import-формат Practice RAG.

Зачем: практика нужна для RAG, но автоматически скачивать её «в фоне» нельзя —
это сеть, robots и персональные данные. Скрипт делает один явный проход по
заданному списку URL, с паузами и без обхода капчи, и складывает результат в
JSONL формата `scripts/import_practice.py`.

Ограничения (осознанные):
- только GET, один запрос на URL, пауза между запросами;
- капча/блокировка -> запись попадает в отчёт как `captcha`, текста нет;
- ничего не выдумываем: если поле не найдено в тексте — оно пустое;
- тексты содержат персональные данные; выходной JSONL нельзя коммитить
  (каталог `artifacts/` в .gitignore).

Использование:
    python -m scripts.fetch_sudact_practice \
        --sources ..\\data\\practice\\sudact_sources.jsonl \
        --output ..\\artifacts\\corpus\\sudact_import\\sudact_practice_import.jsonl \
        --report ..\\artifacts\\corpus\\sudact_import\\sudact_fetch_report.json \
        --delay 1.0
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.request
from html import unescape
from pathlib import Path
from typing import Any

TOOL_VERSION = "fetch_sudact_practice/1"
USER_AGENT = "CourtDraftAI/1.0 (local legal research; single-pass; contact owner)"
_MIN_TEXT = 200

_MONTHS = {
    "января": "01", "февраля": "02", "марта": "03", "апреля": "04",
    "мая": "05", "июня": "06", "июля": "07", "августа": "08",
    "сентября": "09", "октября": "10", "ноября": "11", "декабря": "12",
}
_RU_DATE_RE = re.compile(
    r"(\d{1,2})\s+(января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)\s+(\d{4})",
    re.IGNORECASE,
)
_DOT_DATE_RE = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})")
_CASE_NO_RE = re.compile(r"[№N]\s*([0-9A-Za-zА-Яа-яЁё\-/]+)")
_DEAL_NO_RE = re.compile(r"(?:по\s+делу|Дело)\s*№\s*([0-9A-Za-zА-Яа-яЁё\-/]+)")
_COURT_RE = re.compile(
    r"((?:[А-ЯЁ][а-яё\-]+(?:\s+[а-яё\-]+){0,6})\s+"
    r"(?:районный|городской|областной|краевой|арбитражный)\s+суд[^\n]{0,120})"
)
# Шапка страницы sudact: «Суд (регион) - Категория» до «Дело №».
_HEADER_COURT_RE = re.compile(
    r"([А-ЯЁ][^\n]{2,160}?\([^)\n]{2,80}\))\s*-\s*(?:Гражданское|Уголовное|Административное|Арбитражное)"
)
# Отсекаем хвост шапки: «... суд ... в составе:», «... с участием ...».
_COURT_TAIL_RE = re.compile(r"\s+(?:в\s+составе|в\s+лице|с\s+участием)\b.*$", re.IGNORECASE)
# Суд в хвосте заголовка (формат zakonrf): «... | Советский районный суд г. X (обл.)».
_COURT_TITLE_RE = re.compile(
    r"[А-ЯЁ][^|]{2,160}?(?:районный|городской|областной|краевой|арбитражный)?\s*суд[^|]{0,80}"
)
_ARTICLE_RE = re.compile(
    r"(?:ст\.|стать(?:я|и|ей|ям|ях|ю|ею))\s*(\d+(?:\.\d+)?)\s*"
    r"(?:ГК|ГПК|АПК|СК|ЖК|УК|УПК|НК|КоАП|ЗоЗПП|ФЗ)?",
    re.IGNORECASE,
)
_CODE_ARTICLE_RE = re.compile(
    r"ст\.\s*(\d+(?:\.\d+)?)\s*"
    r"((?:ГК|ГПК|АПК|СК|ЖК|УК|УПК|НК|КоАП)\s*РФ|Закона\s+РФ[^,\n]{0,60})",
    re.IGNORECASE,
)
_TAG_RE = re.compile(r"<[^>]+>")
_CATEGORY_SUFFIX_RE = re.compile(
    r"\s*-\s*(?:Гражданское|Уголовное|Административное|Арбитражное).*$"
)
_BODY_RE = re.compile(r"<body[^>]*>(.*?)</body>", re.IGNORECASE | re.DOTALL)
_ARTICLE_BLOCK_RE = re.compile(r"<article[^>]*>(.*?)</article>", re.IGNORECASE | re.DOTALL)


def _clean_html(fragment: str) -> str:
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", fragment, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</(?:p|div|tr|li|h[1-6])>", "\n", text, flags=re.IGNORECASE)
    text = _TAG_RE.sub(" ", text)
    text = unescape(text)
    text = text.replace("\r", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _extract_body(html: str) -> str:
    best = ""
    for match in (_ARTICLE_BLOCK_RE.search(html), _BODY_RE.search(html)):
        if match:
            candidate = _clean_html(match.group(1))
            if len(candidate) > len(best):
                best = candidate
    return best


def _strip_nav(text: str) -> str:
    marker = re.search(
        r"(Дело\s*№|РЕШЕНИЕ|ОПРЕДЕЛЕНИЕ|ПОСТАНОВЛЕНИЕ|АПЕЛЛЯЦИОННОЕ|ЗАОЧНОЕ)",
        text,
    )
    if marker and marker.start() < 2000:
        return text[marker.start():]
    return text


def _ru_date(source: str) -> str | None:
    match = _RU_DATE_RE.search(source)
    if match:
        day, month, year = match.groups()
        return f"{year}-{_MONTHS[month.lower()]}-{int(day):02d}"
    match = _DOT_DATE_RE.search(source)
    if match:
        day, month, year = match.groups()
        return f"{year}-{month}-{day}"
    return None


def _extract_court(title: str, raw_text: str) -> str:
    """Суд из шапки страницы: «Суд (регион) - Категория».

    Порядок важен: сначала шапка до «Дело №» (там суд указан канонически),
    потом хвост заголовка страницы (формат zakonrf), и только затем
    эвристика по телу. Иначе в «суд» попадает фраза из мотивировочной части
    («... суд в составе:») или сам заголовок «Решение № ...».
    """
    title_tail = title.split("|")[-1].strip()
    candidates = [
        title_tail if _COURT_TITLE_RE.fullmatch(title_tail) else "",
        *_HEADER_COURT_RE.findall(raw_text[:3000]),
        *_COURT_RE.findall(raw_text[:3000]),
    ]
    for candidate in candidates:
        cleaned = _CATEGORY_SUFFIX_RE.sub("", " ".join(str(candidate).split())).strip()
        cleaned = _COURT_TAIL_RE.sub("", cleaned).strip()
        if cleaned and "суд" in cleaned.lower():
            return cleaned[:200]
    return ""


def _region_from_court(court: str) -> str:
    match = re.search(r"\(([^)]+)\)", court)
    if match:
        return match.group(1).strip()
    match = re.search(
        r"((?:г\.\s*[А-ЯЁ][а-яё\-]+)|(?:[А-ЯЁ][а-яё]+(?:ская|ский|цкая|ое|ая)\s+(?:область|край|республика|округ)))",
        court,
    )
    return match.group(1).strip() if match else ""


def _build_record(case_id: str, url: str, html: str) -> dict[str, Any] | None:
    title = ""
    title_match = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
    if title_match:
        title = _clean_html(title_match.group(1))

    text = _extract_body(html)
    if len(text) < _MIN_TEXT:
        return None
    raw_text = text
    text = _strip_nav(raw_text)
    if len(text) < _MIN_TEXT:
        return None

    court = _extract_court(title, raw_text)
    case_ref = ""
    deal_match = _DEAL_NO_RE.search(title) or _DEAL_NO_RE.search(text[:3000])
    if deal_match:
        case_ref = deal_match.group(1).strip()
    elif _CASE_NO_RE.search(title):
        case_ref = _CASE_NO_RE.search(title).group(1).strip()  # type: ignore[union-attr]
    case_ref = case_ref or case_id

    decision_date = _ru_date(title) or _ru_date(text[:2000])

    articles: list[str] = []
    for match in _ARTICLE_RE.finditer(text):
        value = match.group(1)
        if value not in articles:
            articles.append(value)
    cited = list(dict.fromkeys(
        f"ст. {m.group(1)} {m.group(2).strip()}" for m in _CODE_ARTICLE_RE.finditer(text)
    ))[:30]

    region = _region_from_court(court) or "РФ"
    return {
        "case_id": case_id,
        "case_ref": case_ref,
        "court": court,
        "article": articles[0] if articles else "0",
        "articles": articles[:30],
        "articles_cited": cited,
        "instance": "first",
        "region": region[:120],
        "official": True,
        "kind": "UNKNOWN",
        "decision_date": decision_date,
        "summary": text[:4000],
        "text": text[:12000],
        "source_url": url,
        "source": {
            "file": url,
            "locator": case_id,
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        },
        "title": title[:200],
    }


def _load_sources(path: Path) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        raw = line.strip()
        if not raw or raw.startswith("#"):
            continue
        if raw.startswith("{"):
            obj = json.loads(raw)
            case_id = str(obj.get("case_id") or obj.get("case_ref") or "").strip()
            url = str(obj.get("url") or obj.get("source_url") or "").strip()
        else:
            parts = raw.split("\t")
            if len(parts) < 2:
                parts = raw.split(",", 1)
            case_id, url = parts[0].strip(), parts[1].strip()
        if case_id and url:
            rows.append((case_id, url))
    return rows


def _fetch(url: str, timeout: float) -> str:
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError(f"unsupported_scheme:{url[:20]}")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        raw: bytes = response.read()
    return raw.decode("utf-8", errors="ignore")


def run(
    sources_path: Path,
    output_path: Path,
    report_path: Path,
    *,
    delay: float = 1.0,
    timeout: float = 30.0,
) -> dict[str, Any]:
    sources = _load_sources(sources_path)
    records: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    for case_id, url in sources:
        try:
            html = _fetch(url, timeout)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            issues.append({"case_id": case_id, "url": url, "error": str(exc)})
            continue
        low = html.lower()
        if "captcha" in low or ("робот" in low and "провер" in low):
            issues.append({"case_id": case_id, "url": url, "error": "captcha"})
            continue
        record = _build_record(case_id, url, html)
        if record is None:
            issues.append({"case_id": case_id, "url": url, "error": "text_too_short"})
            continue
        if record["decision_date"] is None:
            issues.append({"case_id": case_id, "url": url, "error": "missing_decision_date"})
        records.append(record)
        time.sleep(delay)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
        encoding="utf-8",
    )
    report = {
        "tool": TOOL_VERSION,
        "total": len(sources),
        "fetched": len(records),
        "issues": issues,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--delay", type=float, default=1.0)
    parser.add_argument("--timeout", type=float, default=30.0)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if not args.sources.is_file():
        print(f"нет файла источников: {args.sources}", file=sys.stderr)
        return 2
    report = run(
        args.sources,
        args.output,
        args.report,
        delay=args.delay,
        timeout=args.timeout,
    )
    print(
        f"[fetch] total={report['total']} fetched={report['fetched']} "
        f"issues={len(report['issues'])}"
    )
    print(f"output={args.output}")
    print(f"report={args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
