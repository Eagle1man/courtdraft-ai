"""M5: поиск, рендер DOCX, чат SSE и манифест."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.audit.chain import append
from app.auth.rbac import Principal, require_roles
from app.config import Settings
from app.db.repositories import CaseRepository
from app.orchestrator.service import run_orchestrator
from app.orchestrator.tools import search_corpus
from app.ratelimit import limiter
from app.services.case_service import db, session_scope
from app.services.export_docx import export_docx
from app.services.health_service import VERSION

router = APIRouter(prefix="/api", tags=["core"])

Writer = Annotated[Principal | None, Depends(require_roles("admin", "lawyer"))]


class SearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=50)


class RenderIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    text: str = Field(min_length=1)
    case_number: str = Field(default="", max_length=100)
    court: str = Field(default="", max_length=300)
    document_kind: str = Field(default="judgment", max_length=30)


class MessageIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


def _settings(request: Request) -> Settings:
    cfg = getattr(request.app.state, "settings", None)
    if cfg is None:
        raise HTTPException(status_code=500, detail="конфигурация приложения недоступна")
    return cast(Settings, cfg)


def _actor(principal: Principal | None) -> str:
    return principal.username if principal else "local"


def _role(principal: Principal | None) -> str:
    return principal.role if principal else "local"


@router.post("/search")
@limiter.limit("30/minute")
async def search(payload: SearchIn, request: Request, principal: Writer) -> dict[str, Any]:
    cfg = _settings(request)
    hits = await search_corpus(payload.query, top_k=payload.top_k, settings=cfg)
    append(
        cfg.audit_log_path,
        actor=_actor(principal),
        role=_role(principal),
        action="search",
        status=200,
    )
    return {
        "hits": [
            {
                "chunk_id": hit.chunk_id,
                "document_id": hit.document_id,
                "citation": f"{hit.filename} [{hit.document_id}]",
                "text": hit.prompt_text[:500],
                "status": "needs_review" if hit.injection_findings else "source_match",
            }
            for hit in hits
        ]
    }


@router.post("/documents/render")
@limiter.limit("10/minute")
async def render(
    payload: RenderIn, request: Request, principal: Writer
) -> Response:
    cfg = _settings(request)
    content = export_docx(
        title=payload.title,
        text=payload.text,
        case_number=payload.case_number,
        court=payload.court,
        document_kind=payload.document_kind,
    )
    append(
        cfg.audit_log_path,
        actor=_actor(principal),
        role=_role(principal),
        action="documents.render",
        status=200,
        case_id=payload.case_number,
    )
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f'attachment; filename="{payload.document_kind}.docx"'
        },
    )


@router.post("/cases/{case_id}/messages")
async def messages(
    case_id: str, payload: MessageIn, request: Request, principal: Writer
) -> Response:
    """SSE-поток: принятие сообщения и результат оркестратора.

    Чат не придумывает ответ: при включённом оркестраторе он запускает
    прогон и передаёт его честный статус; при выключенном — сообщает,
    что функция недоступна.
    """
    import uuid

    cfg = _settings(request)
    try:
        parsed = uuid.UUID(case_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="case_id должен быть UUID") from exc
    async with session_scope(db.factory) as session:
        case = await CaseRepository(session).get(parsed)
    if case is None:
        raise HTTPException(status_code=404, detail="Дело не найдено")

    def event(obj: dict[str, Any]) -> str:
        return "data: " + json.dumps(obj, ensure_ascii=False) + "\n\n"

    async def stream() -> AsyncIterator[str]:
        yield event({"type": "accepted", "case_id": case_id})
        if cfg.orchestrator_enabled:
            result = await run_orchestrator(
                parsed, actor=_actor(principal), settings=cfg
            )
            yield event(
                {
                    "type": "status",
                    "stage": result.get("stage", ""),
                    "status": result.get("status", ""),
                    "run_id": result.get("run_id", ""),
                }
            )
        else:
            yield event(
                {
                    "type": "error",
                    "error": "Оркестратор выключен: ORCHESTRATOR_ENABLED=false",
                }
            )
        append(
            cfg.audit_log_path,
            actor=_actor(principal),
            role=_role(principal),
            action="cases.messages",
            status=200,
            case_id=case_id,
        )
        yield event({"type": "finished"})

    return Response(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/manifest")
async def manifest(request: Request) -> dict[str, Any]:
    cfg = _settings(request)
    from app.audit.chain import _last

    seq, head = _last(cfg.audit_log_path)
    return {
        "version": VERSION,
        "profile": cfg.product_profile.value,
        "providers": {
            "llm": cfg.llm_provider.value,
            "embeddings": cfg.embedding_provider.value,
        },
        "features": {
            "orchestrator": cfg.orchestrator_enabled,
            "hitl": cfg.hitl_enabled,
            "answer_contract": cfg.answer_contract_enabled,
            "auth": cfg.auth_mode.value,
            "rate_limit": cfg.rate_limit_enabled,
        },
        "audit_chain": {"seq": seq, "head": head},
    }
