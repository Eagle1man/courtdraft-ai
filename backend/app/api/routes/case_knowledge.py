"""CKB router factory (flag-gated, deny-by-default).

ВАЖНО:
- Router НЕ подключён к `app.main` (P0-F / rollout safety).
- D-011 (модель auth/case-scope для CKB endpoints) НЕ решён: поэтому endpoints
  возвращают 403/disabled by default даже при наличии фабрики.
- Никаких side effects при импорте. Роутер создаётся только фабрикой.
- Все операции case-scoped и read-only (query/preview/status). Build endpoint
  не выполняет pipeline, только возвращает disabled/denied.

Этот модуль не должен использоваться для production wiring до закрытия GATE 3
и owner decision D-011.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.ckb_repository import CkbNotFoundError, CkbRepository
from app.services.case_service import db, session_scope
from app.services.ckb.publisher import CkbPublishError
from app.services.ckb.query_service import CkbQueryAccessDenied, CkbQueryError, CkbQueryService

# Deny-by-default: D-011 unresolved, router not mounted in main.py.
CKB_ENDPOINTS_DISABLED_DETAIL = (
    "CKB endpoints are disabled by default (D-011 unresolved, flag-gated). "
    "No production wiring; do not mount this router."
)


def _is_ckb_enabled() -> bool:
    cfg = get_settings()
    enabled = bool(getattr(cfg, "case_knowledge_wiki_enabled", False))
    mode = str(getattr(cfg, "case_knowledge_wiki_mode", "off") or "off").lower()
    # P0-F: default OFF, no ACTIVE.
    if mode == "active":
        return False
    return enabled and mode in {"build_only", "shadow", "manual_preview"}


def _make_guard(*, allow_endpoints: bool) -> Any:
    def _guard() -> None:
        # D-011 unresolved => deny by default regardless of flag unless caller explicitly
        # enables this internal factory for isolated tests.
        if not allow_endpoints:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail=CKB_ENDPOINTS_DISABLED_DETAIL
            )
        if not _is_ckb_enabled():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail=CKB_ENDPOINTS_DISABLED_DETAIL
            )

    return _guard




def _storage_root() -> Path:
    return Path(get_settings().storage_dir)


async def get_ckb_status(*, session: AsyncSession, case_id: uuid.UUID) -> dict[str, Any]:
    """Read-only case-scoped status projection. Safe function; endpoint is deny-by-default."""
    repo = CkbRepository(session)
    current = await repo.get_current_published_wiki_version(case_id)
    builds = await repo.list_build_runs(case_id)
    return {
        "case_id": str(case_id),
        "published": current is not None,
        "current_wiki_version_id": str(current.id) if current else None,
        "current_build_id": str(current.wiki_build_id) if current else None,
        "build_count": len(builds),
        "latest_build_id": str(builds[0].id) if builds else None,
        "latest_build_status": builds[0].status if builds else None,
    }


async def get_ckb_query(
    *,
    session: AsyncSession,
    case_id: uuid.UUID,
    wiki_version_id: uuid.UUID | None = None,
    include: set[str] | None = None,
) -> dict[str, Any]:
    """Read-only case-scoped published query. No side effects, no staging access."""
    service = CkbQueryService(storage_root=_storage_root())
    return await service.query_published(
        session,
        case_id=case_id,
        wiki_version_id=wiki_version_id,
        include=include,
    )


async def get_ckb_preview(
    *,
    session: AsyncSession,
    case_id: uuid.UUID,
    wiki_version_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Read-only preview metadata for published snapshot. No raw markdown serving."""
    data = await get_ckb_query(
        session=session,
        case_id=case_id,
        wiki_version_id=wiki_version_id,
        include={"assertions", "events", "entities", "contradictions", "questions", "source_spans"},
    )
    # Preview returns IDs/statuses/counts only; no raw document text.
    return {
        "case_id": data["case_id"],
        "wiki_version_id": data["wiki_version_id"],
        "build_id": data["build_id"],
        "publication_status": data["publication_status"],
        "is_current": data["is_current"],
        "counts": {
            "assertions": len(data.get("assertions", [])),
            "events": len(data.get("events", [])),
            "entities": len(data.get("entities", [])),
            "contradictions": len(data.get("contradictions", [])),
            "questions": len(data.get("questions", [])),
            "source_spans": len(data.get("source_spans", [])),
        },
    }


async def post_ckb_build(*, case_id: uuid.UUID) -> dict[str, Any]:
    """Build endpoint is intentionally disabled (pipeline not wired / D-011 unresolved)."""
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=CKB_ENDPOINTS_DISABLED_DETAIL,
    )


def create_case_knowledge_router(*, allow_endpoints: bool = False) -> APIRouter:
    """Создаёт CKB router. По умолчанию deny-by-default (403).

    Router не монтируется в main.py. Даже при allow_endpoints=True требуется
    включённый feature flag; D-011 остаётся unresolved, поэтому использование
    ограничено изолированными тестами/контролируемым окружением.
    """

    guard = _make_guard(allow_endpoints=allow_endpoints)
    router = APIRouter(
        prefix="/api/cases/{case_id}/ckb",
        tags=["case-knowledge"],
        dependencies=[Depends(guard)],
    )

    @router.post("/build")
    async def build_case_knowledge(case_id: uuid.UUID) -> dict[str, Any]:
        return await post_ckb_build(case_id=case_id)

    @router.get("/status")
    async def case_knowledge_status(case_id: uuid.UUID) -> dict[str, Any]:
        try:
            async with session_scope(db.factory) as session:
                return await get_ckb_status(session=session, case_id=case_id)
        except CkbNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @router.get("/query")
    async def case_knowledge_query(
        case_id: uuid.UUID,
        wiki_version_id: uuid.UUID | None = Query(default=None),
    ) -> dict[str, Any]:
        try:
            async with session_scope(db.factory) as session:
                return await get_ckb_query(
                    session=session, case_id=case_id, wiki_version_id=wiki_version_id
                )
        except CkbQueryAccessDenied as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
        except CkbNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except (CkbQueryError, CkbPublishError, ValueError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @router.get("/preview")
    async def case_knowledge_preview(
        case_id: uuid.UUID,
        wiki_version_id: uuid.UUID | None = Query(default=None),
    ) -> dict[str, Any]:
        try:
            async with session_scope(db.factory) as session:
                return await get_ckb_preview(
                    session=session, case_id=case_id, wiki_version_id=wiki_version_id
                )
        except CkbQueryAccessDenied as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
        except CkbNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except (CkbQueryError, CkbPublishError, ValueError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return router
