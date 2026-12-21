"""Сервис карточек дела: жизненный цикл, очередь проверки и граф.

Сервис принимает готовую async-сессию. Коммит делает вызывающий слой
(`session_scope` в API), поэтому здесь только `flush` — так тесты и
приложение работают с одной транзакцией.

Два правила спецификации реализованы как исключения, а не как подсказки:

* `confirm` запрещён без `source_refs` и при непустом `needs_check`;
* `argument` нельзя подтвердить, пока источники (`supports`, `based_on`,
  `contradicts`) не в статусе `confirmed`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.evidence_pack import EvidencePack
from app.cards.autobuild import cards_from_evidence_pack
from app.cards.schemas import CardCreate, CardGraphOut, CardOut
from app.models.entities import CaseCard

#: Рёбра, которые делают карточку источником аргумента.
SUPPORT_RELS: frozenset[str] = frozenset({"supports", "based_on", "contradicts"})

#: Все допустимые отношения графа (раздел 2 спецификации).
LINK_RELS: frozenset[str] = frozenset(
    {"supports", "contradicts", "based_on", "produced_by", "blocks", "closes"}
)


class CardError(ValueError):
    """Базовая ошибка карточки. Наследники переводятся в HTTP-коды."""


class CardNotFoundError(CardError):
    """Карточка не найдена."""


class CardValidationError(CardError):
    """Некорректные данные действия или карточки."""


class CardBlockedError(CardError):
    """Действие нарушает железный блокер и запрещено."""


def _now() -> datetime:
    return datetime.now(UTC)


def _history_entry(who: str, what: str) -> dict[str, Any]:
    return {"ts": _now().isoformat(), "who": who, "what": what}


def _queue_key(card: CaseCard) -> tuple[int, int, float]:
    """Порядок очереди: needs_check, затем blocker, затем дата создания."""
    created = card.created.timestamp() if card.created is not None else 0.0
    return (0 if card.needs_check else 1, 0 if card.priority == "blocker" else 1, created)


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _mapping(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CardValidationError(f"Поле {field} должно быть объектом")
    return {str(key): item for key, item in value.items()}


def _dict_list(value: Any, field: str) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise CardValidationError(f"Поле {field} должно быть массивом объектов")
    result: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            raise CardValidationError(f"Поле {field} должно быть массивом объектов")
        result.append({str(key): entry for key, entry in item.items()})
    return result


def _str_list(value: Any, field: str) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        raise CardValidationError(f"Поле {field} должно быть массивом строк")
    result: list[str] = []
    for item in value:
        text = _text(item)
        if text:
            result.append(text)
    return result


class CardService:
    """Операции над карточками дела."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, payload: CardCreate, *, who: str = "pipeline") -> CaseCard:
        """Создать карточку в статусе `draft` с версией 1."""
        card_id = (payload.id or "").strip() or f"card_{uuid.uuid4().hex[:12]}"
        if await self.get(card_id) is not None:
            raise CardValidationError(f"Карточка с id {card_id} уже существует")

        now = _now()
        card = CaseCard(
            id=card_id,
            case_id=payload.case_id,
            type=payload.type,
            domain=payload.domain,
            title=payload.title.strip(),
            status="draft",
            priority=payload.priority,
            data=payload.data,
            links=payload.links,
            source_refs=payload.source_refs,
            needs_check=payload.needs_check,
            confidence=payload.confidence,
            version=1,
            history=[_history_entry(who, "создана")],
            created=now,
            updated=now,
        )
        self._session.add(card)
        await self._session.flush()
        return card

    async def get(self, card_id: str) -> CaseCard | None:
        return await self._session.get(CaseCard, card_id)

    async def list(
        self,
        *,
        case_id: str | None = None,
        type: str | None = None,
        status: str | None = None,
    ) -> list[CaseCard]:
        """Список карточек в порядке очереди проверки.

        Сортировка выполняется в Python: `needs_check` — JSON-массив, и
        проверка его непустоты различается в SQLite и PostgreSQL. Объём
        очереди одного дела невелик, поэтому переносимость важнее
        экономии одного прохода.
        """
        stmt = select(CaseCard)
        if case_id is not None:
            stmt = stmt.where(CaseCard.case_id == case_id)
        if type is not None:
            stmt = stmt.where(CaseCard.type == type)
        if status is not None:
            stmt = stmt.where(CaseCard.status == status)
        stmt = stmt.order_by(CaseCard.created.asc(), CaseCard.id.asc())
        rows = list((await self._session.execute(stmt)).scalars().all())
        return sorted(rows, key=_queue_key)

    async def act(
        self,
        card_id: str,
        action: str,
        *,
        payload: dict[str, Any] | None = None,
        who: str = "lawyer",
    ) -> CaseCard:
        """Выполнить действие адвоката и вернуть обновлённую карточку."""
        card = await self.get(card_id)
        if card is None:
            raise CardNotFoundError(f"Карточка {card_id} не найдена")

        body = payload or {}
        if action == "confirm":
            await self._confirm(card, who)
        elif action == "edit":
            self._edit(card, body, who)
        elif action == "reject":
            self._reject(card, body, who)
        elif action == "link":
            self._link(card, body, who)
        elif action == "flag":
            self._flag(card, body, who)
        else:
            raise CardValidationError(f"Неизвестное действие: {action}")

        await self._session.flush()
        return card

    # ── Действия ─────────────────────────────────────────────────────

    async def _confirm(self, card: CaseCard, who: str) -> None:
        if not card.source_refs:
            raise CardBlockedError(
                "Карточку нельзя подтвердить: нет ссылок на источники "
                "(source_refs). Добавьте источник или оставьте карточку "
                "в статусе draft/review."
            )
        if card.needs_check:
            pending = "; ".join(card.needs_check)
            raise CardBlockedError(
                "Карточку нельзя подтвердить: остались непроверенные пункты: "
                f"{pending}."
            )
        if card.type == "argument":
            await self._check_argument_sources(card)

        card.status = "confirmed"
        self._touch(card, "подтверждена адвокатом", who)

    async def _check_argument_sources(self, card: CaseCard) -> None:
        source_links = [
            link
            for link in card.links
            if _text(link.get("rel")) in SUPPORT_RELS
        ]
        if not source_links:
            raise CardBlockedError(
                "Аргумент нельзя подтвердить: нет карточек-источников "
                "со связью supports/based_on/contradicts."
            )

        unconfirmed: list[str] = []
        for link in source_links:
            target_id = _text(link.get("to"))
            target = await self.get(target_id) if target_id else None
            if target is None:
                unconfirmed.append(f"{target_id or '?'} (не найдена)")
            elif target.status != "confirmed":
                unconfirmed.append(f"{target.id} ({target.status})")
        if unconfirmed:
            raise CardBlockedError(
                "Аргумент нельзя подтвердить: источники не подтверждены: "
                + "; ".join(unconfirmed)
                + "."
            )

    def _edit(self, card: CaseCard, body: dict[str, Any], who: str) -> None:
        if "title" in body:
            card.title = _text(body["title"])
        if "data" in body:
            card.data = _mapping(body["data"], "data")
        if "links" in body:
            card.links = _dict_list(body["links"], "links")
        if "source_refs" in body:
            card.source_refs = _dict_list(body["source_refs"], "source_refs")
        if "needs_check" in body:
            card.needs_check = _str_list(body["needs_check"], "needs_check")
        self._touch(card, f"изменена адвокатом (версия {card.version + 1})", who)

    def _reject(self, card: CaseCard, body: dict[str, Any], who: str) -> None:
        reason = _text(body.get("reason")) or _text(body.get("comment"))
        if not reason:
            raise CardValidationError("Отклонение требует причины (payload.reason)")
        card.status = "rejected"
        self._touch(card, f"отклонена: {reason}", who)

    def _link(self, card: CaseCard, body: dict[str, Any], who: str) -> None:
        to = _text(body.get("to"))
        rel = _text(body.get("rel"))
        if not to or not rel:
            raise CardValidationError("Связь требует полей to и rel")
        if rel not in LINK_RELS:
            raise CardValidationError(f"Неизвестное отношение связи: {rel}")
        duplicate = any(
            _text(link.get("to")) == to and _text(link.get("rel")) == rel
            for link in card.links
        )
        if not duplicate:
            card.links = [*card.links, {"to": to, "rel": rel}]
        card.status = "linked"
        self._touch(card, f"добавлена связь {rel} -> {to}", who)

    def _flag(self, card: CaseCard, body: dict[str, Any], who: str) -> None:
        raw = body.get("needs_check", body.get("reason", body.get("text")))
        texts = _str_list(raw, "needs_check") if raw is not None else []
        if not texts:
            raise CardValidationError("Пометка проверки требует текста (payload.reason)")
        for text in texts:
            if text not in card.needs_check:
                card.needs_check = [*card.needs_check, text]
        card.status = "review"
        self._touch(card, "помечена на проверку: " + "; ".join(texts), who)

    def _touch(self, card: CaseCard, what: str, who: str) -> None:
        """Зафиксировать действие: версия, время и запись в history."""
        card.version += 1
        card.updated = _now()
        card.history = [*card.history, _history_entry(who, what)]

    # ── Граф ─────────────────────────────────────────────────────────


    async def autobuild_from_pack(
        self,
        *,
        case_id: str,
        pack: EvidencePack,
        document_ids: dict[str, str] | None = None,
    ) -> list[CaseCard]:  # type: ignore[valid-type]
        """Автоматически создать карточки фактов из пакета доказательств.

        Не вызывает LLM и не запускает OCR/ASR: только читает EvidencePack.
        Повторный вызов безопасен по уникальному id факта, поэтому повторный
        запуск не создаёт дубликаты.
        """
        payloads = cards_from_evidence_pack(
            pack,
            case_id=case_id,
            document_ids=document_ids,
        )
        created: list[CaseCard] = []
        for payload in payloads:
            if payload.id and await self.get(payload.id) is not None:
                continue
            created.append(await self.create(payload, who="autobuild"))
        return created
    async def graph(self, card_id: str) -> CardGraphOut:
        """Карточка и её соседи: исходящие и входящие рёбра."""
        card = await self.get(card_id)
        if card is None:
            raise CardNotFoundError(f"Карточка {card_id} не найдена")

        edges: list[dict[str, str]] = []
        outgoing: list[CardOut] = []
        for link in card.links:
            to = _text(link.get("to"))
            if not to:
                continue
            edges.append({"from": card.id, "to": to, "rel": _text(link.get("rel"))})
            target = await self.get(to)
            if target is not None:
                outgoing.append(CardOut.model_validate(target))

        incoming: list[CardOut] = []
        # Рёбра адресуются строковым id карточки, а не парой (case, id):
        # входящую связь ищем по всей таблице, иначе связь из соседнего
        # дела потерялась бы в окрестности.
        stmt = select(CaseCard)
        neighbours = list((await self._session.execute(stmt)).scalars().all())
        for other in neighbours:
            if other.id == card.id:
                continue
            for link in other.links:
                if _text(link.get("to")) != card.id:
                    continue
                incoming.append(CardOut.model_validate(other))
                edges.append(
                    {"from": other.id, "to": card.id, "rel": _text(link.get("rel"))}
                )
                break

        return CardGraphOut(
            card=CardOut.model_validate(card),
            outgoing=outgoing,
            incoming=incoming,
            edges=edges,
        )
