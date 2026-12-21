"""Отдельный API анализа материалов защиты; гражданский /draft не меняется."""
from __future__ import annotations

import logging
import re
import uuid
from pathlib import Path
from typing import Annotated, Any, cast

from fastapi import APIRouter, HTTPException, Query, Request, status
from sqlalchemy import select

from app.api.routes.drafts import SessionDep
from app.api.routes.masking import _ensure_access
from app.config import Settings
from app.criminal.agent import AnalysisResult, run_analysis
from app.criminal.skills import REQUIRES_REVIEW, Finding
from app.criminal.vault import CaseVault, VaultUnavailable
from app.models.entities import DocumentChunk
from app.services.case_service import CaseService
from app.verification.laws import LawRegistry

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/criminal", tags=["criminal"])


def _vault_path(case_id: uuid.UUID, settings: Settings) -> Path:
    return settings.storage_dir / "criminal_vault" / f"{case_id}.vault"


def _evidence(finding: Finding) -> list[tuple[str, str]]:
    if finding.evidence:
        return [(item.document_id, item.quote) for item in finding.evidence]
    if finding.source and finding.quote:
        return [(finding.source, finding.quote)]
    return []


def _locate(
    document_id: str,
    quote: str,
    *,
    texts: dict[str, str] | None,
    chunks: dict[str, list[DocumentChunk]] | None,
) -> dict[str, Any]:
    """Локально вычислить абзац; страницу брать только из чанка provenance."""
    source = (texts or {}).get(document_id, "")
    position = source.find(quote) if quote else -1
    paragraph = len(re.split(r"\n\s*\n", source[:position])) if position >= 0 else None
    matching_chunks = [
        chunk for chunk in (chunks or {}).get(document_id, []) if quote in chunk.text
    ]
    page = matching_chunks[0].page if len(matching_chunks) == 1 else None
    if position < 0:
        locator_status = "QUOTE_NOT_FOUND"
    elif len(matching_chunks) > 1:
        locator_status = "EXACT_AMBIGUOUS_PAGE"
    elif page is None:
        locator_status = "EXACT_PARAGRAPH_ONLY"
    else:
        locator_status = "EXACT_PAGE_PARAGRAPH"
    return {
        "document_id": document_id,
        "quote": quote,
        "page": page,
        "paragraph": paragraph,
        "character_start": position if position >= 0 else None,
        "character_end": position + len(quote) if position >= 0 else None,
        "locator_status": locator_status,
    }


def _finding_out(
    finding: Finding,
    *,
    texts: dict[str, str] | None = None,
    chunks: dict[str, list[DocumentChunk]] | None = None,
) -> dict[str, Any]:
    raw_evidence = _evidence(finding)
    evidence = [
        _locate(document_id, quote, texts=texts, chunks=chunks)
        for document_id, quote in raw_evidence
    ]
    verification = finding.verification
    if not verification:
        verification = "QUOTE_MATCHED" if evidence else REQUIRES_REVIEW
    return {
        "code": finding.code,
        "severity": finding.severity.value,
        "reason": finding.reason,
        "source": finding.source,
        "quote": finding.quote,
        "verification": verification,
        "evidence": evidence,
    }


def _mask_analysis_payload(payload: dict[str, Any], vault: CaseVault) -> dict[str, Any]:
    """Маскирует ПДн в строковых полях ответа анализа.

    Анализ строится по исходным текстам (цитаты должны совпадать с источником),
    но наружу API не должен отдавать сырые ФИО/даты/контакты из материалов дела.
    Маскируем только человекочитаемые текстовые поля; идентификаторы и статусы
    оставляем как есть.
    """
    sensitive_keys = {"quote", "reason", "thesis", "text", "source_label"}

    def walk(value: Any, *, key: str = "") -> Any:
        if isinstance(value, dict):
            return {k: walk(v, key=k) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(item, key=key) for item in value]
        if isinstance(value, str) and key in sensitive_keys and value:
            masked, _report = vault.mask(value)
            return masked
        return value

    return cast(dict[str, Any], walk(payload))


