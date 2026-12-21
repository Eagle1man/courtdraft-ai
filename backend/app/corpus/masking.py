"""Обезличивание судебной практики перед включением в корпус.

Используется существующий детектор проекта, а не отдельная регулярка:
одна политика PII на весь продукт. Важное ограничение остаётся:
regex-детектор — первый фильтр, а не гарантия. Поэтому манифест всегда
предупреждает, что выборочная проверка человеком обязательна.
"""

from __future__ import annotations

import hashlib

from app.masking.text import TokenAllocator, mask_text

from .errors import CorpusError

MIN_SECRET_LENGTH = 16


def check_secret(secret: str) -> str:
    """Проверить секрет псевдонимизации, не сохраняя его."""
    value = secret.strip()
    if len(value) < MIN_SECRET_LENGTH:
        raise CorpusError(
            "секрет псевдонимизации не задан или короче "
            f"{MIN_SECRET_LENGTH} символов. Задайте переменную окружения "
            "CORPUS_PSEUDONYM_SECRET; в файл и в git она не попадает."
        )
    return value


def pseudonymize(
    text: str,
    *,
    secret: str,
    known_names: tuple[str, ...] = (),
) -> tuple[str, tuple[str, ...]]:
    """Заменить PII токенами и вернуть список использованных токенов.

    Детектор проекта сам проверяет остаточные совпадения и падает, если
    после замены что-то осталось. Здесь эта ошибка не подавляется.
    """
    allocator = TokenAllocator()
    result = mask_text(
        text,
        secret=secret,
        known_names=known_names,
        allocator=allocator,
        max_passes=3,
    )
    tokens = tuple(sorted({finding.token for finding in result.findings}))
    return result.text, tokens


def case_reference(case_number: str, *, secret: str) -> str:
    """Необратимый отпечаток номера дела для метаданных.

    Номер дела вместе с судом позволяет найти участников в открытых
    источниках, поэтому в корпус попадает только отпечаток.
    """
    value = case_number.strip()
    if not value:
        return ""
    digest = hashlib.sha256(f"{secret}|{value}".encode()).hexdigest()
    return digest[:20]
