"""Аудит персональных данных по всем хранилищам дела.

В отчёт попадают только категория, токен, отпечаток и расположение. Сырые
значения остаются внутри процесса и в ответ не сериализуются.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import Settings
from app.masking.detector import detect, fingerprint
from app.masking.models import PIIFinding
from app.models.entities import (
    CaseDeviation,
    CaseDocument,
    CasePassportRecord,
    Draft,
    EvidenceItem,
    FactRegistry,
    Feedback,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class AuditReport:
    case_id: str
    checked_fields: int
    findings: tuple[PIIFinding, ...]

    @property
    def clean(self) -> bool:
        return not self.findings

    def as_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "checked_fields": self.checked_fields,
            "clean": self.clean,
            "findings": [item.as_dict() for item in self.findings],
        }


def _stringify(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value)


def _check(
    value: Any,
    *,
    entity: str,
    entity_id: str,
    field: str,
    findings: list[PIIFinding],
    secret: str,
    storage: str | None = None,
) -> bool:
    text = _stringify(value)
    if not text:
        return False
    for detection in detect(text):
        findings.append(
            PIIFinding(
                id=f"{entity}:{entity_id}:{field}:{detection.start}:{detection.end}",
                category=detection.category,
                token=f"<{detection.category.upper()}>",
                fingerprint=fingerprint(detection.value, secret),
                confidence=detection.confidence,
                start=detection.start,
                end=detection.end,
                location={
                    "entity": entity,
                    "id": entity_id,
                    "field": field,
                    **({"storage": storage} if storage else {}),
                },
                context="",
                requires_review=True,
            )
        )
    return True


def _stored_files(
    storage_dir: Path, case_id: uuid.UUID
) -> list[tuple[str, str, Path]]:
    """Найти файлы дела в originals/masking/documents без выхода из каталога."""

    found: list[tuple[str, str, Path]] = []
    for store in ("originals", "masking", "documents"):
        root = (storage_dir / store / str(case_id)).resolve()
        if not root.is_dir():
            continue
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            resolved = path.resolve()
            if not resolved.is_relative_to(root):
                continue
            found.append((store, resolved.relative_to(root).as_posix(), resolved))
    return found


def _extract_stored_text(
    path: Path, settings: Settings | None, storage_dir: Path
) -> str:
    from app.ingestion.extract import extract_text

    cfg = settings or Settings(storage_dir=storage_dir, ocr_enabled=True)
    return extract_text(path.name, path.read_bytes(), settings=cfg).text


async def _audit_stored_files(
    *,
    storage_dir: Path,
    case_id: uuid.UUID,
    secret: str,
    settings: Settings | None,
    findings: list[PIIFinding],
) -> int:
    files = await asyncio.to_thread(_stored_files, storage_dir, case_id)
    checked = 0
    for store, relative, path in files:
        path_id = fingerprint(f"{store}/{relative}", secret)
        entity = {
            "originals": "original_file",
            "masking": "masking_artifact",
            "documents": "document_file",
        }[store]
        checked += int(
            _check(
                path.name,
                entity=entity,
                entity_id=path_id,
                field="filename",
                findings=findings,
                secret=secret,
                storage=store,
            )
        )
        try:
            text = await asyncio.to_thread(
                _extract_stored_text, path, settings, storage_dir
            )
        except Exception as exc:  # noqa: BLE001 - недоступный файл не считается чистым
            # Уровень warning, а не debug: без него в прогоне видно только
            # «файл не проверен», а причину приходится искать заново.
            # В лог идёт только тип исключения: имя файла может содержать ПДн.
            logger.warning(
                "Файл дела не проверен (%s); находка unaudited_file добавлена",
                type(exc).__name__,
            )
            findings.append(
                PIIFinding(
                    id=f"{entity}:{path_id}:content:unaudited",
                    category="unaudited_file",
                    token="<НЕ ПРОВЕРЕНО>",  # noqa: S106 - маркер состояния, не секрет
                    fingerprint=path_id,
                    confidence=0.0,
                    start=0,
                    end=0,
                    location={
                        "entity": entity,
                        "id": path_id,
                        "field": "content",
                        "storage": store,
                    },
                    requires_review=True,
                )
            )
            continue
        checked += int(
            _check(
                text,
                entity=entity,
                entity_id=path_id,
                field="content",
                findings=findings,
                secret=secret,
                storage=store,
            )
        )
    return checked


async def audit_case(
    session: AsyncSession,
    case_id: uuid.UUID,
    secret: str = "change-me-in-production",  # noqa: S107
    *,
    storage_dir: Path | None = None,
    settings: Settings | None = None,
) -> AuditReport:
    """Проверить текстовые и JSON-поля дела на остаточные PII."""

    findings: list[PIIFinding] = []
    checked = 0

    def check(value: Any, **kwargs: Any) -> bool:
        return _check(value, secret=secret, **kwargs)

    documents = await session.scalars(
        select(CaseDocument)
        .options(selectinload(CaseDocument.chunks))
        .where(CaseDocument.case_id == case_id)
    )
    for document in documents:
        doc_id = str(document.id)
        checked += int(
            check(
                document.text,
                entity="document",
                entity_id=doc_id,
                field="text",
                findings=findings,
            )
        )
        checked += int(
            check(
                document.metadata_json,
                entity="document",
                entity_id=doc_id,
                field="metadata",
                findings=findings,
            )
        )
        for chunk in document.chunks:
            checked += int(
                check(
                    chunk.text,
                    entity="chunk",
                    entity_id=str(chunk.id),
                    field="text",
                    findings=findings,
                )
            )

    for model, field in (
        (EvidenceItem, "content"),
        (EvidenceItem, "source"),
        (FactRegistry, "payload"),
        (CasePassportRecord, "payload"),
        (CaseDeviation, "payload"),
        (Feedback, "draft_text"),
        (Feedback, "comment"),
        (Feedback, "author_name"),
    ):
        rows = await session.scalars(
            select(model).where(model.case_id == case_id)
        )
        for row in rows:
            checked += int(
                check(
                    getattr(row, field),
                    entity=model.__tablename__,
                    entity_id=str(getattr(row, "id", "")),
                    field=field,
                    findings=findings,
                )
            )

    drafts = await session.scalars(
        select(Draft)
        .options(
            selectinload(Draft.versions),
            selectinload(Draft.verifications),
        )
        .where(Draft.case_id == case_id)
    )
    for draft in drafts:
        for version in draft.versions:
            checked += int(
                check(
                    version.text,
                    entity="draft_version",
                    entity_id=str(version.id),
                    field="text",
                    findings=findings,
                )
            )
            checked += int(
                check(
                    version.citations,
                    entity="draft_version",
                    entity_id=str(version.id),
                    field="citations",
                    findings=findings,
                )
            )
        for verification in draft.verifications:
            checked += int(
                check(
                    verification.issues,
                    entity="verification",
                    entity_id=str(verification.id),
                    field="issues",
                    findings=findings,
                )
            )

    if storage_dir is not None:
        checked += await _audit_stored_files(
            storage_dir=storage_dir,
            case_id=case_id,
            secret=secret,
            settings=settings,
            findings=findings,
        )

    return AuditReport(
        case_id=str(case_id),
        checked_fields=checked,
        findings=tuple(findings),
    )
