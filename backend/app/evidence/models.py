from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

EvidenceModality = Literal["text", "photo", "video", "audio"]


@dataclass(slots=True)
class EvidenceFragment:
    """A searchable evidence fragment with mandatory source binding."""

    fragment_id: str
    case_id: str
    evidence_id: str
    modality: EvidenceModality
    source_path: str
    sha256: str
    start_ms: int | None = None
    end_ms: int | None = None
    page_or_frame: int | None = None
    transcript: str = ""
    ocr_text: str = ""
    note: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> None:
        if not self.fragment_id.strip():
            raise ValueError("fragment_id is required")
        if not self.case_id.strip():
            raise ValueError("case_id is required")
        if not self.evidence_id.strip():
            raise ValueError("evidence_id is required")
        if self.modality not in {"text", "photo", "video", "audio"}:
            raise ValueError("invalid modality")
        if not self.source_path.strip():
            raise ValueError("source_path is required")
        if not self.sha256.strip():
            raise ValueError("sha256 is required")
        if self.start_ms is not None and self.start_ms < 0:
            raise ValueError("start_ms must be >= 0")
        if self.end_ms is not None and self.end_ms < 0:
            raise ValueError("end_ms must be >= 0")
        if (
            self.start_ms is not None
            and self.end_ms is not None
            and self.end_ms < self.start_ms
        ):
            raise ValueError("end_ms must be >= start_ms")
        if self.modality in {"video", "audio"} and self.start_ms is None:
            raise ValueError("video/audio fragment requires start_ms")

    def source_ref(self) -> str:
        base = f"{self.evidence_id}:{self.source_path}"
        if self.start_ms is not None:
            end = "" if self.end_ms is None else self.end_ms
            return f"{base}#t={self.start_ms}-{end}ms"
        if self.page_or_frame is not None:
            return f"{base}#p={self.page_or_frame}"
        return base

    def to_payload(self) -> dict[str, Any]:
        self.validate()
        return {
            "fragment_id": self.fragment_id,
            "case_id": self.case_id,
            "evidence_id": self.evidence_id,
            "modality": self.modality,
            "source_path": self.source_path,
            "sha256": self.sha256,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "page_or_frame": self.page_or_frame,
            "transcript": self.transcript,
            "ocr_text": self.ocr_text,
            "note": self.note,
            "source_ref": self.source_ref(),
            "meta": self.meta,
        }
