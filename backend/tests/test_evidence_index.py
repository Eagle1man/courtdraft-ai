from __future__ import annotations

from pathlib import Path

import pytest

from app.evidence.index import EvidenceIndex
from app.evidence.models import EvidenceFragment


def test_evidence_fragment_requires_time_for_video() -> None:
    fragment = EvidenceFragment(
        fragment_id="f1",
        case_id="c1",
        evidence_id="ev1",
        modality="video",
        source_path="evidence/cam01.mp4",
        sha256="abc",
    )
    with pytest.raises(ValueError):
        fragment.validate()


def test_evidence_index_upsert_and_search(tmp_path: Path) -> None:
    index = EvidenceIndex(tmp_path / "evidence.json")
    f1 = EvidenceFragment(
        fragment_id="f1",
        case_id="c1",
        evidence_id="ev1",
        modality="video",
        source_path="evidence/cam01.mp4",
        sha256="abc",
        start_ms=1000,
        end_ms=3000,
        transcript="человек в куртке заходит в подъезд",
    )
    f2 = EvidenceFragment(
        fragment_id="f2",
        case_id="c1",
        evidence_id="ev2",
        modality="audio",
        source_path="evidence/interview.wav",
        sha256="def",
        start_ms=5000,
        end_ms=9000,
        transcript="разговор о договоре займа",
    )
    index.upsert([f1, f2], [[1.0, 0.0], [0.0, 1.0]])

    hits = index.search([0.9, 0.1], case_id="c1", top_k=1)
    assert len(hits) == 1
    assert hits[0].fragment["fragment_id"] == "f1"
    assert hits[0].fragment["source_ref"] == "ev1:evidence/cam01.mp4#t=1000-3000ms"
