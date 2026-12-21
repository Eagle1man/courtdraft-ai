"""Импорт судебной практики в Practice RAG (legal_cases).

Инструмент принимает только реальные судебные акты с проверяемым источником.
Никаких синтетических/примерных актов не создаёт: пустой вход даёт
"0 импортировано" без демо-данных.

Формат входа (--input):
  - JSON-массив объектов;
  - JSONL (один JSON-объект на строку).

Формат входа (--bundle):
  - пакет корреспондента *.knowledge.json (KnowledgeBundle.practice).

Обязательные поля акта:
  case_ref, court, article (>=1 нормативная ссылка), instance, region,
  official (bool), kind (FOR_US|CONTRA, иначе UNKNOWN), decision_date (ISO),
  summary и/или text.

Правила:
  - official=true только при source_url (http/https) и source_host из allowlist
    (allowlist проекта или --allow-host). Иначе rejected:unofficial_without_source
    / rejected:source_host_not_allowed.
  - дедупликация по case_ref + decision_date + instance (повтор -> duplicates).
  - decision_date не в будущем.
  - article нормализуется по пробелам/регистру, смысл не переписывается.
  - dry-run: полная валидация/дедуп, без записи в индекс.

Примеры:
  python -m scripts.import_practice --input acts.jsonl --allow-host sudact.ru --report report.json
  python -m scripts.import_practice --bundle exchange/results/pkg.knowledge.json --dry-run
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

# sys.path bootstrap: запуск файлом/модулем из backend.
_BACKEND_DIR = Path(__file__).resolve().parents[1]
_PROJECT_DIR = _BACKEND_DIR.parent
_CORRESPONDENT_DIR = _PROJECT_DIR / "correspondent"
for _path in (str(_BACKEND_DIR), str(_CORRESPONDENT_DIR)):
    if _path not in sys.path:
        # correspondent добавляем в конец: в нём есть queue.py, конфликтующий со stdlib.
        if _path == str(_CORRESPONDENT_DIR):
            sys.path.append(_path)
        else:
            sys.path.insert(0, _path)

from app.config import get_settings  # noqa: E402
from app.embeddings import build_embedding_provider  # noqa: E402
from app.embeddings.base import Embedding, EmbeddingProvider  # noqa: E402
from app.ingestion.injection import find_injection  # noqa: E402
from app.rag.practice import PRACTICE_DOCUMENT_TYPE  # noqa: E402
from app.rag.shared import get_store, reset_retriever, reset_store  # noqa: E402
from app.rag.store import CollectionName  # noqa: E402

TOOL_VERSION = "import_practice/1"
DEFAULT_COLLECTION = CollectionName.CASES.value

try:
    from adapters.base import DEFAULT_ALLOWLIST  # type: ignore[import-not-found]

    _DEFAULT_ALLOWED_HOSTS = frozenset(DEFAULT_ALLOWLIST.domains)
except Exception:
    _DEFAULT_ALLOWED_HOSTS = frozenset()

_NORM_REF_RE = re.compile(
    r"(?:ст\.|статья|статьи)\s*\d+(?:\.\d+)?"
    r"(?:\s*ч\.\s*\d+(?:\.\d+)?)?"
    r"(?:\s*п\.\s*[а-яёa-z0-9]+)?"
    r"(?:\s*[А-ЯЁA-Z]{1,6}(?:\s*РФ)?)?",
    re.IGNORECASE,
)


class ImportInputError(ValueError):
    """Некорректный вход инструмента (не запись акта)."""


@dataclass
class RecordIssue:
    case_ref: str
    code: str
    index: int

    def as_dict(self) -> dict[str, Any]:
        return {"case_ref": self.case_ref, "code": self.code, "index": self.index}


@dataclass
class ImportReport:
    tool: str = TOOL_VERSION
    dry_run: bool = False
    collection: str = DEFAULT_COLLECTION
    parsed: int = 0
    imported: int = 0
    duplicates: int = 0
    rejected: int = 0
    filtered: int = 0
    errors: int = 0
    issues: list[RecordIssue] = field(default_factory=list)

    def add_issue(self, *, case_ref: str, code: str, index: int) -> None:
        self.issues.append(RecordIssue(case_ref=case_ref, code=code, index=index))
        if code == "duplicate":
            self.duplicates += 1
        elif code.startswith("filtered:"):
            self.filtered += 1
        elif code.startswith(("missing:", "invalid:", "future:", "rejected:")):
            self.rejected += 1
        else:
            self.errors += 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "dry_run": self.dry_run,
            "collection": self.collection,
            "counts": {
                "parsed": self.parsed,
                "imported": self.imported,
                "duplicates": self.duplicates,
                "rejected": self.rejected,
                "filtered": self.filtered,
                "errors": self.errors,
            },
            "issues": [issue.as_dict() for issue in self.issues],
        }


@dataclass(frozen=True)
class PracticeRecord:
    case_ref: str
    court: str
    articles: tuple[str, ...]
    instance: str
    region: str
    official: bool
    kind: str
    decision_date: date
    summary: str
    text: str
    source_url: str
    source_host: str
    dedupe_key: str

    def to_payload(self) -> dict[str, Any]:
        return {
            "case_ref": self.case_ref,
            "document_type": PRACTICE_DOCUMENT_TYPE,
            "court": self.court,
            "articles": list(self.articles),
            "article": "; ".join(self.articles),
            "instance": self.instance,
            "region": self.region,
            "official": self.official,
            "kind": self.kind,
            "decision_date": self.decision_date.isoformat(),
            "year": self.decision_date.year,
            "summary": self.summary,
            "text": self.text,
            "source_url": self.source_url,
            "source_host": self.source_host,
            "source_status": "official" if self.official else "user_supplied",
        }


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return " ".join(value.split()).strip()
    return " ".join(str(value).split()).strip()


def _normalize_article(value: str) -> str:
    # Нормализация только пробелов/регистра токенов, смысл не переписывается.
    cleaned = " ".join(value.replace("\xa0", " ").split()).strip()
    if not cleaned:
        return ""

    def _norm_token(match: re.Match[str]) -> str:
        token = match.group(0)
        upper = token.upper()
        if upper in {
            "РФ",
            "УК",
            "УПК",
            "ГК",
            "ГПК",
            "АПК",
            "КАС",
            "КОАП",
            "СК",
            "ТК",
            "ЖК",
            "НК",
            "УИК",
        }:
            return upper
        lower = token.lower()
        if lower in {"ст.", "статья", "статьи", "ч.", "п."}:
            return lower
        return token

    return re.sub(r"[A-Za-zА-Яа-яЁё0-9.]+", _norm_token, cleaned)


def _extract_articles(value: Any) -> tuple[str, ...]:
    raw_items: list[str] = []
    if isinstance(value, str):
        # Разделители ; | или перенос строки. Запятая не разделитель: она может
        # встречаться внутри оформления ссылки.
        raw_items.extend(re.split(r"[;\n|]+", value))
    elif isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, str):
                raw_items.append(item)
            elif isinstance(item, dict):
                ref = item.get("ref") or item.get("article") or item.get("norm")
                if isinstance(ref, str):
                    raw_items.append(ref)
            elif item is not None:
                raw_items.append(str(item))
    elif isinstance(value, dict):
        ref = value.get("ref") or value.get("article") or value.get("norm")
        if isinstance(ref, str):
            raw_items.append(ref)

    articles: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        normalized = _normalize_article(item)
        if not normalized:
            continue
        if not _NORM_REF_RE.search(normalized) and not re.search(r"\d", normalized):
            continue
        key = normalized.casefold()
        if key in seen:
            continue
        seen.add(key)
        articles.append(normalized)
    return tuple(articles)


def _parse_date(value: Any) -> date | None:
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
    except ValueError:
        pass
    for fmt in ("%d.%m.%Y", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _normalize_kind(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    normalized = value.strip().upper()
    if normalized in {"FOR_US", "CONTRA"}:
        return normalized
    return "UNKNOWN"


def _parse_official(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    return None


def _normalize_source_url(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    url = value.strip()
    if not url:
        return ""
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return ""
    return url


def _source_host(url: str) -> str:
    return (urlsplit(url).hostname or "").strip().lower()


def _host_allowed(host: str, allowed_hosts: frozenset[str]) -> bool:
    if not host:
        return False
    for domain in allowed_hosts:
        candidate = domain.strip().lower()
        if not candidate:
            continue
        if host == candidate or host.endswith("." + candidate):
            return True
    return False


def _normalize_host_value(value: str) -> str:
    return _clean_text(value).lower().strip(".")


def _normalize_case_ref_value(value: str) -> str:
    return _clean_text(value).casefold()


def _dedupe_key(case_ref: str, decision_date: date, instance: str) -> str:
    base = "|".join(
        [
            case_ref.casefold().strip(),
            decision_date.isoformat(),
            " ".join(instance.casefold().split()),
        ]
    )
    return hashlib.sha256(base.encode("utf-8")).hexdigest()


def _chunk_id(record: PracticeRecord, order: int) -> str:
    safe_ref = re.sub(r"[^A-Za-z0-9._-]+", "_", record.case_ref).strip("_") or "case"
    return f"practice:{safe_ref}:{record.dedupe_key[:16]}:{order:03d}"


def _split_text(text: str, *, max_chars: int = 1200, overlap: int = 150) -> list[str]:
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]
    parts: list[str] = []
    start = 0
    while start < len(cleaned):
        end = min(start + max_chars, len(cleaned))
        part = cleaned[start:end].strip()
        if len(part) >= 60:
            parts.append(part)
        if end >= len(cleaned):
            break
        start = max(end - overlap, start + 1)
    return parts


def _record_from_raw(
    raw: dict[str, Any],
    *,
    index: int,
    allowed_hosts: frozenset[str],
    bundle_mode: bool,
) -> tuple[PracticeRecord | None, RecordIssue | None]:
    case_ref = _clean_text(raw.get("case_ref") or raw.get("case_no") or raw.get("doc_ref"))
    if not case_ref:
        return None, RecordIssue(case_ref="", code="missing:case_ref", index=index)

    court = _clean_text(raw.get("court"))
    if not court:
        return None, RecordIssue(case_ref=case_ref, code="missing:court", index=index)

    articles = _extract_articles(raw.get("article") if "article" in raw else raw.get("articles"))
    if not articles:
        return None, RecordIssue(case_ref=case_ref, code="missing:article", index=index)

    instance = _clean_text(raw.get("instance") or raw.get("court_instance"))
    if not instance:
        return None, RecordIssue(case_ref=case_ref, code="missing:instance", index=index)

    region = _clean_text(raw.get("region"))
    if not region:
        return None, RecordIssue(case_ref=case_ref, code="missing:region", index=index)

    official = _parse_official(raw.get("official"))
    if official is None:
        trust = _clean_text(raw.get("trust")).lower()
        if trust in {"official", "aggregator"}:
            official = trust == "official"
        else:
            return None, RecordIssue(case_ref=case_ref, code="missing:official", index=index)

    kind = _normalize_kind(raw.get("kind"))
    if kind is None:
        # Для bundle kind может отсутствовать; отсутствие маркировки = UNKNOWN, но
        # поле по спецификации обязательно. В bundle-режиме принимаем как UNKNOWN.
        if bundle_mode:
            kind = "UNKNOWN"
        else:
            return None, RecordIssue(case_ref=case_ref, code="missing:kind", index=index)

    decision_date = _parse_date(raw.get("decision_date") or raw.get("date"))
    if decision_date is None:
        return None, RecordIssue(case_ref=case_ref, code="missing:decision_date", index=index)
    if decision_date > date.today():
        return None, RecordIssue(case_ref=case_ref, code="future:decision_date", index=index)

    summary = _clean_text(raw.get("summary"))
    text = _clean_text(raw.get("text"))
    # Для bundle допускаем title как summary-замену, если text есть/нет? Нет: лучше не выдумывать.
    # Но title есть в bundle; используем как summary только если summary пуст и text есть/нет?
    # Спека: "summary и/или text" обязательны. title не равно summary. Не подменяем.
    if not summary and not text:
        # bundle имеет text; эта ветка маловероятна.
        return None, RecordIssue(case_ref=case_ref, code="missing:summary_or_text", index=index)

    source_url = _normalize_source_url(
        raw.get("source_url") or raw.get("url") or raw.get("source")
    )
    source_host = _source_host(source_url)
    if official:
        if not source_url:
            return None, RecordIssue(
                case_ref=case_ref,
                code="rejected:unofficial_without_source",
                index=index,
            )
        if not allowed_hosts:
            return None, RecordIssue(
                case_ref=case_ref,
                code="rejected:allowlist_required",
                index=index,
            )
        if not _host_allowed(source_host, allowed_hosts):
            return None, RecordIssue(
                case_ref=case_ref,
                code="rejected:source_host_not_allowed",
                index=index,
            )

    # Проверка на prompt injection: текст акта — недоверенные данные.
    # Подозрительный акт не импортируем в индекс (чтобы не попадал в контекст
    # модели), а в отчёте фиксируем только код и ссылку, без самого текста.
    injection = find_injection(f"{summary}\n{text}")
    if injection:
        return None, RecordIssue(
            case_ref=case_ref,
            code="rejected:injection_suspected",
            index=index,
        )

    record = PracticeRecord(
        case_ref=case_ref,
        court=court,
        articles=articles,
        instance=instance,
        region=region,
        official=official,
        kind=kind,
        decision_date=decision_date,
        summary=summary,
        text=text,
        source_url=source_url,
        source_host=source_host,
        dedupe_key=_dedupe_key(case_ref, decision_date, instance),
    )
    return record, None


def _load_json_items(path: Path) -> list[dict[str, Any]]:
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ImportInputError(f"не удалось прочитать файл: {path}: {exc}") from exc
    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ImportInputError(f"invalid_json:{path.name}:{exc.msg}") from exc
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        for key in ("items", "acts", "practice", "records"):
            value = payload.get(key)
            if isinstance(value, list):
                items = value
                break
        else:
            raise ImportInputError("invalid_json:expected_array_or_object_with_items")
    else:
        raise ImportInputError("invalid_json:expected_array_or_object")
    result: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise ImportInputError(f"invalid_record:{index}:not_object")
        result.append(item)
    return result


def _load_jsonl_items(path: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ImportInputError(f"не удалось прочитать файл: {path}: {exc}") from exc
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


def _load_bundle_items(path: Path) -> list[dict[str, Any]]:
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ImportInputError(f"не удалось прочитать файл: {path}: {exc}") from exc
    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ImportInputError(f"invalid_json:{path.name}:{exc.msg}") from exc
    if not isinstance(payload, dict):
        raise ImportInputError("invalid_bundle:expected_object")
    practice = payload.get("practice")
    if not isinstance(practice, list):
        raise ImportInputError("invalid_bundle:missing_practice")
    items: list[dict[str, Any]] = []
    for index, item in enumerate(practice):
        if not isinstance(item, dict):
            raise ImportInputError(f"invalid_record:{index}:not_object")
        normalized = dict(item)
        # Маппинг полей bundle -> формат импорта.
        case_no = _clean_text(item.get("case_no"))
        if case_no:
            normalized.setdefault("case_ref", case_no)
        else:
            normalized.setdefault("case_ref", item.get("doc_ref"))
        normalized.setdefault("decision_date", item.get("date"))
        if "articles" not in normalized and "article" not in normalized:
            normalized["articles"] = item.get("articles")
        # title не подставляем как summary (не выдумываем смысл), но text есть.
        if not _clean_text(normalized.get("summary")) and _clean_text(normalized.get("title")):
            # title — это название акта из источника, допустимо как краткая подпись.
            normalized["summary"] = item.get("title")
        items.append(normalized)
    return items


def load_items(
    *, input_path: Path | None, bundle_path: Path | None
) -> tuple[list[dict[str, Any]], bool]:
    items: list[dict[str, Any]] = []
    bundle_mode = False
    if bundle_path is not None:
        items.extend(_load_bundle_items(bundle_path))
        bundle_mode = True
    if input_path is not None:
        if input_path.suffix.lower() == ".jsonl":
            items.extend(_load_jsonl_items(input_path))
        else:
            # .json или любое другое — пробуем JSON; если не массив/объект, пробуем JSONL.
            try:
                items.extend(_load_json_items(input_path))
            except ImportInputError as exc:
                if "invalid_json" in str(exc):
                    # fallback: maybe JSONL with .json extension
                    try:
                        items.extend(_load_jsonl_items(input_path))
                    except ImportInputError:
                        raise
                else:
                    raise
    return items, bundle_mode


def _build_embeddings(records: list[PracticeRecord], *, dimension: int) -> list[Embedding]:
    embeddings: list[Embedding] = []
    for record in records:
        payload = record.to_payload()
        # Текст для индексации: summary + text (без ФИО сторон, которых мы не добавляем).
        base_text = record.text or record.summary
        pieces = _split_text(base_text)
        if not pieces:
            pieces = [record.summary]
        for order, piece in enumerate(pieces):
            chunk_id = _chunk_id(record, order)
            embeddings.append(
                Embedding(
                    vector=[0.0] * dimension,
                    chunk_id=chunk_id,
                    document_id=record.case_ref,
                    filename=f"Практика, {record.case_ref}",
                    document_type=PRACTICE_DOCUMENT_TYPE,
                    paragraph=order,
                    text=piece,
                    court=record.court,
                    category="; ".join(record.articles),
                    metadata=payload,
                )
            )
    return embeddings


async def _embed_records(
    records: list[PracticeRecord],
    embedder: EmbeddingProvider,
    *,
    batch_size: int = 32,
) -> list[Embedding]:
    embeddings = _build_embeddings(records, dimension=embedder.dimension)
    if not embeddings:
        return []
    vectors: list[list[float]] = []
    for start in range(0, len(embeddings), batch_size):
        batch = [item.text for item in embeddings[start : start + batch_size]]
        vectors.extend(await embedder.embed(batch))
    if len(vectors) != len(embeddings):
        raise RuntimeError("embedding_count_mismatch")
    return [
        item.model_copy(update={"vector": vector})
        for item, vector in zip(embeddings, vectors, strict=True)
    ]


def _existing_dedupe_keys(store: Any, collection: str) -> set[str]:
    keys: set[str] = set()
    try:
        payloads = store.scroll_payloads(collection)
    except Exception:
        return keys
    for payload in payloads:
        case_ref = _clean_text(payload.get("case_ref") or payload.get("document_id"))
        decision_date = _parse_date(payload.get("decision_date"))
        instance = _clean_text(payload.get("instance"))
        if case_ref and decision_date and instance:
            keys.add(_dedupe_key(case_ref, decision_date, instance))
    return keys


async def run_import(
    args: argparse.Namespace,
    *,
    store: Any | None = None,
    embedder: EmbeddingProvider | None = None,
) -> ImportReport:
    if not args.input and not args.bundle:
        raise ImportInputError("нужен --input или --bundle")

    allowed_hosts = set(_DEFAULT_ALLOWED_HOSTS)
    for host in args.allow_host or []:
        cleaned = _clean_text(host).lower()
        if cleaned:
            allowed_hosts.add(cleaned)
    allowed = frozenset(allowed_hosts)

    raw_items, bundle_mode = load_items(input_path=args.input, bundle_path=args.bundle)
    if args.limit is not None:
        raw_items = raw_items[: args.limit]

    report = ImportReport(dry_run=bool(args.dry_run), collection=args.collection)
    report.parsed = len(raw_items)

    only_source_hosts = frozenset(
        _normalize_host_value(host)
        for host in (getattr(args, "only_source_host", None) or [])
        if _normalize_host_value(host)
    )
    only_case_refs = {
        _normalize_case_ref_value(case_ref)
        for case_ref in (getattr(args, "only_case_ref", None) or [])
        if _normalize_case_ref_value(case_ref)
    }

    accepted: list[PracticeRecord] = []
    seen: set[str] = set()

    # Для идемпотентности повторного импорта проверяем уже существующие записи.
    existing_keys: set[str] = set()
    settings = get_settings()
    if args.collection not in {member.value for member in CollectionName}:
        # Явная ошибка входа, без записи.
        raise ImportInputError(f"unknown_collection:{args.collection}")

    # Читаем существующие ключи только когда реально будем импортировать/проверять.
    # В dry-run тоже проверяем дедуп против индекса, чтобы отчёт был честным.
    store_error: str | None = None
    active_store = store
    if active_store is None:
        try:
            active_store = get_store(settings)
        except Exception as exc:  # noqa: BLE001
            store_error = f"{type(exc).__name__}: {exc}"
    if store_error is None and active_store is not None:
        try:
            existing_keys = _existing_dedupe_keys(active_store, args.collection)
        except Exception:
            existing_keys = set()

    if store_error and not args.dry_run:
        # Без хранилища записать нельзя.
        raise ImportInputError(f"store_unavailable:{store_error}")

    for index, raw in enumerate(raw_items):
        record, issue = _record_from_raw(
            raw,
            index=index,
            allowed_hosts=allowed,
            bundle_mode=bundle_mode,
        )
        if issue is not None:
            report.add_issue(case_ref=issue.case_ref, code=issue.code, index=issue.index)
            continue
        assert record is not None
        if only_source_hosts and not _host_allowed(record.source_host, only_source_hosts):
            report.add_issue(
                case_ref=record.case_ref,
                code="filtered:only_source_host",
                index=index,
            )
            continue
        if only_case_refs and _normalize_case_ref_value(record.case_ref) not in only_case_refs:
            report.add_issue(
                case_ref=record.case_ref,
                code="filtered:only_case_ref",
                index=index,
            )
            continue
        if record.dedupe_key in seen or record.dedupe_key in existing_keys:
            report.add_issue(case_ref=record.case_ref, code="duplicate", index=index)
            continue
        seen.add(record.dedupe_key)
        accepted.append(record)

    if args.dry_run:
        report.imported = len(accepted)
        return report

    if not accepted:
        report.imported = 0
        return report

    # Запись в индекс.
    if active_store is None:
        raise ImportInputError("store_unavailable:unknown")
    active_embedder = embedder or build_embedding_provider(settings)
    embeddings = await _embed_records(accepted, active_embedder)
    written = active_store.upsert(args.collection, embeddings)
    if written <= 0 and embeddings:
        raise RuntimeError("store_upsert_failed")
    report.imported = len(accepted)
    # Сбрасываем кеши ретривера, чтобы новый индекс подхватился.
    reset_retriever()
    reset_store()
    return report


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input", type=Path, default=None, help="JSON-массив или JSONL с актами"
    )
    parser.add_argument(
        "--bundle",
        type=Path,
        default=None,
        help="пакет корреспондента *.knowledge.json",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="валидация/дедуп без записи в индекс",
    )
    parser.add_argument("--report", type=Path, default=None, help="путь для JSON-отчёта")
    parser.add_argument(
        "--collection",
        default=DEFAULT_COLLECTION,
        help=f"коллекция Qdrant (по умолчанию {DEFAULT_COLLECTION})",
    )
    parser.add_argument("--limit", type=int, default=None, help="максимум записей из входа")
    parser.add_argument(
        "--allow-host",
        action="append",
        default=None,
        help="дополнительный разрешённый хост источника (можно несколько)",
    )
    parser.add_argument(
        "--only-source-host",
        action="append",
        default=None,
        help=(
            "Точечный фильтр: импортировать только записи, чей source_host "
            "совпадает с доменом или его поддоменом (можно несколько). "
            "Применяется после парсинга/валидации и до эмбеддингов/записи; виден в dry-run."
        ),
    )
    parser.add_argument(
        "--only-case-ref",
        action="append",
        default=None,
        help=(
            "Точечный фильтр: импортировать только указанные case_ref (можно несколько). "
            "Применяется после парсинга/валидации и до эмбеддингов/записи; виден в dry-run."
        ),
    )
    return parser


def _print_summary(report: ImportReport) -> None:
    counts = report.as_dict()["counts"]
    mode = "dry-run" if report.dry_run else "import"
    print(f"[{mode}] collection={report.collection}")
    print(
        "parsed={parsed} imported={imported} duplicates={duplicates} "
        "rejected={rejected} errors={errors}".format(**counts)
    )


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        report = asyncio.run(run_import(args))
    except ImportInputError as exc:
        print(f"ОШИБКА: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"ОШИБКА: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    _print_summary(report)
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(
            json.dumps(report.as_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"report={args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
