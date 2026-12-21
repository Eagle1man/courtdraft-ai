from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.evidence.index import EvidenceIndex
from app.evidence.models import EvidenceFragment

router = APIRouter(prefix="/api/cases/{case_id}/evidence", tags=["evidence"])


class EvidenceFragmentIn(BaseModel):
    fragment_id: str
    evidence_id: str
    modality: str
    source_path: str
    sha256: str
    start_ms: int | None = None
    end_ms: int | None = None
    page_or_frame: int | None = None
    transcript: str = ""
    ocr_text: str = ""
    note: str = ""
    meta: dict[str, Any] = Field(default_factory=dict)
    vector: list[float] = Field(default_factory=list)


class EvidenceUpsertIn(BaseModel):
    items: list[EvidenceFragmentIn]


class EvidenceSearchIn(BaseModel):
    vector: list[float]
    top_k: int = 5


def _index(case_id: str) -> EvidenceIndex:
    return EvidenceIndex(Path("data/evidence") / f"{case_id}.json")


@router.post("/index")
def upsert_evidence(case_id: str, body: EvidenceUpsertIn) -> dict[str, Any]:
    fragments: list[EvidenceFragment] = []
    vectors: list[list[float]] = []
    for item in body.items:
        fragment = EvidenceFragment(
            fragment_id=item.fragment_id,
            case_id=case_id,
            evidence_id=item.evidence_id,
            modality=item.modality,  # type: ignore[arg-type]
            source_path=item.source_path,
            sha256=item.sha256,
            start_ms=item.start_ms,
            end_ms=item.end_ms,
            page_or_frame=item.page_or_frame,
            transcript=item.transcript,
            ocr_text=item.ocr_text,
            note=item.note,
            meta=item.meta,
        )
        try:
            fragment.validate()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not item.vector:
            raise HTTPException(status_code=400, detail="vector is required for each fragment")
        fragments.append(fragment)
        vectors.append(item.vector)
    count = _index(case_id).upsert(fragments, vectors)
    return {"case_id": case_id, "indexed": count}


@router.post("/search")
def search_evidence(case_id: str, body: EvidenceSearchIn) -> dict[str, Any]:
    if not body.vector:
        raise HTTPException(status_code=400, detail="vector is required")
    hits = _index(case_id).search(body.vector, case_id=case_id, top_k=body.top_k)
    return {
        "case_id": case_id,
        "items": [{"score": h.score, "fragment": h.fragment} for h in hits],
    }
