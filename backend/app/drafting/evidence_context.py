"""Контекст доказательств для draft-промпта.

Чистый детерминированный модуль: без БД, без LLM, без I/O.
Собирает идентификаторы источников (fact/evidence/document/span), которые
модель имеет право использовать, и проверяет, что citations ссылаются только
на реально переданные ID.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "EvidenceContextItem",
    "EvidenceContextPack",
    "SourceSpan",
    "build_evidence_context",
    "context_allows_citation",
]


def _clean_text(value: str | None) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())


def _clean_id(value: str | None) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _normalize_case_id(value: str | None) -> str:
    return _clean_id(value)


@dataclass(frozen=True, slots=True)
class SourceSpan:
    """Фрагмент источника внутри документа."""

    start: int | None = None
    end: int | None = None

    def __post_init__(self) -> None:
        if self.start is not None and self.start < 0:
            raise ValueError("source_span.start не может быть отрицательным")
        if self.end is not None and self.end < 0:
            raise ValueError("source_span.end не может быть отрицательным")
        if self.start is not None and self.end is not None and self.start > self.end:
            raise ValueError("source_span.start не может быть больше source_span.end")

    def to_dict(self) -> dict[str, int | None]:
        return {"start": self.start, "end": self.end}

    def is_empty(self) -> bool:
        return self.start is None and self.end is None


@dataclass(frozen=True, slots=True)
class EvidenceContextItem:
    """Один разрешённый источник факта/доказательства для промпта."""

    fact_id: str
    evidence_id: str
    document_id: str
    page: int | None
    quote: str
    source_span: SourceSpan
    text: str
    case_id: str

    def __post_init__(self) -> None:
        # Нормализация не выполняется (frozen), поэтому валидация только на смысл.
        # Пустые ID отбрасываются на этапе сборки pack, а не молча принимаются.
        if self.page is not None and self.page < 1:
            raise ValueError("page должен быть >= 1")

    def to_dict(self) -> dict[str, Any]:
        return {
            "fact_id": self.fact_id,
            "evidence_id": self.evidence_id,
            "document_id": self.document_id,
            "page": self.page,
            "quote": self.quote,
            "source_span": self.source_span.to_dict(),
            "text": self.text,
            "case_id": self.case_id,
        }

    def dedup_key(self) -> tuple[str, str, str, int | None, int | None, int | None, str]:
        return (
            self.fact_id,
            self.evidence_id,
            self.document_id,
            self.page,
            self.source_span.start,
            self.source_span.end,
            self.quote,
        )


@dataclass(slots=True)
class EvidenceContextPack:
    """Набор разрешённых источников, который можно безопасно передать в промпт."""

    case_id: str
    items: tuple[EvidenceContextItem, ...]
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        self.case_id = _normalize_case_id(self.case_id)
        self.items = tuple(self.items)
        self.warnings = tuple(self.warnings)

    @property
    def allowed_fact_ids(self) -> frozenset[str]:
        return frozenset(item.fact_id for item in self.items)

    @property
    def allowed_evidence_ids(self) -> frozenset[str]:
        return frozenset(item.evidence_id for item in self.items)

    @property
    def allowed_document_ids(self) -> frozenset[str]:
        return frozenset(item.document_id for item in self.items)

    def to_prompt_block(self) -> str:
        """Компактный русский блок для промпта со всеми разрешёнными ID."""
        lines: list[str] = [
            "РАЗРЕШЁННЫЕ ИСТОЧНИКИ ДОКАЗАТЕЛЬСТВ (использовать только эти ID):"
        ]
        if not self.items:
            lines.append(
                "- Источники не переданы. Нельзя указывать fact_id/evidence_id/document_id."
            )
            return "\n".join(lines)

        for index, item in enumerate(self.items, start=1):
            span = item.source_span
            span_text = (
                f"{span.start}-{span.end}"
                if span.start is not None and span.end is not None
                else "нет"
            )
            page_text = str(item.page) if item.page is not None else "нет"
            quote = item.quote or "[цитата не передана]"
            text = item.text or "[краткое содержание не передано]"
            lines.append(
                f"{index}. fact_id={item.fact_id} | evidence_id={item.evidence_id} | "
                f"document_id={item.document_id} | page={page_text} | span={span_text}"
            )
            lines.append(f"   факт: {text}")
            lines.append(f"   цитата: {quote}")
        lines.append(
            "Запрещено ссылаться на ID, которых нет в этом списке. "
            "Если подтверждённого источника нет, укажи NEEDS_REVIEW."
        )
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "items": [item.to_dict() for item in self.items],
            "allowed_fact_ids": sorted(self.allowed_fact_ids),
            "allowed_evidence_ids": sorted(self.allowed_evidence_ids),
            "allowed_document_ids": sorted(self.allowed_document_ids),
            "warnings": list(self.warnings),
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True)


def _as_clean_str(value: Any) -> str:
    if value is None:
        return ""
    return _clean_text(str(value))


def _as_clean_id(value: Any) -> str:
    if value is None:
        return ""
    return _clean_id(str(value))


def _coerce_source_span(value: Any) -> SourceSpan:
    if isinstance(value, SourceSpan):
        return value
    if value is None:
        return SourceSpan()
    if isinstance(value, Mapping):
        start = value.get("start")
        end = value.get("end")
        return SourceSpan(
            start=int(start) if start is not None and not isinstance(start, bool) else None,
            end=int(end) if end is not None and not isinstance(end, bool) else None,
        )
    if isinstance(value, (tuple, list)) and len(value) == 2:
        start, end = value
        return SourceSpan(
            start=int(start) if start is not None and not isinstance(start, bool) else None,
            end=int(end) if end is not None and not isinstance(end, bool) else None,
        )
    raise TypeError(
        "source_span должен быть SourceSpan, mapping со start/end или парой (start, end)"
    )


def _coerce_item(item: EvidenceContextItem | Mapping[str, Any]) -> EvidenceContextItem:
    if isinstance(item, EvidenceContextItem):
        return item
    if not isinstance(item, Mapping):
        raise TypeError("item должен быть EvidenceContextItem или mapping")

    raw_page = item.get("page")
    page: int | None
    if raw_page is None or isinstance(raw_page, bool):
        page = None
    elif isinstance(raw_page, int):
        page = raw_page
    elif isinstance(raw_page, str) and raw_page.strip():
        page = int(raw_page.strip())
    else:
        raise TypeError("page должен быть int или None")

    return EvidenceContextItem(
        fact_id=_as_clean_id(item.get("fact_id")),
        evidence_id=_as_clean_id(item.get("evidence_id")),
        document_id=_as_clean_id(item.get("document_id")),
        page=page,
        quote=_as_clean_str(item.get("quote")),
        source_span=_coerce_source_span(item.get("source_span")),
        text=_as_clean_str(item.get("text")),
        case_id=_as_clean_id(item.get("case_id")),
    )


def build_evidence_context(
    items: Sequence[EvidenceContextItem | Mapping[str, Any]],
    *,
    case_id: str,
) -> EvidenceContextPack:
    """Собирает детерминированный контекст доказательств для промпта.

    Правила:
    - смешивание case_id запрещено (ValueError);
    - пустые ID отбрасываются с предупреждением;
    - дубликаты удаляются стабильно (порядок первого вхождения сохраняется).
    """
    expected_case_id = _normalize_case_id(case_id)
    if not expected_case_id:
        raise ValueError("case_id не может быть пустым")

    warnings: list[str] = []
    accepted: list[EvidenceContextItem] = []
    seen: set[tuple[str, str, str, int | None, int | None, int | None, str]] = set()

    for index, raw_item in enumerate(items):
        try:
            item = _coerce_item(raw_item)
        except Exception as exc:  # noqa: BLE001 - превращаем в контролируемый warning
            warnings.append(f"item[{index}]: пропущен ({exc})")
            continue

        if not item.case_id:
            warnings.append(f"item[{index}]: пропущен (пустой case_id)")
            continue
        if item.case_id != expected_case_id:
            raise ValueError(
                f"item[{index}]: case_id '{item.case_id}' не соответствует "
                f"ожидаемому '{expected_case_id}'"
            )

        missing_fields: list[str] = []
        if not item.fact_id:
            missing_fields.append("fact_id")
        if not item.evidence_id:
            missing_fields.append("evidence_id")
        if not item.document_id:
            missing_fields.append("document_id")
        if missing_fields:
            warnings.append(
                f"item[{index}]: пропущен (пустые поля: {', '.join(missing_fields)})"
            )
            continue

        key = item.dedup_key()
        if key in seen:
            warnings.append(
                f"item[{index}]: дубликат источника пропущен "
                f"(fact_id={item.fact_id}, evidence_id={item.evidence_id})"
            )
            continue

        seen.add(key)
        accepted.append(item)

    return EvidenceContextPack(
        case_id=expected_case_id,
        items=tuple(accepted),
        warnings=tuple(warnings),
    )


def _get_field(obj: Any, name: str) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name)
    return getattr(obj, name, None)


def _as_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, bytes)):
        text = _clean_id(str(value))
        return [text] if text else []
    if isinstance(value, Sequence):
        result: list[str] = []
        for item in value:
            text = _clean_id(str(item)) if item is not None else ""
            if text:
                result.append(text)
        return result
    text = _clean_id(str(value))
    return [text] if text else []


def _collect_document_ids(claim: Any) -> list[str]:
    doc_ids: list[str] = []
    doc_ids.extend(_as_str_list(_get_field(claim, "document_id")))
    doc_ids.extend(_as_str_list(_get_field(claim, "document_ids")))

    citations = _get_field(claim, "citations")
    if isinstance(citations, Sequence) and not isinstance(citations, (str, bytes, bytearray)):
        for citation in citations:
            doc_ids.extend(_as_str_list(_get_field(citation, "document_id")))
            doc_ids.extend(_as_str_list(_get_field(citation, "doc_id")))

    # Сохраняем порядок, убираем дубли.
    seen: set[str] = set()
    unique: list[str] = []
    for doc_id in doc_ids:
        if doc_id in seen:
            continue
        seen.add(doc_id)
        unique.append(doc_id)
    return unique


def context_allows_citation(
    pack: EvidenceContextPack,
    claim: Any,
) -> tuple[bool, list[str]]:
    """Проверяет, что claim ссылается только на ID из контекста.

    Возвращает (ok, errors). Ошибки человекочитаемые, чтобы их можно было
    показать в логах/аудите без расшифровки кодов.
    """
    errors: list[str] = []

    fact_ids = _as_str_list(_get_field(claim, "fact_ids"))
    evidence_ids = _as_str_list(_get_field(claim, "evidence_ids"))
    document_ids = _collect_document_ids(claim)
    citation_status = _as_clean_id(_get_field(claim, "citation_status")).upper()

    unknown_fact_ids = [fact_id for fact_id in fact_ids if fact_id not in pack.allowed_fact_ids]
    unknown_evidence_ids = [
        evidence_id for evidence_id in evidence_ids if evidence_id not in pack.allowed_evidence_ids
    ]
    unknown_document_ids = [
        document_id for document_id in document_ids if document_id not in pack.allowed_document_ids
    ]

    for fact_id in unknown_fact_ids:
        errors.append(f"fact_id вне контекста: {fact_id}")
    for evidence_id in unknown_evidence_ids:
        errors.append(f"evidence_id вне контекста: {evidence_id}")
    for document_id in unknown_document_ids:
        errors.append(f"document_id вне контекста: {document_id}")

    has_refs = bool(fact_ids or evidence_ids or document_ids)
    if citation_status == "SUPPORTED" and not has_refs:
        errors.append("citation_status=SUPPORTED запрещён без ссылок на fact/evidence/document")

    # Наличие ссылок без статуса — тоже подозрительно, но не выдумываем статус.
    if has_refs and not citation_status:
        errors.append("не указан citation_status при наличии ссылок")

    return (len(errors) == 0, errors)