def _analysis_out(
    result: AnalysisResult,
    *,
    texts: dict[str, str] | None = None,
    chunks: dict[str, list[DocumentChunk]] | None = None,
) -> dict[str, Any]:
    timeline = []
    for event in result.timeline_view():
        item = dict(event)
        item["locator"] = _locate(
            str(event["source"]), str(event["quote"]), texts=texts, chunks=chunks,
        )
        timeline.append(item)
    return {
        "case_id": result.case_id,
        "blocked": result.blocked,
        "cloud_used": result.cloud_used_view(),
        "cloud_decision": result.cloud_decision_view(),
        "steps": list(result.steps_view()),
        "gaps": result.gaps,
        "timeline": timeline,
        "findings": [
            _finding_out(finding, texts=texts, chunks=chunks)
            for finding in result.findings_view()
        ],
        "cloud_claims": [
            {
                "thesis": claim.thesis,
                "document_id": claim.document_id,
                "quote": claim.quote,
                "verification": claim.verification,
                "locator": _locate(
                    claim.document_id, claim.quote, texts=texts, chunks=chunks,
                ),
            }
            for claim in result.cloud_claims_view()
        ],
        "disclaimer": (
            "Проект аналитической записки защиты, не процессуальный документ. "
            "Не является утверждённым решением или доказательством вины. "
            "Все выводы и пробелы проверяет адвокат."
        ),
    }


@router.post(
    "/cases/{case_id}/analyze",
    responses={
        404: {"description": "Case not found or criminal contour disabled"},
        409: {"description": "Case is not criminal or has no extracted texts"},
        503: {"description": "Criminal vault unavailable"},
    },
)
async def analyze(
    case_id: uuid.UUID,
    request: Request,
    session: SessionDep,
    student_code: Annotated[str | None, Query()] = None,
) -> dict[str, Any]:
    cfg: Settings = request.app.state.settings
    if not cfg.criminal_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Уголовный контур выключен")

    service = CaseService(session)
    case = await service.cases.get(case_id)
    if case is None or case.is_archived:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Дело не найдено")
    _ensure_access(case, student_code)
    if (case.case_type or "").lower() != "criminal":
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Дело не распознано как уголовное (case_type='criminal')",
        )

    documents = await service.documents.list_for_case(case_id)
    texts = {
        str(document.id): document.text or ""
        for document in documents
        if (document.text or "").strip()
    }
    if not texts:
        raise HTTPException(status.HTTP_409_CONFLICT, "В деле нет текстовых материалов")
    source_labels = {str(document.id): document.filename for document in documents}
    source_types = {str(document.id): document.document_type for document in documents}
    chunk_rows = list((await session.execute(
        select(DocumentChunk)
        .where(DocumentChunk.case_id == case_id)
        .order_by(DocumentChunk.document_id, DocumentChunk.chunk_index)
    )).scalars().all())
    chunks: dict[str, list[DocumentChunk]] = {}
    for chunk in chunk_rows:
        chunks.setdefault(str(chunk.document_id), []).append(chunk)

    vault_path = _vault_path(case_id, cfg)
    vault_secret = cfg.criminal_vault_secret.get_secret_value()
    try:
        vault_path.parent.mkdir(parents=True, exist_ok=True)
        vault = CaseVault.open_or_create(
            vault_path,
            case_id=str(case_id),
            texts=list(texts.values()),
            secret=vault_secret,
        )
        vault.extend(list(texts.values()))
        vault.save_with_secret(vault_path, vault_secret)
    except VaultUnavailable as exc:
        logger.warning("criminal vault unavailable: case=%s", case_id)
        detail = str(exc) if cfg.debug else "Защищённое хранилище дела недоступно"
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail) from exc
    except OSError as exc:
        logger.warning("criminal vault io failed: case=%s", case_id)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Не удалось сохранить защищённое хранилище дела",
        ) from exc

    result = await run_analysis(
        case_id=str(case_id),
        texts=texts,
        vault=vault,
        settings=cfg,
        registry=LawRegistry.load(cfg.laws_dir),
        source_labels=source_labels,
        source_types=source_types,
        # В этом API облачный провайдер и consent намеренно не передаются:
        # внешняя обработка требует отдельного разрешённого действия.
        cloud_provider=None,
        consent=None,
    )
    await service.audit.log(
        "criminal.analyzed",
        case_id=case_id,
        actor="user",
        steps=list(result.steps_view()),
        findings=len(result.findings_view()),
        gaps=result.gaps,
        blocked=result.blocked,
        cloud_used=result.cloud_used_view(),
        prompt_version=result.prompt_version,
    )
    payload = _analysis_out(result, texts=texts, chunks=chunks)
    return _mask_analysis_payload(payload, vault)
