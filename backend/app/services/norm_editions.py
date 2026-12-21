"""Реестр подтверждённых редакций норм.

Модуль решает узкую задачу: хранить и выдавать подтверждение редакции нормы
только тогда, когда запись явно отмечена как подтверждённая и содержит
источник. По умолчанию подтверждений нет: пустой реестр или отсутствие
подходящей записи означает ``None`` (fail-closed).

Реестр — данные, а не юридическое заключение. Подтверждение относится только
к конкретной записи, которую человек проверил по указанному источнику.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

DEFAULT_REGISTRY_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "law_editions" / "registry.json"
)


class NormEditionSource(BaseModel):
    """Источник, по которому человек подтвердил редакцию."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1)
    url_or_id: str = Field(min_length=1)


class NormEditionRecord(BaseModel):
    """Одна запись о редакции нормы в локальном реестре."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    code: str = Field(min_length=1)
    article: str = Field(min_length=1)
    edition_label: str = Field(min_length=1)
    effective_from: date
    effective_to: date | None = None
    source: NormEditionSource
    confirmed: bool
    confirmed_at: datetime | None = None

    @model_validator(mode="after")
    def _validate_record(self) -> NormEditionRecord:
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError("effective_to must not be earlier than effective_from")
        if self.confirmed and self.confirmed_at is None:
            raise ValueError("confirmed_at is required when confirmed is true")
        return self

    def matches(self, *, code: str, article: str, on_date: date) -> bool:
        """Проверяет, относится ли запись к норме и дате действия."""

        if _normalize_code(self.code) != _normalize_code(code):
            return False
        if _normalize_article(self.article) != _normalize_article(article):
            return False
        if on_date < self.effective_from:
            return False
        return not (self.effective_to is not None and on_date > self.effective_to)


class NormEditionRegistry(BaseModel):
    """Контейнер реестра редакций."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    entries: list[NormEditionRecord] = Field(default_factory=list)


def _normalize_code(value: str) -> str:
    return " ".join(value.strip().upper().split())


def _normalize_article(value: str) -> str:
    return " ".join(value.strip().split())


def _registry_path(path: str | Path | None = None) -> Path:
    return Path(path) if path is not None else DEFAULT_REGISTRY_PATH


@lru_cache(maxsize=8)
def _load_registry_cached(path_text: str, mtime_ns: int, size: int) -> NormEditionRegistry:
    # Размер и mtime входят в ключ: после атомарной замены файла кэш
    # перечитывается, а повторные проверки не парсят реестр заново.
    del mtime_ns, size
    raw = json.loads(Path(path_text).read_text(encoding="utf-8"))
    return NormEditionRegistry.model_validate(raw)


def load_registry(path: str | Path | None = None) -> NormEditionRegistry:
    """Загружает и валидирует реестр редакций.

    Битые данные вызывают исключение валидации/парсинга, а не тихо
    пропускаются: неверное подтверждение опаснее отсутствующего.
    """

    registry_path = _registry_path(path)
    resolved = registry_path.resolve()
    stat = resolved.stat()
    return _load_registry_cached(str(resolved), stat.st_mtime_ns, stat.st_size)


def validate_registry(path: str | Path | None = None) -> NormEditionRegistry:
    """Загружает и валидирует реестр; битые данные дают ошибку валидации."""
    return load_registry(path)


def reload_registry(path: str | Path | None = None) -> NormEditionRegistry:
    """Перечитывает реестр с диска."""
    return load_registry(path)


def dump_registry(registry: NormEditionRegistry) -> str:
    """Сериализует реестр детерминированно (JSON UTF-8, indent=2, newline в конце)."""
    payload = registry.model_dump(mode="json")
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def save_registry(registry: NormEditionRegistry, path: str | Path | None = None) -> Path:
    """Атомарно сохраняет реестр (tmp + replace) в UTF-8 с ``\\n``."""
    registry_path = _registry_path(path)
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    content = dump_registry(registry)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(registry_path.parent),
        prefix=registry_path.name + ".",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        tmp_path.replace(registry_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return registry_path


def _is_duplicate(existing: NormEditionRecord, new: NormEditionRecord) -> bool:
    return (
        _normalize_code(existing.code) == _normalize_code(new.code)
        and _normalize_article(existing.article) == _normalize_article(new.article)
        and existing.effective_from == new.effective_from
    )


def register_edition(
    record: NormEditionRecord,
    *,
    registry_path: str | Path | None = None,
    registry: NormEditionRegistry | None = None,
    save: bool = True,
) -> NormEditionRegistry:
    """Добавляет подтверждённую запись в реестр.

    Отказывает, если запись не подтверждена, неполна или дублирует существующую
    запись по (code, article, effective_from). При ``save=True`` запись в файл
    выполняется атомарно (tmp + replace).
    """
    if not record.confirmed:
        raise ValueError(
            "record is not confirmed: only human-confirmed entries can be registered"
        )
    if record.confirmed_at is None:
        raise ValueError("confirmed_at is required for a confirmed record")
    if not record.source.name.strip() or not record.source.url_or_id.strip():
        raise ValueError("source.name and source.url_or_id must not be empty")

    active = registry if registry is not None else load_registry(registry_path)
    for existing in active.entries:
        if _is_duplicate(existing, record):
            raise ValueError(
                "duplicate norm edition record for "
                f"code={record.code!r} article={record.article!r} "
                f"effective_from={record.effective_from.isoformat()!r}"
            )

    updated = NormEditionRegistry.model_validate(
        {
            "schema_version": active.schema_version,
            "entries": [*active.entries, record.model_dump(mode="json")],
        }
    )
    if save:
        save_registry(updated, registry_path)
    return updated


def append_record(
    record: NormEditionRecord,
    *,
    registry_path: str | Path | None = None,
    registry: NormEditionRegistry | None = None,
    save: bool = True,
) -> NormEditionRegistry:
    """Алиас для :func:`register_edition` (явное имя для admin-сценария)."""
    return register_edition(
        record,
        registry_path=registry_path,
        registry=registry,
        save=save,
    )


def lookup(
    code: str,
    article: str,
    on_date: date,
    *,
    registry: NormEditionRegistry | None = None,
    registry_path: str | Path | None = None,
) -> NormEditionRecord | None:
    """Возвращает подтверждённую запись редакции или ``None``.

    ``None`` означает, что подтверждённой редакции в реестре нет. Функция не
    подтверждает редакцию по умолчанию и не угадывает источник.
    """

    active_registry = registry if registry is not None else load_registry(registry_path)
    matches = [
        entry
        for entry in active_registry.entries
        if entry.confirmed and entry.matches(code=code, article=article, on_date=on_date)
    ]
    if not matches:
        return None
    if len(matches) > 1:
        # Две подтверждённые записи для одной даты делают статус неоднозначным.
        # Возвращать произвольную запись нельзя: это скрытая ошибка данных.
        raise ValueError(
            "multiple confirmed norm edition records match "
            f"code={code!r} article={article!r} on_date={on_date.isoformat()!r}"
        )
    return matches[0]
