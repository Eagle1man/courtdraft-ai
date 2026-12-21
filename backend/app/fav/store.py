"""Append-only JSONL-хранилище FAV.

Каждый тип сущности лежит в отдельном файле: один объект — одна строка JSON.
Файл только дополняется; удаления и перезаписи нет, чтобы не потерять разметку
и историю решений. Чтение всегда валидирует строки через контракты schema.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from app.fav.schema import EventLink, FactMention, ReviewEvent, UniqueEvent

ModelT = TypeVar("ModelT", bound=BaseModel)

_MENTIONS = "mentions.jsonl"
_EVENTS = "events.jsonl"
_LINKS = "links.jsonl"
_REVIEWS = "reviews.jsonl"


class FavStore:
    """Простое append-only хранилище для контрактов FAV."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._lock = threading.Lock()

    @property
    def root(self) -> Path:
        return self._root

    def append_mention(self, mention: FactMention) -> None:
        self._append(_MENTIONS, mention)

    def append_event(self, event: UniqueEvent) -> None:
        self._append(_EVENTS, event)

    def append_link(self, link: EventLink) -> None:
        self._append(_LINKS, link)

    def append_review(self, review: ReviewEvent) -> None:
        self._append(_REVIEWS, review)

    def mentions(self) -> list[FactMention]:
        return self._read(_MENTIONS, FactMention)

    def events(self) -> list[UniqueEvent]:
        return self._read(_EVENTS, UniqueEvent)

    def links(self) -> list[EventLink]:
        return self._read(_LINKS, EventLink)

    def reviews(self) -> list[ReviewEvent]:
        return self._read(_REVIEWS, ReviewEvent)

    def _path(self, name: str) -> Path:
        return self._root / name

    def _append(self, name: str, obj: BaseModel) -> None:
        payload = json.dumps(obj.model_dump(mode="json"), ensure_ascii=False)
        with self._lock:
            self._root.mkdir(parents=True, exist_ok=True)
            with self._path(name).open("a", encoding="utf-8") as handle:
                handle.write(payload)
                handle.write("\n")

    def _read(self, name: str, model: type[ModelT]) -> list[ModelT]:
        path = self._path(name)
        if not path.exists():
            return []

        items: list[ModelT] = []
        with self._lock, path.open("r", encoding="utf-8") as handle:
            for line_no, raw_line in enumerate(handle, start=1):
                line = raw_line.rstrip("\n\r")
                if not line:
                    continue
                try:
                    data = json.loads(line)
                except json.JSONDecodeError as exc:
                    msg = f"{path.name}: битая JSON-строка в строке {line_no}: {exc.msg}"
                    raise ValueError(msg) from exc
                try:
                    items.append(model.model_validate(data))
                except ValidationError as exc:
                    msg = f"{path.name}: невалидный объект в строке {line_no}: {exc}"
                    raise ValueError(msg) from exc
        return items
