"""Файловое хранилище и оркестрация masking-прогонов."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import shutil
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.config import Settings
from app.schemas.masking import MaskingPolicyIn

from .documents import DocumentMaskResult, mask_document_bytes, text_to_docx
from .models import MaskingError, MaskingPolicy
from .text import TokenAllocator, mask_text


@dataclass(frozen=True, slots=True)
class StoredMaskingRun:
    run_id: str
    path: Path
    mime_type: str
    filename: str
    report: dict[str, Any]


def _safe_filename(filename: str) -> str:
    name = Path(filename or "document").name
    name = re.sub(r"[^\w.\-() ]+", "_", name, flags=re.UNICODE).strip(" ._")
    return name[:180] or "document"


class MaskingStore:
    """Прогоны и артефакты лежат отдельно от оригиналов дела."""

    def __init__(self, settings: Settings) -> None:
        self.root = Path(settings.storage_dir) / "masking"

    def case_dir(self, case_id: uuid.UUID | str) -> Path:
        path = self.root / str(case_id)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def save(
        self,
        case_id: uuid.UUID | str,
        *,
        target_type: str,
        target_id: uuid.UUID,
        result: DocumentMaskResult,
        policy: MaskingPolicy,
    ) -> StoredMaskingRun:
        run_id = uuid.uuid4().hex
        folder = self.case_dir(case_id) / run_id
        folder.mkdir(parents=True, exist_ok=False)
        filename = _safe_filename(result.filename)
        artifact = folder / filename
        artifact.write_bytes(result.data)
        report = {
            "run_id": run_id,
            "case_id": str(case_id),
            "target_type": target_type,
            "target_id": str(target_id),
            "status": "applied",
            "safe": result.safe,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "filename": filename,
            "mime_type": result.mime_type,
            "sha256": hashlib.sha256(result.data).hexdigest(),
            "policy": {
                "categories": sorted(policy.categories),
                "require_confirmation": policy.require_confirmation,
                "mask_known_names": policy.mask_known_names,
            },
            "findings": [item.as_dict() for item in result.findings],
            "masked_text": result.masked_text,
            "original_preserved": True,
        }
        (folder / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return StoredMaskingRun(run_id, artifact, result.mime_type, filename, report)

    def delete_run(self, case_id: uuid.UUID | str, run_id: str) -> bool:
        """Удалить прогон, если применение не состоялось."""

        if not re.fullmatch(r"[a-f0-9]{32}", run_id):
            return False
        folder = self.case_dir(case_id) / run_id
        if not folder.is_dir():
            return False
        shutil.rmtree(folder, ignore_errors=True)
        return True

    def load(self, case_id: uuid.UUID | str, run_id: str) -> StoredMaskingRun | None:
        if not re.fullmatch(r"[a-f0-9]{32}", run_id):
            return None
        folder = self.case_dir(case_id) / run_id
        report_path = folder / "report.json"
        if not report_path.is_file():
            return None
        try:
            report = json.loads(report_path.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        filename = _safe_filename(str(report.get("filename", "document")))
        artifact = folder / filename
        if not artifact.is_file():
            return None
        return StoredMaskingRun(
            run_id,
            artifact,
            str(report.get("mime_type", "application/octet-stream")),
            filename,
            report,
        )


class MaskingService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.store = MaskingStore(settings)
        self.secret = settings.secret_key or "change-me-in-production"

    @staticmethod
    def policy(payload: MaskingPolicyIn) -> MaskingPolicy:
        return MaskingPolicy(
            categories=frozenset(payload.categories),
            require_confirmation=payload.require_confirmation,
            mask_known_names=payload.mask_known_names,
        )

    def preview_document(
        self,
        filename: str,
        data: bytes,
        *,
        policy: MaskingPolicy,
        known_names: tuple[str, ...],
    ) -> DocumentMaskResult:
        return mask_document_bytes(
            filename,
            data,
            policy=policy,
            known_names=known_names,
            secret=self.secret,
        )

    def preview_draft(
        self,
        *,
        title: str,
        text: str,
        case_number: str,
        court: str,
        policy: MaskingPolicy,
        known_names: tuple[str, ...],
    ) -> DocumentMaskResult:
        allocator = TokenAllocator()

        def mask(value: str) -> Any:
            return mask_text(
                value,
                policy=policy,
                known_names=known_names,
                secret=self.secret,
                allocator=allocator,
            )

        masked_title = mask(title)
        masked_court = mask(court)
        masked_number = mask(f"Дело № {case_number}")
        masked_body = mask(text)
        findings = (
            masked_title.findings
            + masked_court.findings
            + masked_number.findings
            + masked_body.findings
        )
        if any(item.residual for item in (masked_title, masked_court, masked_number, masked_body)):
            raise MaskingError("После обезличивания проекта остались персональные данные")
        data = text_to_docx(
            masked_title.text,
            masked_body.text,
            case_number=masked_number.text,
            court=masked_court.text,
            disclaimer="Обезличенный проект документа. Требует проверки человеком.",
        )
        return DocumentMaskResult(
            data=data,
            filename="masked_document.docx",
            mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            masked_text="\n".join(
                [masked_court.text, masked_title.text, masked_number.text, masked_body.text]
            ),
            findings=findings,
        )

    def preview_token(
        self,
        case_id: uuid.UUID,
        *,
        target_type: str,
        target_id: uuid.UUID,
        policy: MaskingPolicy,
        finding_ids: list[str],
    ) -> str:
        """Связать apply с конкретным предпросмотром и политикой."""

        payload = json.dumps(
            {
                "case_id": str(case_id),
                "target_type": target_type,
                "target_id": str(target_id),
                "categories": sorted(policy.categories),
                "require_confirmation": True,
                "mask_known_names": policy.mask_known_names,
                "finding_ids": sorted(finding_ids),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return hmac.new(
            self.secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256
        ).hexdigest()

    def apply(
        self,
        case_id: uuid.UUID,
        *,
        target_type: str,
        target_id: uuid.UUID,
        result: DocumentMaskResult,
        policy: MaskingPolicy,
        approved_finding_ids: list[str],
        preview_token: str,
        confirmed: bool,
    ) -> StoredMaskingRun:
        if not result.safe:
            raise MaskingError("Предпросмотр не безопасен: применение запрещено")
        if not confirmed:
            raise MaskingError("Нужно подтверждение человека перед применением маски")
        expected = self.preview_token(
            case_id,
            target_type=target_type,
            target_id=target_id,
            policy=policy,
            finding_ids=[item.id for item in result.findings],
        )
        if not hmac.compare_digest(expected, preview_token):
            raise MaskingError(
                "Предпросмотр устарел или политика изменилась — повторите проверку"
            )
        required = {finding.id for finding in result.findings}
        approved = set(approved_finding_ids)
        if required - approved:
            raise MaskingError("Не все найденные персональные данные проверены человеком")
        return self.store.save(
            case_id,
            target_type=target_type,
            target_id=target_id,
            result=result,
            policy=policy,
        )
