"""Подтверждение судьи перед созданием проекта (Фаза C).

Эндпоинты работают на тонком графе: ``start`` останавливается перед
генерацией, ``approve`` продолжает, ``reject`` завершает без проекта.
Без явного ``HITL_ENABLED=true`` роутер не подключается.
"""

from __future__ import annotations

import threading
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.auth.rbac import Principal, require_roles
from app.hitl.graph import HitlService
from app.services.case_service import db, session_scope
from app.services.draft_service import DraftService

router = APIRouter(prefix="/api/hitl", tags=["hitl"])

#: Подтверждение человека — привилегированное действие даже в local-режиме.
Writer = Annotated[Principal | None, Depends(require_roles("admin", "lawyer"))]


class StartIn(BaseModel):
    case_id: str
    actor: str = Field(default="судья", min_length=1)
    template_name: str | None = None
    document_kind: str | None = None


class DecisionIn(BaseModel):
    actor: str = Field(default="судья", min_length=1)


def _serialize(result: tuple[Any, Any, Any, Any]) -> dict[str, Any]:
    """Сериализовать результат пайплайна в JSON для ответа статуса/решения."""
    draft, version, verification, pack = result
    report = verification.to_dict() if hasattr(verification, "to_dict") else {}
    payload: dict[str, Any] = {
        "draft_id": str(getattr(draft, "id", "")),
        "case_id": str(getattr(draft, "case_id", "")),
        "status": str(getattr(draft, "status", "")),
        "version": int(getattr(version, "version", 0)),
        "text": str(getattr(version, "text", "")),
        "citations": list(getattr(version, "citations", None) or []),
        "verification": report,
        "gaps": list(getattr(pack, "gaps", None) or []),
    }
    auto_passport = getattr(verification, "auto_passport", None)
    if isinstance(auto_passport, dict):
        payload["metadata"] = {"auto_passport": auto_passport}
    return payload

async def _generate(
    case_id: Any,
    *,
    template_name: str | None,
    actor: str,
    document_kind: str | None,
) -> dict[str, Any]:
    # Сессия запроса к моменту подтверждения уже закрыта: генерация
    # открывает свою, иначе работала бы на мёртвом соединении.
    async with session_scope(db.factory) as session:
        service = DraftService(session)
        result = await service.generate(
            case_id,
            template_name=template_name,
            actor=actor,
            document_kind=document_kind,
        )
        return _serialize(result)


_service: HitlService | None = None
_service_lock = threading.Lock()


def get_service() -> HitlService:
    """Один граф на процесс: чекпоинты живут в его MemorySaver."""
    global _service
    if _service is None:
        with _service_lock:
            if _service is None:
                _service = HitlService(_generate)
    return _service


ServiceDep = Annotated[HitlService, Depends(get_service)]


def _actor(principal: Principal | None, fallback: str) -> str:
    # В local-режиме actor берётся из токена, а не из тела запроса.
    return principal.username if principal else fallback


@router.post("/runs", status_code=status.HTTP_201_CREATED)
async def start_run(
    payload: StartIn, service: ServiceDep, principal: Writer
) -> dict[str, Any]:
    try:
        uuid.UUID(payload.case_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="case_id должен быть UUID") from exc
    return await service.start(
        case_id=payload.case_id,
        actor=_actor(principal, payload.actor),
        template_name=payload.template_name,
        document_kind=payload.document_kind,
    )


@router.get("/runs/{run_id}")
async def get_run(run_id: str, service: ServiceDep, principal: Writer) -> dict[str, Any]:
    try:
        return await service.status(run_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/runs/{run_id}/approve")
async def approve_run(
    run_id: str, payload: DecisionIn, service: ServiceDep, principal: Writer
) -> dict[str, Any]:
    try:
        return await service.approve(run_id, actor=_actor(principal, payload.actor))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/runs/{run_id}/reject")
async def reject_run(
    run_id: str, payload: DecisionIn, service: ServiceDep, principal: Writer
) -> dict[str, Any]:
    try:
        return await service.reject(run_id, actor=_actor(principal, payload.actor))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
