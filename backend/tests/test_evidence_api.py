from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes.evidence import router
from app.evidence.index import EvidenceIndex


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """Изолированный клиент: индекс пишется во временную директорию, а не в data/evidence."""
    app = FastAPI()
    app.include_router(router)

    def _index(case_id: str) -> EvidenceIndex:
        return EvidenceIndex(tmp_path / f"{case_id}.json")

    monkeypatch.setattr("app.api.routes.evidence._index", _index)
    return TestClient(app)


def _case_id() -> str:
    return f"test-{uuid.uuid4().hex}"


def _text_item(*, vector: list[float] | None = None) -> dict[str, object]:
    return {
        "fragment_id": "f-text-1",
        "evidence_id": "ev-1",
        "modality": "text",
        "source_path": "docs/claim.pdf",
        "sha256": "abc123",
        "transcript": "Текст фрагмента",
        "vector": [1.0, 0.0] if vector is None else vector,
    }


def test_index_valid_text_fragment_returns_indexed_count(client: TestClient) -> None:
    case_id = _case_id()
    response = client.post(
        f"/api/cases/{case_id}/evidence/index",
        json={"items": [_text_item()]},
    )

    assert response.status_code == 200
    assert response.json() == {"case_id": case_id, "indexed": 1}


def test_index_video_without_start_ms_returns_400(client: TestClient) -> None:
    case_id = _case_id()
    item = _text_item()
    item.update(
        {
            "fragment_id": "f-video-1",
            "modality": "video",
            "source_path": "evidence/cam01.mp4",
            "start_ms": None,
        }
    )

    response = client.post(
        f"/api/cases/{case_id}/evidence/index",
        json={"items": [item]},
    )

    assert response.status_code == 400
    assert "start_ms" in response.json()["detail"]


def test_index_empty_vector_returns_400(client: TestClient) -> None:
    case_id = _case_id()

    response = client.post(
        f"/api/cases/{case_id}/evidence/index",
        json={"items": [_text_item(vector=[])]},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "vector is required for each fragment"


def test_search_returns_fragment_with_timestamp_source_ref(client: TestClient) -> None:
    case_id = _case_id()
    index_response = client.post(
        f"/api/cases/{case_id}/evidence/index",
        json={
            "items": [
                {
                    "fragment_id": "f-video-1",
                    "evidence_id": "ev-cam-01",
                    "modality": "video",
                    "source_path": "evidence/cam01.mp4",
                    "sha256": "deadbeef",
                    "start_ms": 1000,
                    "end_ms": 3000,
                    "transcript": "фрагмент видео",
                    "vector": [1.0, 0.0],
                }
            ]
        },
    )
    assert index_response.status_code == 200

    response = client.post(
        f"/api/cases/{case_id}/evidence/search",
        json={"vector": [0.9, 0.1], "top_k": 5},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["case_id"] == case_id
    assert len(body["items"]) == 1
    hit = body["items"][0]
    assert hit["fragment"]["fragment_id"] == "f-video-1"
    assert (
        hit["fragment"]["source_ref"]
        == "ev-cam-01:evidence/cam01.mp4#t=1000-3000ms"
    )
    assert "#t=1000-3000ms" in hit["fragment"]["source_ref"]
