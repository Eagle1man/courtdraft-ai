"""Детерминированный materializer Markdown-представления CKB.

Markdown — производное read-only представление из CKB DB snapshot.
Источник истины — БД. Этот модуль не пишет в БД и не читает staging.

Свойства (P0-B/P0-G/безопасность):
- детерминированный вывод: одинаковый snapshot -> одинаковые bytes/sha256;
- стабильные page ID/backlinks/source ID (ID из БД);
- стабильная сортировка;
- UTF-8;
- без wall-clock в контенте;
- экранирование Markdown/HTML; без raw HTML/JS/iframe/active links/auto-links;
- цитируются ID, не длинные raw quotes.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from app.models.ckb import (
    CkbAssertion,
    CkbBuildRun,
    CkbContradiction,
    CkbEntity,
    CkbEvent,
    CkbQuestion,
    CkbSourceSpan,
    CkbWikiVersion,
)

MATERIALIZER_VERSION = "ckb-wiki-materializer-v1"
_SCHEMA_VERSION = "ckb.v1"

# Управляющие символы не должны попадать в Markdown-снимок.
_CONTROL_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\x80-\x9f"
    r"\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]"
)
# Событийные HTML-атрибуты не должны оставаться даже после escaping угловых скобок.
_EVENT_HANDLER_RE = re.compile(r"(?i)\b(on[a-z]+)\s*=")
# Автоссылки/URL в тексте нейтрализуются (active links запрещены).
_URL_RE = re.compile(r"\b(?:https?|ftp|file|mailto|javascript|data):[^\s<>()]*", re.IGNORECASE)
# Маркеры raw HTML/JS/iframe.
_HTML_TAG_RE = re.compile(r"<\s*/?\s*(?:html|script|iframe|object|embed|svg|math|img|a|form|body|head)\b", re.IGNORECASE)  # noqa: E501
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_text(text: str) -> str:
    return _sha256_bytes(text.encode("utf-8"))


def _clean_text(value: Any, *, limit: int = 500) -> str:
    if value is None:
        return ""
    text = str(value)
    text = _CONTROL_RE.sub(" ", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.strip()
    if len(text) > limit:
        text = text[: max(0, limit - 3)] + "..."
    return text


def _escape_inline(value: Any, *, limit: int = 500) -> str:
    """Экранирует текст для безопасной Markdown-ячейки/строки.

    HTML/active content нейтрализуются заменой угловых скобок и URL.
    """
    text = _clean_text(value, limit=limit)
    # Сначала убираем raw HTML/JS/iframe маркеры и угловые скобки.
    text = text.replace("&", "&amp;")
    text = text.replace("<", "&lt;").replace(">", "&gt;")
    # Нейтрализация markdown-ссылок [x](y) -> x (y отключена)
    text = _MD_LINK_RE.sub(lambda m: f"{m.group(1)} (link-disabled)", text)
    # Нейтрализация URL/URI схем (no auto-links/active links).
    text = _URL_RE.sub("[url-disabled]", text)
    # Even escaped HTML must not retain event-handler tokens such as onerror=.
    text = _EVENT_HANDLER_RE.sub(lambda m: f"{m.group(1)}&#61;", text)
    # Экранируем символы, которые могут сломать таблицы/markdown-структуру.
    text = text.replace("|", "\\|")
    text = text.replace("`", "'")
    text = text.replace("[", "\\[").replace("]", "\\]")
    text = text.replace("\n", " ")
    return text


def _code(value: Any) -> str:
    text = _clean_text(value, limit=200)
    # В inline code запрещаем backticks и переводы строк.
    text = text.replace("`", "'").replace("\n", " ")
    return f"`{text}`" if text else "`-`"


def _bool_text(value: bool) -> str:
    return "true" if value else "false"


def _json_compact(value: Any, *, limit: int = 400) -> str:
    try:
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        raw = str(value)
    return _escape_inline(raw, limit=limit)


def _iso_or_empty(value: Any) -> str:
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        try:
            return str(value.isoformat())
        except (TypeError, ValueError):
            return ""
    return _clean_text(value, limit=80)


@dataclass(frozen=True, slots=True)
class CkbWikiSnapshot:
    """Детерминированный DB-snapshot для materialization."""

    case_id: str
    build: CkbBuildRun
    wiki_version: CkbWikiVersion | None
    source_spans: Sequence[CkbSourceSpan] = field(default_factory=tuple)
    assertions: Sequence[CkbAssertion] = field(default_factory=tuple)
    events: Sequence[CkbEvent] = field(default_factory=tuple)
    entities: Sequence[CkbEntity] = field(default_factory=tuple)
    contradictions: Sequence[CkbContradiction] = field(default_factory=tuple)
    questions: Sequence[CkbQuestion] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class RenderedPage:
    page_id: str
    path: str
    title: str
    content: str
    sha256: str


@dataclass(frozen=True, slots=True)
class RenderedWiki:
    pages: list[RenderedPage]
    manifest: dict[str, Any]
    manifest_sha256: str


def _page(page_id: str, path: str, title: str, lines: list[str]) -> RenderedPage:
    content = "\n".join(lines).rstrip() + "\n"
    return RenderedPage(
        page_id=page_id,
        path=path,
        title=title,
        content=content,
        sha256=_sha256_text(content),
    )


def _header_lines(snapshot: CkbWikiSnapshot, *, page_id: str, title: str) -> list[str]:
    build = snapshot.build
    wiki = snapshot.wiki_version
    lines = [
        f"# {_escape_inline(title, limit=200)}",
        "",
        f"- page_id: {_code(page_id)}",
        f"- case_id: {_code(snapshot.case_id)}",
        f"- build_id: {_code(str(build.id))}",
        f"- wiki_version_id: {_code(str(wiki.id) if wiki else '')}",
        f"- publication_status: {_code(wiki.publication_status if wiki else 'not_published')}",
        f"- schema_version: {_code(build.schema_version or _SCHEMA_VERSION)}",
        f"- materializer_version: {_code(MATERIALIZER_VERSION)}",
        "",
        "Навигация: [index](index.md) | [assertions](assertions.md) | [events](events.md) | [entities](entities.md) | [contradictions](contradictions.md) | [questions](questions.md) | [sources](sources.md)",  # noqa: E501
        "",
        "> Derived read-only view. Source of truth: CKB DB snapshot.",
        "",
    ]
    # Навигация выше содержит только относительные markdown-имена файлов без URL/JS.
    return lines


def _render_index(snapshot: CkbWikiSnapshot) -> RenderedPage:
    build = snapshot.build
    wiki = snapshot.wiki_version
    lines = _header_lines(snapshot, page_id="index", title="CKB Case Wiki")
    lines.extend(
        [
            "## Snapshot",
            "",
            f"- mode: {_code(build.mode)}",
            f"- build_status: {_code(build.status)}",
            f"- input_snapshot_hash: {_code(build.input_snapshot_hash)}",
            f"- renderer_version: {_code(build.renderer_version)}",
            f"- builder_version: {_code(build.component_versions_json.get('builder') if isinstance(build.component_versions_json, dict) else '')}",  # noqa: E501
            f"- manifest_sha256: {_code(wiki.manifest_sha256 if wiki else '')}",
            "",
            "## Counts",
            "",
            "| record_type | count | page |",
            "| --- | ---: | --- |",
            f"| assertions | {len(snapshot.assertions)} | [assertions](assertions.md) |",
            f"| events | {len(snapshot.events)} | [events](events.md) |",
            f"| entities | {len(snapshot.entities)} | [entities](entities.md) |",
            f"| contradictions | {len(snapshot.contradictions)} | [contradictions](contradictions.md) |",  # noqa: E501
            f"| questions | {len(snapshot.questions)} | [questions](questions.md) |",
            f"| source_spans | {len(snapshot.source_spans)} | [sources](sources.md) |",
            "",
            "## Page index",
            "",
            "| page_id | path |",
            "| --- | --- |",
            "| `index` | `index.md` |",
            "| `assertions` | `assertions.md` |",
            "| `events` | `events.md` |",
            "| `entities` | `entities.md` |",
            "| `contradictions` | `contradictions.md` |",
            "| `questions` | `questions.md` |",
            "| `sources` | `sources.md` |",
            "",
        ]
    )
    return _page("index", "index.md", "CKB Case Wiki", lines)


def _render_assertions(snapshot: CkbWikiSnapshot) -> RenderedPage:
    lines = _header_header = _header_lines(snapshot, page_id="assertions", title="Assertions")
    lines.extend(
        [
            "## Assertions",
            "",
            "Cite IDs/source_span_ids; raw quotes are not rendered.",
            "",
            "| assertion_id | type | review | verification | truth | event_id | evidence_ids | subject | predicate | object |",  # noqa: E501
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for row in sorted(
        snapshot.assertions,
        key=lambda r: (str(r.id)),
    ):
        evidence = [str(x) for x in (row.source_evidence_ids or [])]
        evidence_text = ", ".join(_code(x) for x in evidence[:10]) if evidence else "`-`"
        if len(evidence) > 10:
            evidence_text += f" (+{len(evidence) - 10})"
        lines.append(
            "| "
            + " | ".join(
                [
                    _code(row.id),
                    _code(row.assertion_type),
                    _code(row.review_status),
                    _code(row.verification_status),
                    _code(row.truth_status),
                    _code(row.event_id) if row.event_id else "`-`",
                    evidence_text,
                    _escape_inline(row.subject, limit=120),
                    _escape_inline(row.predicate, limit=120),
                    _escape_inline(row.object, limit=120),
                ]
            )
            + " |"
        )
    if not snapshot.assertions:
        lines.append("| `-` | `-` | `-` | `-` | `-` | `-` | `-` | no assertions | - | - |")
    lines.append("")
    return _page("assertions", "assertions.md", "Assertions", lines)


def _render_events(snapshot: CkbWikiSnapshot) -> RenderedPage:
    lines = _header_lines(snapshot, page_id="events", title="Events")
    lines.extend(
        [
            "## Events",
            "",
            "| event_id | type | status | review | lifecycle | time_label | time_precision | title |",  # noqa: E501
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for row in sorted(snapshot.events, key=lambda r: str(r.id)):
        lines.append(
            "| "
            + " | ".join(
                [
                    _code(row.id),
                    _code(row.event_type),
                    _code(row.status),
                    _code(row.review_status),
                    _code(row.lifecycle_status),
                    _escape_inline(row.time_label, limit=80),
                    _code(row.time_precision),
                    _escape_inline(row.title, limit=160),
                ]
            )
            + " |"
        )
    if not snapshot.events:
        lines.append("| `-` | `-` | `-` | `-` | `-` | - | `-` | no events |")
    lines.append("")
    return _page("events", "events.md", "Events", lines)


def _render_entities(snapshot: CkbWikiSnapshot) -> RenderedPage:
    lines = _header_lines(snapshot, page_id="entities", title="Entities")
    lines.extend(
        [
            "## Entities",
            "",
            "| entity_id | type | status | canonical_name | normalized_name |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for row in sorted(snapshot.entities, key=lambda r: (str(r.entity_type), str(r.normalized_name), str(r.id))):  # noqa: E501
        lines.append(
            "| "
            + " | ".join(
                [
                    _code(row.id),
                    _code(row.entity_type),
                    _code(row.status),
                    _escape_inline(row.canonical_name, limit=160),
                    _escape_inline(row.normalized_name, limit=160),
                ]
            )
            + " |"
        )
    if not snapshot.entities:
        lines.append("| `-` | `-` | `-` | no entities | - |")
    lines.append("")
    return _page("entities", "entities.md", "Entities", lines)


def _render_contradictions(snapshot: CkbWikiSnapshot) -> RenderedPage:
    lines = _header_lines(snapshot, page_id="contradictions", title="Contradictions")
    lines.extend(
        [
            "## Contradictions",
            "",
            "| contradiction_id | type | severity | status | resolution | left_assertion_id | right_assertion_id | left_event_id | right_event_id |",  # noqa: E501
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for row in sorted(snapshot.contradictions, key=lambda r: str(r.id)):
        lines.append(
            "| "
            + " | ".join(
                [
                    _code(row.id),
                    _code(row.contradiction_type),
                    _code(row.severity),
                    _code(row.status),
                    _code(row.resolution_status),
                    _code(row.left_assertion_id) if row.left_assertion_id else "`-`",
                    _code(row.right_assertion_id) if row.right_assertion_id else "`-`",
                    _code(row.left_event_id) if row.left_event_id else "`-`",
                    _code(row.right_event_id) if row.right_event_id else "`-`",
                ]
            )
            + " |"
        )
    if not snapshot.contradictions:
        lines.append("| `-` | `-` | `-` | `-` | `-` | `-` | `-` | `-` | `-` |")
    lines.append("")
    return _page("contradictions", "contradictions.md", "Contradictions", lines)


def _render_questions(snapshot: CkbWikiSnapshot) -> RenderedPage:
    lines = _header_lines(snapshot, page_id="questions", title="Questions")
    lines.extend(
        [
            "## Questions / Gaps",
            "",
            "| question_id | type | status | priority | build_id | blocking_reason | question_text |",  # noqa: E501
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for row in sorted(snapshot.questions, key=lambda r: str(r.id)):
        lines.append(
            "| "
            + " | ".join(
                [
                    _code(row.id),
                    _code(row.question_type),
                    _code(row.status),
                    _code(row.priority),
                    _code(row.build_id) if row.build_id else "`-`",
                    _escape_inline(row.blocking_reason, limit=120),
                    _escape_inline(row.question_text, limit=180),
                ]
            )
            + " |"
        )
    if not snapshot.questions:
        lines.append("| `-` | `-` | `-` | `-` | `-` | - | no questions |")
    lines.append("")
    return _page("questions", "questions.md", "Questions", lines)


def _render_sources(snapshot: CkbWikiSnapshot) -> RenderedPage:
    lines = _header_lines(snapshot, page_id="sources", title="Source Spans")
    lines.extend(
        [
            "## Source Spans",
            "",
            "Quotes are not rendered as raw long text; IDs and locator metadata only.",
            "",
            "| source_span_id | document_id | document_version_id | page_no | char_start | char_end | validation | anchor_confidence | quote_sha256 | locator_hash |",  # noqa: E501
            "| --- | --- | --- | ---: | ---: | ---: | --- | ---: | --- | --- |",
        ]
    )
    for row in sorted(
        snapshot.source_spans,
        key=lambda r: (
            str(r.document_id),
            int(r.page_no or 0),
            int(r.char_start or -1),
            str(r.id),
        ),
    ):
        lines.append(
            "| "
            + " | ".join(
                [
                    _code(row.id),
                    _code(row.document_id),
                    _code(row.document_version_id),
                    str(row.page_no if row.page_no is not None else ""),
                    str(row.char_start if row.char_start is not None else ""),
                    str(row.char_end if row.char_end is not None else ""),
                    _code(row.validation_status),
                    f"{float(row.anchor_confidence):.3f}",
                    _code(row.quote_sha256),
                    _code(row.locator_hash) if row.locator_hash else "`-`",
                ]
            )
            + " |"
        )
    if not snapshot.source_spans:
        lines.append("| `-` | `-` | `-` |  |  |  | `-` | 0.000 | `-` | `-` |")
    lines.append("")
    return _page("sources", "sources.md", "Source Spans", lines)


def render_wiki(snapshot: CkbWikiSnapshot) -> RenderedWiki:
    """Рендерит детерминированный набор Markdown-страниц из CKB snapshot."""

    if not snapshot.case_id:
        raise ValueError("case_id is required")
    if str(snapshot.build.case_id) != str(snapshot.case_id):
        raise ValueError("build.case_id does not match snapshot.case_id")
    if snapshot.wiki_version is not None and str(snapshot.wiki_version.case_id) != str(snapshot.case_id):  # noqa: E501
        raise ValueError("wiki_version.case_id does not match snapshot.case_id")

    pages = [
        _render_index(snapshot),
        _render_assertions(snapshot),
        _render_events(snapshot),
        _render_entities(snapshot),
        _render_contradictions(snapshot),
        _render_questions(snapshot),
        _render_sources(snapshot),
    ]
    # Стабильный порядок страниц.
    pages = sorted(pages, key=lambda p: p.path)

    page_index = [
        {
            "page_id": page.page_id,
            "path": page.path,
            "title": page.title,
            "sha256": page.sha256,
        }
        for page in pages
    ]
    checksums = {page.path: page.sha256 for page in pages}
    manifest: dict[str, Any] = {
        "schema_version": _SCHEMA_VERSION,
        "materializer_version": MATERIALIZER_VERSION,
        "case_id": str(snapshot.case_id),
        "build_id": str(snapshot.build.id),
        "wiki_version_id": str(snapshot.wiki_version.id) if snapshot.wiki_version else None,
        "input_snapshot_hash": snapshot.build.input_snapshot_hash,
        "page_index": page_index,
        "checksums": checksums,
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(  # noqa: E501
        "utf-8"
    )
    manifest_sha256 = _sha256_bytes(manifest_bytes)
    manifest["manifest_sha256"] = manifest_sha256
    return RenderedWiki(pages=pages, manifest=manifest, manifest_sha256=manifest_sha256)


def manifest_to_bytes(manifest: dict[str, Any]) -> bytes:
    """Каноническая сериализация manifest (без плавающих полей времени)."""

    payload = {k: v for k, v in manifest.items() if k != "manifest_sha256"}
    # manifest_sha256 считается по каноническому payload без самого поля.
    stable = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")  # noqa: E501
    digest = _sha256_bytes(stable)
    enriched = dict(payload)
    enriched["manifest_sha256"] = digest
    return json.dumps(enriched, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")  # noqa: E501


def assert_safe_rendered_text(text: str) -> None:
    """Fail-closed проверка на запрещенный raw/active content."""

    lowered = text.lower()
    forbidden = ("<script", "<iframe", "<object", "<embed", "javascript:", "onerror=", "onload=")
    for token in forbidden:
        if token in lowered:
            raise ValueError(f"unsafe content detected: {token}")
    # Raw HTML tags вообще не должны появляться.
    if _HTML_TAG_RE.search(text):
        raise ValueError("unsafe html tag detected")
    # Активные markdown links [x](http...) запрещены.
    if re.search(r"\[[^\]]+\]\((?:https?|javascript|data|file|mailto):", lowered):
        raise ValueError("active markdown link detected")
