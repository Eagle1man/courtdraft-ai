"""Навигация по дереву документа.

По умолчанию работает лексически и детерминированно. Если передан настоящий
``LLMProvider``, модель может переранжировать предложенные узлы, но только
среди тех, которые уже нашёл код. Модель не может придумать новый узел или
выдать цитату, которой нет в тексте.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence

from app.llm.base import LLMMessage, LLMProvider, LLMRequest, LLMRole

from .index import build_index
from .models import Document, NavStep, PageIndexHit, TreeNode

_TOKEN = re.compile(r"[а-яёa-z0-9]+(?:[.\-][а-яёa-z0-9]+)*", re.IGNORECASE)
_STOP = frozenset(
    {
        "и", "в", "во", "на", "по", "о", "об", "от", "до", "для", "с", "со",
        "к", "ко", "у", "же", "бы", "не", "ни", "что", "как", "это", "статья",
        "ст", "рф", "г", "года", "году", "суд", "дело",
    }
)
MAX_STEPS = 6

_NODE_SCHEMA: dict[str, object] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["node_ids"],
    "properties": {
        "node_ids": {
            "type": "array",
            "maxItems": 5,
            "items": {"type": "string", "minLength": 1},
        }
    },
}


def _tokens(query: str) -> tuple[str, ...]:
    return tuple(
        token for token in (item.lower() for item in _TOKEN.findall(query or ""))
        if len(token) > 1 and token not in _STOP
    )


def _score(node: TreeNode, tokens: Sequence[str]) -> float:
    title = node.title.lower()
    body = node.text[:5000].lower()
    score = 0.0
    for token in tokens:
        if token in title:
            score += 3.0
        if token in body:
            score += 1.0
    return score


def _all_nodes(
    index: dict[str, tuple[TreeNode, dict[str, TreeNode]]]
) -> list[TreeNode]:
    nodes: list[TreeNode] = []
    for _root, by_id in index.values():
        nodes.extend(node for node in by_id.values() if not node.children)
    return nodes


def _hits(nodes: Sequence[TreeNode], tokens: Sequence[str], top_k: int) -> list[PageIndexHit]:
    ranked = sorted(
        ((_score(node, tokens), node) for node in nodes if _score(node, tokens) > 0),
        key=lambda item: (-item[0], item[1].document_id, item[1].locator),
    )
    return [
        PageIndexHit(
            document_id=node.document_id,
            node_id=node.node_id,
            title=node.title,
            locator=node.locator,
            quote=node.quote,
            score=score,
        )
        for score, node in ranked[:top_k]
    ]


def search_sync(
    query: str,
    documents: Sequence[Document],
    *,
    top_k: int = 5,
) -> tuple[list[PageIndexHit], list[NavStep]]:
    """Детерминированный поиск без модели."""
    index = build_index(documents)
    tokens = _tokens(query)
    hits = _hits(_all_nodes(index), tokens, top_k)
    steps = [
        NavStep(
            query=query,
            candidates=tuple(hit.node_id for hit in hits),
            chosen=tuple(hit.node_id for hit in hits),
            source="lexical",
        )
    ]
    return hits, steps


async def search(
    query: str,
    documents: Sequence[Document],
    *,
    provider: LLMProvider | None = None,
    top_k: int = 5,
    max_steps: int = MAX_STEPS,
) -> tuple[list[PageIndexHit], list[NavStep]]:
    """Найти фрагменты с источником, при необходимости переранжировав моделью."""
    if max_steps < 1 or max_steps > MAX_STEPS:
        raise ValueError(f"лимит шагов должен быть 1…{MAX_STEPS}")
    index = build_index(documents)
    tokens = _tokens(query)
    nodes = _all_nodes(index)
    candidates = sorted(
        nodes,
        key=lambda node: (-_score(node, tokens), node.document_id, node.locator),
    )[:8]
    lexical = _hits(candidates, tokens, top_k)
    steps: list[NavStep] = []
    used = 1
    steps_append(steps, query, candidates, lexical, "lexical")

    if provider is None or getattr(provider, "is_mock", True):
        return lexical, steps

    request = LLMRequest(
        messages=[
            LLMMessage(
                role="system",
                content=(
                    "Выбери identifiers узлов, которые содержат ответ. "
                    "Можно выбрать только из предложенного списка. "
                    "Не придумывай новые идентификаторы."
                ),
            ),
            LLMMessage(
                role="user",
                content=json.dumps(
                    {
                        "query": query,
                        "nodes": [
                            {
                                "node_id": node.node_id,
                                "title": node.title,
                                "document_id": node.document_id,
                                "text": node.text[:700],
                            }
                            for node in candidates
                        ],
                    },
                    ensure_ascii=False,
                ),
            ),
        ],
        role=LLMRole.REASONING,
        temperature=0.0,
        max_tokens=300,
        reasoning=False,
        json_mode=True,
        json_schema=_NODE_SCHEMA,
    )
    used += 1
    if used > max_steps:
        return lexical, steps
    try:
        response = await provider.generate(request)
        payload = json.loads(response.text)
        ids = [str(value) for value in payload.get("node_ids", [])]
    except (ValueError, TypeError, AttributeError):
        steps_append(steps, query, candidates, lexical, "fallback")
        return lexical, steps

    allowed = {node.node_id: node for node in candidates}
    chosen = [allowed[identifier] for identifier in ids if identifier in allowed]
    if not chosen:
        steps_append(steps, query, candidates, lexical, "fallback")
        return lexical, steps

    steps.append(
        NavStep(
            query=query,
            candidates=tuple(node.node_id for node in candidates),
            chosen=tuple(node.node_id for node in chosen),
            source="llm",
        )
    )
    return _hits(chosen, tokens, top_k), steps


def steps_append(
    steps: list[NavStep],
    query: str,
    candidates: Sequence[TreeNode],
    chosen: Sequence[PageIndexHit],
    source: str,
) -> None:
    """Добавить шаг навигации в аудит."""
    steps.append(
        NavStep(
            query=query,
            candidates=tuple(node.node_id for node in candidates),
            chosen=tuple(hit.node_id for hit in chosen),
            source=source,
        )
    )
