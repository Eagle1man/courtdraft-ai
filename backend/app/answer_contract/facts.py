"""Проекция пакета доказательств в факты с привязкой к источнику.

Не создаём второй реестр: `CaseRegistry` остаётся каноническим. Здесь
делается только проверяемая проекция для preflight-гейта.
"""

from __future__ import annotations

import hashlib
import re
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.validation.evidence import QuoteStatus, check_quote

_AMOUNT = re.compile(r"\d[\d\s]*(?:[.,]\d{1,2})?\s*(?:руб|₽)", re.IGNORECASE)
_DATE = re.compile(r"\b\d{1,2}[.]\d{1,2}[.]\d{4}\b")


class FactKind(StrEnum):
    AMOUNT = "amount"
    DATE = "date"
    PARTICIPANT = "participant"
    CLAIM = "claim"


class ExtractedFact(BaseModel):
    model_config = ConfigDict(frozen=True)

    fact_id: str
    kind: FactKind
    value: str
    citation: str
    source_document: str
    quote: str
    grounded: bool

    @property
    def assertion(self) -> str:
        return f"{self.kind.value}: {self.value}"


class ExtractedAnswerFacts(BaseModel):
    case_id: str
    facts: list[ExtractedFact] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)


def _fact_id(kind: FactKind, value: str, source: str, quote: str) -> str:
    payload = f"{kind.value}|{value}|{source}|{quote[:200]}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]


def _grounded(quote: str, source: str, documents: dict[str, str]) -> bool:
    text = documents.get(source, "")
    if not text:
        return False
    return check_quote(quote, text).status in (QuoteStatus.EXACT, QuoteStatus.NORMALIZED)


def _add_item_facts(
    target: list[ExtractedFact],
    item: EvidenceItem,
    documents: dict[str, str],
) -> None:
    quote = item.text.strip()
    grounded = _grounded(quote, item.source_document, documents)
    for pattern, kind in ((_AMOUNT, FactKind.AMOUNT), (_DATE, FactKind.DATE)):
        for match in pattern.finditer(quote):
            value = match.group(0).strip()
            target.append(
                ExtractedFact(
                    fact_id=_fact_id(kind, value, item.source_document, quote),
                    kind=kind,
                    value=value,
                    citation=item.citation,
                    source_document=item.source_document,
                    quote=quote,
                    grounded=grounded,
                )
            )


def from_pack(pack: EvidencePack, *, case_id: str) -> ExtractedAnswerFacts:
    """Собрать факты из элементов пакета, не придумывая новые значения."""
    facts: list[ExtractedFact] = []
    documents = dict(getattr(pack, "documents", None) or {})
    for item in getattr(pack, "items", None) or []:
        _add_item_facts(facts, item, documents)

    gaps: list[str] = []
    if not facts:
        gaps.append("в пакете нет фактов с цитатами")
    gaps.extend(str(item) for item in (getattr(pack, "gaps", None) or []) if item)
    return ExtractedAnswerFacts(case_id=case_id, facts=facts, gaps=gaps)
