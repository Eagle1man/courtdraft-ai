"""API локального обезличивания документов и проектов."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.repositories import CasePassportRepository
from app.drafting.morphology import name_variants
from app.masking.audit import audit_case
from app.masking.documents import DocumentMaskResult
from app.masking.models import MaskingError, MaskingPolicy
from app.masking.reindex import reindex_after_masking
from app.masking.service import MaskingService, MaskingStore, StoredMaskingRun
from app.masking.text import mask_text
from app.models.entities import Case, CaseDocument
from app.schemas.masking import (
    MaskingApplyIn,
    MaskingFindingOut,
    MaskingPreviewIn,
    MaskingRunOut,
)
from app.services.case_service import CaseService, db, session_scope
from app.services.draft_service import DraftService
from app.storage.case_files import resolve

router = APIRouter(prefix="/api/cases", tags=["masking"])


async def get_session() -> AsyncIterator[AsyncSession]:
    if not db.available:
        raise HTTPException(status_code=503, detail="База данных недоступна")
    async with session_scope(db.factory) as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


def _ensure_access(case: Case, student_code: str | None) -> None:
    if case.student_code and (not student_code or case.student_code != student_code):
        raise HTTPException(status_code=403, detail="Доступ к делу запрещён")


async def _known_names(case: Case, session: AsyncSession) -> tuple[str, ...]:
    names: set[str] = {participant.name for participant in case.participants if participant.name}
    record = await CasePassportRepository(session).get_for_case(case.id)
    if record is not None and isinstance(record.payload, dict):
        parties = record.payload.get("parties")
        if isinstance(parties, dict):
            for party in parties.values():
                if isinstance(party, dict) and isinstance(party.get("full"), str):
                    names.add(party["full"])
    variants: set[str] = set()
    for name in names:
        variants.update(name_variants(name))
    return tuple(sorted(variants, key=lambda item: (-len(item), item)))


def _out(
    result: DocumentMaskResult,
    *,
    case_id: uuid.UUID,
    target_type: str,
    target_id: uuid.UUID,
    preview_token: str = "",
    run: StoredMaskingRun | None = None,
) -> MaskingRunOut:
    return MaskingRunOut(
        run_id=run.run_id if run else None,
        preview_token=preview_token,
        target_type=target_type,
        target_id=target_id,
        status="applied" if run else "preview",
        safe=result.safe,
        findings=[
            MaskingFindingOut(
                id=item.id,
                category=item.category,
                token=item.token,
                fingerprint=item.fingerprint,
                confidence=item.confidence,
                start=item.start,
                end=item.end,
                location=item.location,
                context=item.context,
                requires_review=item.requires_review,
            )
            for item in result.findings
        ],
        masked_text=result.masked_text,
        filename=result.filename,
        mime_type=result.mime_type,
        download_url=f"/api/cases/{case_id}/masking/{run.run_id}/download" if run else None,
        message="Маскирование применено" if run else "Проверьте находки перед применением",
    )


async def _document_data(
    case_id: uuid.UUID,
    document_id: uuid.UUID,
    session: AsyncSession,
    settings: Settings,
) -> tuple[CaseDocument, bytes]:
    document = await CaseService(session).documents.get(document_id)
    if document is None or document.case_id != case_id:
        raise HTTPException(status_code=404, detail="Документ не найден")
    original: Path | None = None
    if isinstance(document.metadata_json, dict):
        original = resolve(settings, str(document.metadata_json.get("original_path", "")))
    data = original.read_bytes() if original is not None else document.text.encode("utf-8")
    return document, data


async def _draft_data(
    case_id: uuid.UUID,
    draft_id: uuid.UUID,
    session: AsyncSession,
) -> tuple[str, str, str, str]:
    service = DraftService(session)
    draft = await service.drafts.get(draft_id)
    if draft is None or draft.case_id != case_id:
        raise HTTPException(status_code=404, detail="Проект не найден")
    versions = await service.list_versions(draft_id)
    if not versions:
        raise HTTPException(status_code=404, detail="У проекта нет версий")
    case = await service.cases.get(case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="Дело не найдено")
    title = "Исковое заявление" if draft.document_kind == "claim" else "Решение суда"
    return title, versions[-1].text or "", case.case_number, case.court_name


@router.post("/{case_id}/masking/preview", response_model=MaskingRunOut)
async def preview_masking(
    case_id: uuid.UUID,
    payload: MaskingPreviewIn,
    request: Request,
    session: SessionDep,
    student_code: Annotated[str | None, Query()] = None,
) -> MaskingRunOut:
    case = await CaseService(session).get_case(case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="Дело не найдено")
    _ensure_access(case, student_code)
    service = MaskingService(request.app.state.settings)
    policy = service.policy(payload.policy)
    names = await _known_names(case, session)
    try:
        if payload.target_type == "document":
            document, data = await _document_data(
                case_id, payload.target_id, session, request.app.state.settings
            )
            result = service.preview_document(
                document.filename, data, policy=policy, known_names=names
            )
        else:
            title, text, number, court = await _draft_data(
                case_id, payload.target_id, session
            )
            result = service.preview_draft(
                title=title,
                text=text,
                case_number=number,
                court=court,
                policy=policy,
                known_names=names,
            )
    except MaskingError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    token = service.preview_token(
        case_id,
        target_type=payload.target_type,
        target_id=payload.target_id,
        policy=policy,
        finding_ids=[item.id for item in result.findings],
    )
    return _out(
        result,
        case_id=case_id,
        target_type=payload.target_type,
        target_id=payload.target_id,
        preview_token=token,
    )


@router.post("/{case_id}/masking/apply", response_model=MaskingRunOut)
async def apply_masking(
    case_id: uuid.UUID,
    payload: MaskingApplyIn,
    request: Request,
    session: SessionDep,
    student_code: Annotated[str | None, Query()] = None,
) -> MaskingRunOut:
    case = await CaseService(session).get_case(case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="Дело не найдено")
    _ensure_access(case, student_code)
    service = MaskingService(request.app.state.settings)
    policy: MaskingPolicy = service.policy(payload.policy)
    names = await _known_names(case, session)

    document: CaseDocument | None = None
    try:
        if payload.target_type == "document":
            document, data = await _document_data(
                case_id, payload.target_id, session, request.app.state.settings
            )
            result = service.preview_document(
                document.filename, data, policy=policy, known_names=names
            )
            chunk_results = [
                mask_text(
                    chunk.text,
                    policy=policy,
                    known_names=names,
                    secret=service.secret,
                )
                for chunk in document.chunks
            ]
            if any(item.residual for item in chunk_results):
                raise MaskingError(
                    "После обезличивания фрагментов остались персональные данные"
                )
        else:
            title, text, number, court = await _draft_data(
                case_id, payload.target_id, session
            )
            result = service.preview_draft(
                title=title,
                text=text,
                case_number=number,
                court=court,
                policy=policy,
                known_names=names,
            )
    except MaskingError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        run = service.apply(
            case_id,
            target_type=payload.target_type,
            target_id=payload.target_id,
            result=result,
            policy=policy,
            approved_finding_ids=payload.approved_finding_ids,
            preview_token=payload.preview_token,
            confirmed=payload.confirmed,
        )
    except MaskingError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if document is not None:
        metadata = dict(document.metadata_json or {})
        metadata.update(
            {
                "original_sha256": document.sha256,
                "masked_sha256": hashlib.sha256(result.data).hexdigest(),
                "masking_run_id": run.run_id,
                "masked_at": run.report["created_at"],
            }
        )
        metadata.pop("reindex_required", None)
        document.text = result.masked_text
        document.sha256 = metadata["masked_sha256"]
        document.metadata_json = metadata
        try:
            # reindex_after_masking коммитит БД только после подтверждённой
            # замены индекса; при ошибке откатывает всю транзакцию, включая
            # document.text/sha256/metadata и заменённые чанки.
            await reindex_after_masking(
                session,
                case_id,
                request.app.state.settings,
            )
        except MaskingError as exc:
            service.store.delete_run(case_id, run.run_id)
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    return _out(
        result,
        case_id=case_id,
        target_type=payload.target_type,
        target_id=payload.target_id,
        run=run,
    )


@router.get("/{case_id}/masking/audit")
async def audit_masking(
    case_id: uuid.UUID,
    request: Request,
    session: SessionDep,
    student_code: Annotated[str | None, Query()] = None,
) -> dict[str, Any]:
    """Проверить все хранилища дела на остаточные персональные данные."""

    case = await CaseService(session).get_case(case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="Дело не найдено")
    _ensure_access(case, student_code)
    report = await audit_case(
        session,
        case_id,
        secret=request.app.state.settings.secret_key or "change-me-in-production",
        storage_dir=request.app.state.settings.storage_dir,
        settings=request.app.state.settings,
    )
    return report.as_dict()


@router.get("/{case_id}/masking/{run_id}/download")
async def download_masked(
    case_id: uuid.UUID,
    run_id: str,
    request: Request,
    session: SessionDep,
    student_code: Annotated[str | None, Query()] = None,
) -> Response:
    case = await CaseService(session).get_case(case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="Дело не найдено")
    _ensure_access(case, student_code)
    run = MaskingStore(request.app.state.settings).load(case_id, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Маскированная копия не найдена")
    return Response(
        content=run.path.read_bytes(),
        media_type=run.mime_type,
        headers={
            "Content-Disposition": (
                f'attachment; filename="masked_document"; '
                f"filename*=UTF-8''{quote(run.filename)}"
            ),
            "Cache-Control": "no-store",
        },
    )
