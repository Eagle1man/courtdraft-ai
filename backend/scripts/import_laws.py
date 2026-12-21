"""Импорт официальных выгрузок норм в laws.jsonl (offline, strict).

Инструмент пополняет корпус норм из уже полученных официальных выгрузок.
Он НЕ скачивает источники, НЕ генерирует и НЕ переписывает тексты норм,
НЕ снимает статус ``official-unverified`` и НЕ строит индекс.

Форматы входа (--input):
  - JSONL: один JSON-объект на строку (rag-формат или плоская запись);
  - JSON: массив объектов или объект реестра с ``articles[]``.

Обязательные поля записи:
  code, article, text, title, effective_from (ISO), effective_to (ISO|null),
  part (по умолчанию ""), и источник: source_url (https, allowlist) ИЛИ
  source.locator (строка).

Проверки:
  - код из allowlist;
  - effective_from — ISO-дата, не в будущем;
  - effective_to — ISO-дата или null, не раньше effective_from;
  - text непустой и не плейсхолдер;
  - text без HTML-разметки;
  - text без признаков prompt injection;
  - source_url только https и хост из allowlist.

Дедуп: ключ ``code + article + part + effective_from + edition``.
Повтор во входе или уже существующая запись в корпусе -> ``duplicate``.

Запись атомарная (temp + replace). При ошибке корпус не меняется.
Отчёт JSON без текстов норм.

Коды возврата:
  0 — ошибок/отклонённых нет;
  3 — есть отклонённые записи;
  2 — ошибка входа/формата (корпус не менялся).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

# sys.path bootstrap: запуск как ``python scripts/import_laws.py`` или ``-m scripts.import_laws``.
_BACKEND_DIR = Path(__file__).resolve().parents[1]
_PROJECT_DIR = _BACKEND_DIR.parent
for _path in (str(_BACKEND_DIR), str(_PROJECT_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from app.ingestion.injection import find_injection  # noqa: E402

TOOL_VERSION = "import_laws/1"

# Допустимые коды нормативных актов для импорта. Ограничение осознанное:
# инструмент пополняет корпус только известными кодексами РФ, чтобы случайная
# выгрузка/чужой файл не попал в legal RAG под видом нормы.
ALLOWED_CODES: frozenset[str] = frozenset(
    {"ГК", "ГПК", "УК", "УПК", "СК", "КАС", "АПК", "ТК", "НК"}
)

# Официальные источники публикации правовых актов. Allowlist нужен для того,
# чтобы импорт не принимал произвольные URL как "официальный" источник.
# pravo.gov.ru / publication.pravo.gov.ru — официальный портал правовой
# информации; vsrf.ru — официальный сайт Верховного Суда РФ.
ALLOWED_SOURCE_HOSTS: frozenset[str] = frozenset(
    {"pravo.gov.ru", "publication.pravo.gov.ru", "vsrf.ru"}
)

_PLACEHOLDER_RE = re.compile(
    r"^(?:"
    r"todo|tbd|n/?a|none|null|"
    r"текст\s+отсутствует|нет\s+текста|не\s+указано|"
    r"<[^>]+>|\[текст\]|\(текст\)|-+"
    r")$",
    re.IGNORECASE,
)

_HTML_TAG_RE = re.compile(
    r"(?i)<\s*/?\s*(?:p|div|br|span|table|tr|td|th|ul|ol|li|a|h[1-6]|script|style|html|body|head|meta|link|img)\b[^>]*>"
)
_HTML_ENTITY_RE = re.compile(r"&(?:nbsp|amp|lt|gt|quot|#\d+|#x[0-9a-f]+);", re.IGNORECASE)


class ImportInputError(ValueError):
    """Некорректный вход (файл/формат), корпус не должен меняться."""


@dataclass
class RecordIssue:
    code: str
    article: str
    reason: str

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "article": self.article, "reason": self.reason}


@dataclass
class ImportReport:
    tool: str = TOOL_VERSION
    dry_run: bool = False
    corpus: str = ""
    parsed: int = 0
    imported: int = 0
    duplicates: int = 0
    rejected: int = 0
    issues: list[RecordIssue] = field(default_factory=list)

    def add_issue(self, *, code: str, article: str, reason: str) -> None:
        self.issues.append(RecordIssue(code=code, article=article, reason=reason))
        if reason == "duplicate":
            self.duplicates += 1
        else:
            self.rejected += 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "dry_run": self.dry_run,
            "corpus": self.corpus,
            "counts": {
                "parsed": self.parsed,
                "imported": self.imported,
                "duplicates": self.duplicates,
                "rejected": self.rejected,
            },
            "issues": [issue.as_dict() for issue in self.issues],
        }


@dataclass(frozen=True)
class LawRecord:
    code: str
    article: str
    title: str
    text: str
    effective_from: date
    effective_to: date | None
    part: str
    edition: str
    source_url: str
    source: dict[str, Any]
    dedupe_key: str

    def to_corpus_row(self) -> dict[str, Any]:
        # Поля совместимы с существующим laws.jsonl / law_coverage / laws.py.
        row: dict[str, Any] = {
            "article": self.article,
            "code": self.code,
            "edition": self.edition,
            "effective_from": self.effective_from.isoformat(),
            "effective_to": self.effective_to.isoformat() if self.effective_to else None,
            "id": self.dedupe_key[:24],
            "part": self.part,
            "source": self.source,
            "source_url": self.source_url,
            "text": self.text,
            "title": self.title,
        }
        return row


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return " ".join(value.split()).strip()
    return " ".join(str(value).split()).strip()


def _normalize_code(value: Any) -> str:
    code = _clean_text(value).upper().replace("Ё", "Е")
    code = " ".join(code.split())
    # Допускаем "ГК РФ" / "ГК" как эквивалент для allowlist.
    if code.endswith(" РФ"):
        code = code[:-3].strip()
    return code


def _normalize_article(value: Any) -> str:
    article = _clean_text(value)
    return article.rstrip(".")


def _normalize_part(value: Any) -> str:
    return _clean_text(value)


def _parse_iso_date(value: Any, *, field_name: str) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError as exc:
        raise ValueError(f"invalid:{field_name}") from exc


def _host_allowed(host: str) -> bool:
    host = (host or "").strip().lower()
    return any(
        host == domain or host.endswith("." + domain) for domain in ALLOWED_SOURCE_HOSTS
    )


def _is_placeholder(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return True
    if _PLACEHOLDER_RE.fullmatch(stripped):
        return True
    # Very short text without meaningful content is also a placeholder.
    return len(stripped) < 5


def _contains_html(text: str) -> bool:
    return bool(_HTML_TAG_RE.search(text) or _HTML_ENTITY_RE.search(text))


def _normalize_source_url(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    url = value.strip()
    if not url:
        return ""
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        # Возвращаем как есть для диагностики (валидатор отклонит).
        return url
    return url


def _source_locator(source: Any) -> str:
    if not isinstance(source, dict):
        return ""
    locator = source.get("locator")
    return _clean_text(locator)


def _normalize_source(source: Any) -> dict[str, Any]:
    if not isinstance(source, dict):
        return {}
    out: dict[str, Any] = {}
    for key in ("file", "locator", "sha256"):
        value = source.get(key)
        if isinstance(value, str) and value.strip():
            out[key] = value.strip()
    return out


def _dedupe_key(*, code: str, article: str, part: str, effective_from: date, edition: str) -> str:
    return "|".join(
        [
            code.casefold(),
            article.casefold(),
            part.casefold(),
            effective_from.isoformat(),
            edition.casefold().strip(),
        ]
    )


def _default_corpus_path() -> Path:
    root = Path(__file__).resolve().parents[2]
    return root / "artifacts" / "corpus" / "official-unverified" / "rag" / "laws.jsonl"


def _load_jsonl_items(path: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ImportInputError(f"cannot_read_file:{path}: {exc}") from exc
    for line_no, line in enumerate(lines, start=1):
        text = line.strip()
        if not text:
            continue
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ImportInputError(f"invalid_json:{path.name}:line:{line_no}:{exc.msg}") from exc
        if not isinstance(payload, dict):
            raise ImportInputError(f"invalid_record:line:{line_no}:not_object")
        items.append(payload)
    return items


def _load_json_items(path: Path) -> list[dict[str, Any]]:
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ImportInputError(f"cannot_read_file:{path}: {exc}") from exc
    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ImportInputError(f"invalid_json:{path.name}:{exc.msg}") from exc

    if isinstance(payload, list):
        items = payload
        code_default = ""
    elif isinstance(payload, dict):
        # Реестр-формат: {code, ..., articles: [...]}
        if isinstance(payload.get("articles"), list):
            code_default = _normalize_code(payload.get("code"))
            items = []
            for raw in payload["articles"]:
                if not isinstance(raw, dict):
                    raise ImportInputError("invalid_record:not_object")
                item = dict(raw)
                item.setdefault("code", code_default)
                # registry names -> rag names
                if "effective_from" not in item and "valid_from" in item:
                    item["effective_from"] = item.get("valid_from")
                if "effective_to" not in item and "valid_to" in item:
                    item["effective_to"] = item.get("valid_to")
                # source in registry is filename string; locator separate.
                src = item.get("source")
                locator = item.get("locator")
                if isinstance(src, str) and locator:
                    item["source"] = {"file": src, "locator": str(locator)}
                items.append(item)
            return items
        for key in ("items", "records", "laws"):
            value = payload.get(key)
            if isinstance(value, list):
                items = value
                code_default = _normalize_code(payload.get("code"))
                break
        else:
            raise ImportInputError("invalid_json:expected_array_or_object_with_items")
    else:
        raise ImportInputError("invalid_json:expected_array_or_object")

    result: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise ImportInputError(f"invalid_record:{index}:not_object")
        normalized = dict(item)
        if code_default and not _clean_text(normalized.get("code")):
            normalized["code"] = code_default
        if "effective_from" not in normalized and "valid_from" in normalized:
            normalized["effective_from"] = normalized.get("valid_from")
        if "effective_to" not in normalized and "valid_to" in normalized:
            normalized["effective_to"] = normalized.get("valid_to")
        result.append(normalized)
    return result


def load_input_items(path: Path) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".jsonl":
        return _load_jsonl_items(path)
    try:
        return _load_json_items(path)
    except ImportInputError as exc:
        # Фолбэк: JSONL с нестандартным расширением.
        if str(exc).startswith("invalid_json:"):
            try:
                return _load_jsonl_items(path)
            except ImportInputError:
                raise exc from None
        raise


def _load_registry_index(path: Path) -> dict[tuple[str, str], dict[str, str]]:
    """Загружает реестр(ы) и возвращает индекс (code, article) -> {title, edition}."""
    if not path.exists():
        raise ImportInputError(f"registry_not_found:{path}")
    files: list[Path]
    if path.is_dir():
        files = sorted(p for p in path.glob("*.json") if p.is_file())
        if not files:
            raise ImportInputError(f"registry_empty_dir:{path}")
    else:
        files = [path]

    index: dict[tuple[str, str], dict[str, str]] = {}
    for file_path in files:
        try:
            payload = json.loads(file_path.read_text(encoding="utf-8"))
        except OSError as exc:
            raise ImportInputError(f"cannot_read_registry:{file_path}: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise ImportInputError(f"invalid_registry_json:{file_path.name}:{exc.msg}") from exc
        if not isinstance(payload, dict):
            raise ImportInputError(f"invalid_registry:{file_path.name}:expected_object")
        code = _normalize_code(payload.get("code"))
        articles = payload.get("articles")
        if not code or not isinstance(articles, list):
            # Может быть это не реестр, а что-то другое.
            raise ImportInputError(f"invalid_registry:{file_path.name}:missing_code_or_articles")
        for raw in articles:
            if not isinstance(raw, dict):
                continue
            article = _normalize_article(raw.get("article"))
            if not article:
                continue
            key = (code, article.casefold())
            index[key] = {
                "title": _clean_text(raw.get("title")),
                "edition": _clean_text(raw.get("edition")),
                "code": code,
                "article": article,
            }
    return index


def _verify_registry(
    record_code: str,
    record_article: str,
    record_title: str,
    record_edition: str,
    registry_index: dict[tuple[str, str], dict[str, str]],
) -> str | None:
    key = (record_code, record_article.casefold())
    entry = registry_index.get(key)
    if entry is None:
        return "registry_mismatch:not_found"
    reg_title = " ".join(entry.get("title", "").split()).strip().casefold()
    rec_title = " ".join(record_title.split()).strip().casefold()
    if reg_title != rec_title:
        return "registry_mismatch:title"
    reg_edition = " ".join(entry.get("edition", "").split()).strip().casefold()
    rec_edition = " ".join(record_edition.split()).strip().casefold()
    if reg_edition != rec_edition:
        return "registry_mismatch:edition"
    return None


def _validate_record(
    raw: dict[str, Any],
    *,
    index: int,
    registry_index: dict[tuple[str, str], dict[str, str]] | None,
) -> tuple[LawRecord | None, RecordIssue | None]:
    code_raw = raw.get("code")
    article_raw = raw.get("article")
    code = _normalize_code(code_raw)
    article = _normalize_article(article_raw)

    # code/article нужны для отчёта даже при ошибке.
    report_code = code or _clean_text(code_raw)
    report_article = article or _clean_text(article_raw)

    if not code:
        return None, RecordIssue(code=report_code, article=report_article, reason="missing:code")
    if code not in ALLOWED_CODES:
        return None, RecordIssue(code=report_code, article=report_article, reason="invalid:code")
    if not article:
        return None, RecordIssue(code=report_code, article=report_article, reason="missing:article")

    title = _clean_text(raw.get("title"))
    if not title:
        return None, RecordIssue(code=report_code, article=report_article, reason="missing:title")

    # part по умолчанию ""
    part = _normalize_part(raw.get("part")) if "part" in raw else ""
    if raw.get("part") is None and "part" in raw:
        part = ""
    if not isinstance(raw.get("part", ""), (str, type(None))):
        # Нестроковой part — приведём к строке безопасно.
        part = _normalize_part(raw.get("part"))

    text = raw.get("text")
    if not isinstance(text, str) or not text.strip():
        return None, RecordIssue(code=report_code, article=report_article, reason="missing:text")
    text_clean = text.strip()
    if _is_placeholder(text_clean):
                return None, RecordIssue(
            code=report_code, article=report_article, reason="invalid:text_placeholder"
        )
    if _contains_html(text_clean):
        return None, RecordIssue(code=report_code, article=report_article, reason="invalid:html")
    injection = find_injection(text_clean)
    if injection:
                return None, RecordIssue(
            code=report_code, article=report_article, reason="rejected:injection"
        )

    # Даты
    if "effective_from" not in raw or raw.get("effective_from") in (None, ""):
                return None, RecordIssue(
            code=report_code, article=report_article, reason="missing:effective_from"
        )
    try:
        effective_from = _parse_iso_date(raw.get("effective_from"), field_name="effective_from")
    except ValueError:
                return None, RecordIssue(
            code=report_code, article=report_article, reason="invalid:effective_from"
        )
    if effective_from is None:
                return None, RecordIssue(
            code=report_code, article=report_article, reason="invalid:effective_from"
        )
    if effective_from > date.today():
                return None, RecordIssue(
            code=report_code, article=report_article, reason="invalid:effective_from_future"
        )

    effective_to: date | None = None
    if "effective_to" not in raw:
        # Поле обязательное по spec (ISO|null) — отсутствие считаем ошибкой.
                return None, RecordIssue(
            code=report_code, article=report_article, reason="missing:effective_to"
        )
    raw_to = raw.get("effective_to")
    if raw_to is None or (isinstance(raw_to, str) and not raw_to.strip()):
        effective_to = None
    else:
        try:
            effective_to = _parse_iso_date(raw_to, field_name="effective_to")
        except ValueError:
                    return None, RecordIssue(
            code=report_code, article=report_article, reason="invalid:effective_to"
        )
        if effective_to is None:
                    return None, RecordIssue(
            code=report_code, article=report_article, reason="invalid:effective_to"
        )
        if effective_to < effective_from:
                    return None, RecordIssue(
            code=report_code, article=report_article, reason="invalid:date_range"
        )

    edition = _clean_text(raw.get("edition"))

    # Источник: source_url (https) или source с locator.
    source_url = _normalize_source_url(raw.get("source_url"))
    source = _normalize_source(raw.get("source"))
    locator = _source_locator(raw.get("source"))

    has_https_source_url = False
    if source_url:
        parts = urlsplit(source_url)
        if parts.scheme != "https" or not parts.netloc:
            # http or invalid scheme
            if parts.scheme == "http":
                return None, RecordIssue(
                    code=report_code,
                    article=report_article,
                    reason="invalid:source_url_not_https",
                )
            return None, RecordIssue(
                code=report_code, article=report_article, reason="invalid:source_url"
            )
        host = (parts.hostname or "").strip().lower()
        if not _host_allowed(host):
            return None, RecordIssue(
                code=report_code, article=report_article, reason="invalid:source_host"
            )
        has_https_source_url = True
        source_url = source_url
    else:
        # No source_url: source.locator is required.
        if not locator:
            return None, RecordIssue(
                code=report_code, article=report_article, reason="missing:source"
            )
    # Если есть source_url (валидный) — ок. Если нет, но есть locator — ок.
    if not has_https_source_url and not locator:
        return None, RecordIssue(code=report_code, article=report_article, reason="missing:source")

    # Сверка с реестром.
    if registry_index is not None:
        mismatch = _verify_registry(code, article, title, edition, registry_index)
        if mismatch is not None:
            return None, RecordIssue(code=report_code, article=report_article, reason=mismatch)

    # Нормализуем source: гарантируем locator если был.
    if locator and "locator" not in source:
        source["locator"] = locator
    if not source and has_https_source_url:
        # Минимальный source для трассируемости.
        source = {"locator": source_url}

    record = LawRecord(
        code=code,
        article=article,
        title=title,
        text=text_clean,
        effective_from=effective_from,
        effective_to=effective_to,
        part=part,
        edition=edition,
        source_url=source_url,
        source=source,
        dedupe_key=_dedupe_key(
            code=code,
            article=article,
            part=part,
            effective_from=effective_from,
            edition=edition,
        ),
    )
    return record, None


def _load_corpus_rows(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ImportInputError(f"cannot_read_corpus:{path}: {exc}") from exc
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(lines, start=1):
        text = line.strip()
        if not text:
            continue
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ImportInputError(
                f"invalid_corpus_json:{path.name}:line:{line_no}:{exc.msg}"
            ) from exc
        if not isinstance(payload, dict):
            raise ImportInputError(f"invalid_corpus_record:{path.name}:line:{line_no}")
        rows.append(payload)
    return rows


def _existing_dedupe_keys(rows: list[dict[str, Any]]) -> set[str]:
    keys: set[str] = set()
    for row in rows:
        code = _normalize_code(row.get("code"))
        article = _normalize_article(row.get("article"))
        if not code or not article:
            continue
        part = _normalize_part(row.get("part"))
        edition = _clean_text(row.get("edition"))
        ef_raw = row.get("effective_from")
        try:
            effective_from = _parse_iso_date(ef_raw, field_name="effective_from")
        except ValueError:
            continue
        if effective_from is None:
            continue
        keys.add(
            _dedupe_key(
                code=code,
                article=article,
                part=part,
                effective_from=effective_from,
                edition=edition,
            )
        )
    return keys


def _atomic_write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    payload = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    try:
        tmp_path.write_text(payload, encoding="utf-8", newline="\n")
        tmp_path.replace(path)
    except Exception:
        # Не оставляем временный файл; корпус не трогаем (replace атомарный).
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def run_import(args: argparse.Namespace) -> ImportReport:
    input_path: Path = args.input
    corpus_path: Path = args.corpus
    registry_path: Path | None = args.registry

    raw_items = load_input_items(input_path)
    if args.limit is not None:
        if args.limit < 0:
            raise ImportInputError("invalid_limit")
        raw_items = raw_items[: args.limit]

    registry_index: dict[tuple[str, str], dict[str, str]] | None = None
    if registry_path is not None:
        registry_index = _load_registry_index(registry_path)

    existing_rows = _load_corpus_rows(corpus_path)
    existing_keys = _existing_dedupe_keys(existing_rows)

    report = ImportReport(dry_run=bool(args.dry_run), corpus=str(corpus_path))
    report.parsed = len(raw_items)

    accepted: list[LawRecord] = []
    seen: set[str] = set()

    for index, raw in enumerate(raw_items):
        record, issue = _validate_record(raw, index=index, registry_index=registry_index)
        if issue is not None:
            report.add_issue(code=issue.code, article=issue.article, reason=issue.reason)
            continue
        assert record is not None
        if record.dedupe_key in seen or record.dedupe_key in existing_keys:
            report.add_issue(code=record.code, article=record.article, reason="duplicate")
            continue
        seen.add(record.dedupe_key)
        accepted.append(record)

    report.imported = len(accepted)

    if args.dry_run:
        return report

    if not accepted:
        return report

    new_rows = list(existing_rows)
    for record in accepted:
        new_rows.append(record.to_corpus_row())

    # Атомарная запись: при любой ошибке корпус не меняется.
    _atomic_write_jsonl(corpus_path, new_rows)
    return report


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="JSONL/JSON с записями норм")
    parser.add_argument(
        "--corpus",
        type=Path,
        default=_default_corpus_path(),
        help=(
            "Target laws.jsonl "
            "(default: artifacts/corpus/official-unverified/rag/laws.jsonl)"
        ),
    )
    parser.add_argument(
        "--registry",
        type=Path,
        default=None,
        help="Реестр (JSON файл или каталог с *.json) для сверки title/edition",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Валидация и отчёт без записи в корпус",
    )
    parser.add_argument("--report", type=Path, default=None, help="Путь для JSON-отчёта")
    parser.add_argument("--limit", type=int, default=None, help="Максимум записей из входа")
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Печатать отчёт в stdout как JSON",
    )
    return parser


def _print_summary(report: ImportReport) -> None:
    counts = report.as_dict()["counts"]
    mode = "dry-run" if report.dry_run else "import"
    print(f"[{mode}] corpus={report.corpus}")
    print(
        "parsed={parsed} imported={imported} duplicates={duplicates} rejected={rejected}".format(
            **counts
        )
    )


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        report = run_import(args)
    except ImportInputError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"Ошибка: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    if args.json_output:
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    else:
        _print_summary(report)

    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(
            json.dumps(report.as_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        if not args.json_output:
            print(f"report={args.report}")

    if report.rejected > 0:
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
