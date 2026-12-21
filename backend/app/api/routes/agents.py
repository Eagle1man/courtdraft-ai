"""Эндпоинты оркестратора M4 (под флагом ORCHESTRATOR_ENABLED)."""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from pathlib import Path
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.audit.chain import append
from app.auth.rbac import Principal, get_principal, require_roles
from app.config import Settings
from app.db.repositories import CaseRepository
from app.orchestrator.service import run_orchestrator
from app.services.case_service import db, session_scope

router = APIRouter(prefix="/api", tags=["agents"])

_RUN_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")

Writer = Annotated[Principal | None, Depends(require_roles("admin", "lawyer"))]


class RunIn(BaseModel):
    case_id: str
    actor: str = Field(default="судья", min_length=1)
    document_kind: str | None = Field(default=None, max_length=20)


def _settings(request: Request) -> Settings:
    cfg = getattr(request.app.state, "settings", None)
    if cfg is None:
        raise HTTPException(status_code=500, detail="конфигурация приложения недоступна")
    return cast(Settings, cfg)


@router.post("/agents/run", status_code=status.HTTP_201_CREATED)
async def start_run(
    payload: RunIn, request: Request, principal: Writer
) -> dict[str, Any]:
    try:
        case_id = uuid.UUID(payload.case_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="case_id должен быть UUID") from exc

    cfg = _settings(request)
    async with session_scope(db.factory) as session:
        case = await CaseRepository(session).get(case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="Дело не найдено")

    result = await run_orchestrator(
        case_id,
        actor=payload.actor,
        settings=cfg,
        document_kind=payload.document_kind,
    )
    append(
        cfg.audit_log_path,
        actor=principal.username if principal else payload.actor,
        role=principal.role if principal else "local",
        action="agents.run",
        status=201,
        case_id=str(case_id),
        run_id=str(result.get("run_id", "")),
    )
    return result


@router.get("/runs/{run_id}")
async def get_run(
    run_id: str,
    request: Request,
    principal: Annotated[Principal | None, Depends(get_principal)],
) -> dict[str, Any]:
    if not _RUN_ID_RE.fullmatch(run_id):
        raise HTTPException(status_code=422, detail="недопустимый run_id")
    cfg = _settings(request)
    path: Path = cfg.runs_dir / f"{run_id}.json"
    # Файловый ввод вынесен в поток: event loop не должен блокироваться
    # на дисковом чтении трассы.
    if not await asyncio.to_thread(path.is_file):
        raise HTTPException(status_code=404, detail="Прогон не найден")
    try:
        raw = await asyncio.to_thread(path.read_text, encoding="utf-8")
        payload: dict[str, Any] = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=500, detail="трасса повреждена") from exc
    return payload
