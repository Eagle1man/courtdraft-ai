"""Автоматическое создание карточек дела из фактов доказательств.

Не зависит от конкретной LLM и не запускает OCR/ASR: только строит строгие
payload'ы карточек из уже извлечённого бандла EvidencePack и проставляет source_refs на
документ-страницу (document_id/или имя, категория, якорь чанка, цитата).

Чистый по смыслу и тестам: модуль строит только payload'ы CardCreate,
сохранение выполняет CardService через единый create().
"""

from __future__ import annotations

import hashlib
from typing import Any

from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.cards.schemas import CardCreate

# Категории EvidencePack -> тип карточки.
# Выбор намеренно консервативный: legal_position не поднимаем до
# "norm", потому что это позиция стороны/суда из материала, а не нормативный
# акт как таковой из источника. objections/protocol_findings/legal_position
# сохраняем как fact с точным значением в data.category.
_CATEGORY_TO_CARD_TYPE: dict[str, str] = {
    "claims": "claim",
    "evidence": "evidence",
    "established_facts": "fact",
    "protocol_findings": "fact",
    "objections": "fact",
    "legal_position": "fact",
}

# Категории, которые берутся в автосборку по умолчанию.
AUTOBUILD_CATEGORIES: frozenset[str] = frozenset(_CATEGORY_TO_CARD_TYPE)

# Ограничение длины цитаты в source_refs: она нужна для быстрой проверки,
# но не должна дублировать полный текст факта.
_MAX_QUOTE_LEN = 350


def _stable_id(case_id: str, item: EvidenceItem) -> str:
    """Детерминированный id карточки для защиты от дублей при повторном запуске."""
    raw = "|".join(
        [
            case_id,
            item.category,
            item.source_document,
            str(item.page or ""),
            item.chunk_anchor,
            item.text,
        ]
    )
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    return f"card_auto_{digest}"


def _title(item: EvidenceItem) -> str:
    text = " ".join(item.text.split()).strip()
    if len(text) <= 90:
        return text
    return text[:87].rstrip() + "..."


def _source_ref(item: EvidenceItem, document_ids: dict[str, str]) -> dict[str, Any]:
    ref: dict[str, Any] = {
        "document": item.source_document,
        "document_type": item.source_type,
        "category": item.category,
    }
    document_id = document_ids.get(item.source_document)
    if document_id:
        ref["document_id"] = document_id
    if item.page is not None:
        ref["page"] = item.page
    if item.chunk_anchor:
        ref["anchor"] = item.chunk_anchor
    quote = " ".join(item.text.split()).strip()
    if quote:
        ref["quote"] = quote[:_MAX_QUOTE_LEN]
    return ref


def _domain_for_pack(pack: EvidencePack) -> str:
    jurisdiction = (pack.jurisdiction or "").strip().lower()
    if jurisdiction in {"criminal", "civil"}:
        return jurisdiction
    # По умолчанию civil: консервативный выбор для неизвестного дела.
    return "civil"


def card_from_evidence_item(
    item: EvidenceItem,
    *,
    case_id: str,
    domain: str = "civil",
    document_ids: dict[str, str] | None = None,
) -> CardCreate | None:
    """Преобразовать элемент факта доказательства в payload карточки.

    Возвращает None для категорий, которые не входят в автосборку. Пустые
    элементы пропускаются: цель карточки — дать факт с привязкой, поэтому без
    источника или без текста карточка не создаётся (иначе появится «факт без доказательства»).
    """
    card_type = _CATEGORY_TO_CARD_TYPE.get(item.category)
    if card_type is None:
        return None

    source_document = (item.source_document or "").strip()
    text = (item.text or "").strip()
    if not source_document or not text:
        return None

    ids = document_ids or {}
    ref = _source_ref(item, ids)
    data: dict[str, Any] = {
        "category": item.category,
        "text": text,
        "source_document": source_document,
        "source_type": item.source_type,
        "auto_built": True,
    }
    if item.page is not None:
        data["page"] = item.page
    if item.chunk_anchor:
        data["anchor"] = item.chunk_anchor
    if item.amounts:
        data["amounts"] = list(item.amounts)

    return CardCreate(
        id=_stable_id(case_id, item),
        case_id=case_id,
        type=card_type,
        domain=domain,
        title=_title(item),
        priority="normal",
        data=data,
        source_refs=[ref],
        needs_check=[],
    )


def cards_from_evidence_pack(
    pack: EvidencePack,
    *,
    case_id: str,
    domain: str | None = None,
    document_ids: dict[str, str] | None = None,
    categories: frozenset[str] | None = None,
) -> list[CardCreate]:
    """Построить карточки из фактов пакета доказательств детерминированно.

    Порядок сохраняется как в пакете (важно для evidence_pack), дубликаты
    по стабильному id отбрасываются. Домен по умолчанию — civil, если явно
    не передан и в jurisdiction пакета не указано иное.
    """
    allowed = AUTOBUILD_CATEGORIES if categories is None else categories
    resolved_domain = domain or _domain_for_pack(pack)
    seen: set[str] = set()
    result: list[CardCreate] = []
    for item in pack.items:
        if item.category not in allowed:
            continue
        payload = card_from_evidence_item(
            item,
            case_id=case_id,
            domain=resolved_domain,
            document_ids=document_ids,
        )
        if payload is None or payload.id is None:
            continue
        if payload.id in seen:
            continue
        seen.add(payload.id)
        result.append(payload)
    return result
