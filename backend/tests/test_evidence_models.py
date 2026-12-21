from __future__ import annotations

import pytest

from app.evidence.models import EvidenceFragment


def _valid_fragment(**overrides: object) -> EvidenceFragment:
    data: dict[str, object] = {
        "fragment_id": "f1",
        "case_id": "c1",
        "evidence_id": "ev1",
        "modality": "text",
        "source_path": "evidence/doc.txt",
        "sha256": "abc123",
        "start_ms": None,
        "end_ms": None,
        "page_or_frame": None,
        "transcript": "",
        "ocr_text": "",
        "note": "",
        "meta": {},
    }
    data.update(overrides)
    return EvidenceFragment(**data)  # type: ignore[arg-type]


def test_empty_fragment_id_raises() -> None:
    fragment = _valid_fragment(fragment_id="   ")
    with pytest.raises(ValueError, match="fragment_id is required"):
        fragment.validate()


def test_empty_case_id_raises() -> None:
    fragment = _valid_fragment(case_id="")
    with pytest.raises(ValueError, match="case_id is required"):
        fragment.validate()


def test_empty_evidence_id_raises() -> None:
    fragment = _valid_fragment(evidence_id=" \t ")
    with pytest.raises(ValueError, match="evidence_id is required"):
        fragment.validate()


def test_invalid_modality_raises() -> None:
    fragment = _valid_fragment(modality="pdf")
    with pytest.raises(ValueError, match="invalid modality"):
        fragment.validate()


def test_audio_and_video_require_start_ms() -> None:
    audio = _valid_fragment(modality="audio", source_path="evidence/a.wav")
    with pytest.raises(ValueError, match="video/audio fragment requires start_ms"):
        audio.validate()

    video = _valid_fragment(modality="video", source_path="evidence/v.mp4")
    with pytest.raises(ValueError, match="video/audio fragment requires start_ms"):
        video.validate()


def test_time_bounds_validation() -> None:
    negative_start = _valid_fragment(modality="audio", start_ms=-1)
    with pytest.raises(ValueError, match="start_ms must be >= 0"):
        negative_start.validate()

    end_before_start = _valid_fragment(
        modality="video",
        start_ms=2000,
        end_ms=1000,
    )
    with pytest.raises(ValueError, match="end_ms must be >= start_ms"):
        end_before_start.validate()


def test_source_ref_text_default() -> None:
    fragment = _valid_fragment(
        modality="text",
        evidence_id="ev-text",
        source_path="docs/statement.txt",
    )
    assert fragment.source_ref() == "ev-text:docs/statement.txt"


def test_source_ref_photo_with_page() -> None:
    fragment = _valid_fragment(
        modality="photo",
        evidence_id="ev-photo",
        source_path="evidence/photo.jpg",
        page_or_frame=3,
    )
    ref = fragment.source_ref()
    assert ref == "ev-photo:evidence/photo.jpg#p=3"
    assert "#p=3" in ref


def test_source_ref_video_with_time_range() -> None:
    fragment = _valid_fragment(
        modality="video",
        evidence_id="ev-video",
        source_path="evidence/cam01.mp4",
        start_ms=1000,
        end_ms=3000,
    )
    assert fragment.source_ref() == "ev-video:evidence/cam01.mp4#t=1000-3000ms"


def test_to_payload_returns_expected_keys_and_validates() -> None:
    fragment = _valid_fragment(
        fragment_id="f-payload",
        case_id="case-1",
        evidence_id="ev1",
        modality="photo",
        source_path="evidence/p.jpg",
        sha256="deadbeef",
        page_or_frame=2,
        transcript="t",
        ocr_text="ocr",
        note="n",
        meta={"k": "v"},
    )

    payload = fragment.to_payload()

    assert payload == {
        "fragment_id": "f-payload",
        "case_id": "case-1",
        "evidence_id": "ev1",
        "modality": "photo",
        "source_path": "evidence/p.jpg",
        "sha256": "deadbeef",
        "start_ms": None,
        "end_ms": None,
        "page_or_frame": 2,
        "transcript": "t",
        "ocr_text": "ocr",
        "note": "n",
        "source_ref": "ev1:evidence/p.jpg#p=2",
        "meta": {"k": "v"},
    }

    invalid = _valid_fragment(case_id="")
    with pytest.raises(ValueError, match="case_id is required"):
        invalid.to_payload()
