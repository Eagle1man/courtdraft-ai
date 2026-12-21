"""Дедупликация корпуса.

Дубликаты в выгрузке — норма: одна статья может прийти и из кодекса, и
из тематической подборки. Но склеивать записи по одному лишь тексту
нельзя: одна и та же статья в разных редакциях имеет разный текст и
разные даты действия, и обе редакции нужны.

Поэтому ключ нормы — кодекс, статья, границы редакции и отпечаток
текста. Расхождение текста при одинаковых границах — конфликт
выгрузки, а не дубликат.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Iterable

from .errors import CorpusError
from .models import Duplicate, NormRecord, PracticeRecord

_WHITESPACE = re.compile(r"\s+")


def content_key(text: str) -> str:
    """Отпечаток текста, устойчивый к форматированию.

    Регистр и «ё» приводятся к одному виду только для сравнения: сам
    текст в корпус попадает без изменений. Иначе «Ёлка» и «Елка» стали
    бы разными документами, а перенос строки — новым решением суда.
    """
    normalized = unicodedata.normalize("NFKC", text).replace("ё", "е").replace("Ё", "Е")
    normalized = _WHITESPACE.sub(" ", normalized).strip().lower()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def dedupe_norms(
    records: Iterable[NormRecord],
) -> tuple[list[NormRecord], list[Duplicate]]:
    """Убрать повторы статей, сохранив разные редакции."""
    kept: list[NormRecord] = []
    duplicates: list[Duplicate] = []
    seen: dict[tuple[str, str, str, str, str], NormRecord] = {}
    by_identity: dict[tuple[str, str, str, str], NormRecord] = {}

    for record in records:
        fingerprint = (*record.identity, content_key(record.text))
        previous = seen.get(fingerprint)
        if previous is not None:
            duplicates.append(
                Duplicate(
                    kind="law",
                    kept_source=previous.provenance.source_name,
                    kept_locator=previous.provenance.locator,
                    dropped_source=record.provenance.source_name,
                    dropped_locator=record.provenance.locator,
                    reason="тот же текст той же редакции",
                )
            )
            continue

        same_edition = by_identity.get(record.identity)
        if same_edition is not None:
            raise CorpusError(
                f"{record.code} ст. {record.article}: две разные версии текста "
                f"с одинаковыми датами действия ({record.identity[2] or '—'} … "
                f"{record.identity[3] or '—'}). Источники: "
                f"{same_edition.provenance.source_name} "
                f"{same_edition.provenance.locator} и "
                f"{record.provenance.source_name} {record.provenance.locator}. "
                "Выгрузку нужно сверить: выбирать текст наугад нельзя."
            )

        seen[fingerprint] = record
        by_identity[record.identity] = record
        kept.append(record)

    return kept, duplicates


def dedupe_practice(
    records: Iterable[PracticeRecord],
) -> tuple[list[PracticeRecord], list[Duplicate]]:
    """Убрать повторно выгруженные судебные акты."""
    kept: list[PracticeRecord] = []
    duplicates: list[Duplicate] = []
    seen: dict[str, PracticeRecord] = {}

    for record in records:
        fingerprint = content_key(record.text)
        previous = seen.get(fingerprint)
        if previous is not None:
            duplicates.append(
                Duplicate(
                    kind="practice",
                    kept_source=previous.provenance.source_name,
                    kept_locator=previous.provenance.locator,
                    dropped_source=record.provenance.source_name,
                    dropped_locator=record.provenance.locator,
                    reason="тот же текст судебного акта",
                )
            )
            continue
        seen[fingerprint] = record
        kept.append(record)

    return kept, duplicates
