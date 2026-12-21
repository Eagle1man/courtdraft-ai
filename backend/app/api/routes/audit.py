"""M5: чтение append-only аудита (только admin)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request

from app.audit.chain import read_all, verify
from app.auth.rbac import Principal, require_admin
from app.config import Settings

router = APIRouter(prefix="/api", tags=["audit"])

Admin = Annotated[Principal | None, Depends(require_admin)]


@router.get("/audit")
async def get_audit(
    request: Request,
    principal: Admin,
    actor: str = "",
    case_id: str = "",
    limit: int = 200,
    verify_chain: bool = False,
) -> dict[str, Any]:
    cfg: Settings = request.app.state.settings
    rows = read_all(cfg.audit_log_path, limit=max(1, min(limit, 1000)))
    if actor:
        rows = [row for row in rows if row.get("actor") == actor]
    if case_id:
        rows = [row for row in rows if row.get("case_id") == case_id]
    result: dict[str, Any] = {"items": rows, "count": len(rows)}
    if verify_chain:
        result["integrity"] = verify(cfg.audit_log_path)
    return result
