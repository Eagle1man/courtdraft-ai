from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from app.evidence.models import EvidenceFragment


class EmbeddingProvider(Protocol):
    def embed_texts(self, texts: list[str]) -> list[list[float]]: ...


@dataclass(slots=True)
class EvidenceHit:
    fragment: dict[str, Any]
    score: float


class EvidenceIndex:
    """Small local evidence index (JSON) with cosine search.

    This is an MVP product module: source-bound fragments can be indexed and searched.
    It can be replaced by Qdrant-backed storage without changing fragment contract.
    """

    def __init__(self, path: Path) -> None:
        self.path = path

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"items": []}
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {"items": []}
        return data

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )

    def upsert(
        self,
        fragments: list[EvidenceFragment],
        vectors: list[list[float]],
    ) -> int:
        if len(fragments) != len(vectors):
            raise ValueError("fragments/vectors length mismatch")
        data = self._load()
        items = [it for it in data.get("items", []) if isinstance(it, dict)]
        by_id = {str(it.get("fragment_id")): it for it in items}
        for fragment, vector in zip(fragments, vectors, strict=True):
            payload = fragment.to_payload()
            by_id[fragment.fragment_id] = {"payload": payload, "vector": vector}
        data["items"] = list(by_id.values())
        self._save(data)
        return len(fragments)

    def search(
        self,
        query_vector: list[float],
        *,
        case_id: str,
        top_k: int = 5,
    ) -> list[EvidenceHit]:
        data = self._load()
        hits: list[EvidenceHit] = []
        qnorm = sum(x * x for x in query_vector) ** 0.5
        if qnorm == 0:
            return []
        for item in data.get("items", []):
            if not isinstance(item, dict):
                continue
            payload = item.get("payload")
            vector = item.get("vector")
            if not isinstance(payload, dict) or not isinstance(vector, list):
                continue
            if str(payload.get("case_id")) != case_id:
                continue
            vnorm = sum(float(x) * float(x) for x in vector) ** 0.5
            if vnorm == 0:
                continue
            dot = sum(float(a) * float(b) for a, b in zip(query_vector, vector, strict=False))
            score = dot / (qnorm * vnorm)
            hits.append(EvidenceHit(fragment=payload, score=score))
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:top_k]
