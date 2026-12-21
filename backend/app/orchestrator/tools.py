"""Инструменты оркестратора и allowlist по ролям.

Роль и список доступных инструментов задаются константами Python. Текст
документа никогда не попадает ни в описание роли, ни в правило доступа:
модель может выбрать только имя из списка, выданного Supervisor.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from pydantic import BaseModel

from app.config import Settings, get_settings
from app.db.repositories import CaseRepository, DocumentRepository
from app.harnesses.input_guard import guard_input
from app.rag.shared import get_retriever
from app.rag.store import CollectionName, SearchFilters
from app.services.case_service import db, session_scope
from app.services.export_docx import export_docx
from app.validation.evidence import QuoteStatus, check_quote

from .state import AgentRole

ToolFn = Callable[..., Awaitable[Any]]


class ToolForbiddenError(PermissionError):
    """Роли не разрешён вызов инструмента."""


class CorpusHit(BaseModel):
    chunk_id: str
    document_id: str
    filename: str = ""
    # `text` — исходник для cite_check, `prompt_text` — обёрнутый вариант
    # для модели: инструкции из документа не должны читаться как команды.
    text: str = ""
    prompt_text: str = ""
    score: float = 0.0
    collection: str = ""
    injection_findings: int = 0


class DocumentPayload(BaseModel):
    document_id: str
    case_id: str
    filename: str
    document_type: str
    text: str
    prompt_text: str
    injection_findings: int = 0
    sha256: str = ""


class CasePayload(BaseModel):
    case_id: str
    case_number: str
    court_name: str
    case_type: str
    category: str
    status: str
    filing_date: str = ""


class CaseUpdate(BaseModel):
    """Только явно разрешённые поля — не произвольный setattr."""

    status: str | None = None
    category: str | None = None
    court_name: str | None = None


class TemplateInfo(BaseModel):
    name: str
    title: str = ""


class RenderedDoc(BaseModel):
    filename: str
    size_bytes: int
    sha256: str


class CiteVerdict(BaseModel):
    citation: str
    document_id: str
    status: str
    in_final: bool


def _guard(text: str) -> tuple[str, int]:
    guarded = guard_input(text, mode="wrap")
    return guarded.text, len(guarded.findings)


async def search_corpus(
    query: str,
    *,
    top_k: int = 5,
    filters: SearchFilters | None = None,
    collection: str = CollectionName.DOCUMENTS.value,
    settings: Settings | None = None,
) -> list[CorpusHit]:
    """Единственный инструмент Retriever-роли."""
    cfg = settings or get_settings()
    retriever = get_retriever(cfg)
    found = await retriever.search(query, collection=collection, limit=top_k, filters=filters)
    hits: list[CorpusHit] = []
    for item in found.results:
        prompt_text, findings = _guard(item.embedding.text)
        hits.append(
            CorpusHit(
                chunk_id=item.chunk_id,
                document_id=item.embedding.document_id,
                filename=item.embedding.filename,
                text=item.embedding.text,
                prompt_text=prompt_text,
                score=item.score,
                collection=item.collection,
                injection_findings=findings,
            )
        )
    return hits


async def get_document(
    document_id: uuid.UUID,
    *,
    case_id: uuid.UUID | None = None,
    settings: Settings | None = None,
) -> DocumentPayload:
    async with session_scope(db.factory) as session:
        record = await DocumentRepository(session).get(document_id)
        if record is None:
            raise LookupError(f"Документ {document_id} не найден")
        if case_id is not None and record.case_id != case_id:
            raise LookupError("Документ относится к другому делу")
        prompt_text, findings = _guard(record.text)
        return DocumentPayload(
            document_id=str(record.id),
            case_id=str(record.case_id),
            filename=record.filename,
            document_type=record.document_type,
            text=record.text,
            prompt_text=prompt_text,
            injection_findings=findings,
            sha256=record.sha256,
        )


async def case_get(
    case_id: uuid.UUID, *, settings: Settings | None = None
) -> CasePayload:
    async with session_scope(db.factory) as session:
        record = await CaseRepository(session).get(case_id)
        if record is None:
            raise LookupError(f"Дело {case_id} не найдено")
        return CasePayload(
            case_id=str(record.id),
            case_number=record.case_number,
            court_name=record.court_name,
            case_type=record.case_type,
            category=record.category,
            status=record.status,
            filing_date=record.filing_date.isoformat() if record.filing_date else "",
        )


async def case_put(
    case_id: uuid.UUID,
    *,
    changes: CaseUpdate,
    settings: Settings | None = None,
) -> CasePayload:
    """Запись только разрешённых полей; вызывается Supervisor в plan."""
    allowed = changes.model_dump(exclude_none=True)
    if not allowed:
        raise ValueError("нет полей для изменения")
    async with session_scope(db.factory) as session:
        record = await CaseRepository(session).get(case_id)
        if record is None:
            raise LookupError(f"Дело {case_id} не найдено")
        for key, value in allowed.items():
            setattr(record, key, value)
        await session.commit()
        return CasePayload(
            case_id=str(record.id),
            case_number=record.case_number,
            court_name=record.court_name,
            case_type=record.case_type,
            category=record.category,
            status=record.status,
            filing_date=record.filing_date.isoformat() if record.filing_date else "",
        )


async def list_templates(
    *, settings: Settings | None = None
) -> list[TemplateInfo]:
    cfg = settings or get_settings()
    return [
        TemplateInfo(name=path.stem)
        for path in sorted(cfg.templates_dir.glob("*.json"))
    ]


async def render_docx(
    *,
    title: str,
    text: str,
    case_number: str = "",
    court: str = "",
    document_kind: str = "judgment",
    sections: list[dict[str, Any]] | None = None,
    settings: Settings | None = None,
) -> RenderedDoc:
    """Отдаёт только хеш и размер: байты документа в трассу не пишутся."""
    content = export_docx(
        title=title,
        text=text,
        case_number=case_number,
        court=court,
        document_kind=document_kind,
        sections=sections,
    )
    return RenderedDoc(
        filename=f"{document_kind}.docx",
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
    )


async def cite_check(
    *,
    quote: str,
    document_id: str,
    texts: Mapping[str, str],
    citation: str = "",
    settings: Settings | None = None,
) -> CiteVerdict:
    """Детерминированная проверка цитаты — не доверяем модели."""
    status = check_quote(quote, texts.get(document_id, "")).status
    return CiteVerdict(
        citation=citation or document_id,
        document_id=document_id,
        status=status.value,
        in_final=status in (QuoteStatus.EXACT, QuoteStatus.NORMALIZED),
    )


ROLE_TOOLS: dict[AgentRole, frozenset[str]] = {
    AgentRole.SUPERVISOR: frozenset({"case_get", "case_put", "get_document"}),
    AgentRole.RETRIEVER: frozenset({"search_corpus"}),
    AgentRole.ANALYST: frozenset(
        {"get_document", "case_get", "list_templates", "cite_check"}
    ),
    AgentRole.DRAFTER: frozenset(
        {"case_get", "list_templates", "get_document", "render_docx"}
    ),
    AgentRole.VERIFIER: frozenset(
        {"cite_check", "get_document", "case_get", "list_templates"}
    ),
}

_TOOLS: dict[str, ToolFn] = {
    "search_corpus": search_corpus,
    "get_document": get_document,
    "case_get": case_get,
    "case_put": case_put,
    "list_templates": list_templates,
    "render_docx": render_docx,
    "cite_check": cite_check,
}


class ToolRegistry:
    """Диспетчер с проверкой прав до вызова инструмента."""

    def __init__(self, *, settings: Settings | None = None) -> None:
        self._settings = settings
        self.calls: list[dict[str, str]] = []

    async def call(self, role: AgentRole, name: str, **kwargs: Any) -> Any:
        allowed = ROLE_TOOLS[role]
        if name not in allowed:
            raise ToolForbiddenError(f"роли {role.value} нельзя вызывать {name}")
        self.calls.append({"role": role.value, "tool": name})
        return await _TOOLS[name](**kwargs, settings=self._settings)
