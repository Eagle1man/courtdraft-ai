"""Реестр версий документов для provenance-контроля.

Детерминированный in-memory модуль без БД и глобального состояния.
source_hash фиксирует исходный байтовый/текстовый источник как есть;
text_hash считается отдельно по нормализованному извлечённому тексту.
"""

from __future__ import annotations

import hashlib
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

NORMALIZATION_VERSION: Final[str] = "norm_v1"


def _utcnow() -> datetime:
    return datetime.now(UTC)


def normalize_text(text: str) -> str:
    """Нормализация текста для text_hash.

    Нормализация намеренно не применяется к source_hash: хэш источника должен
    отражать исходные данные без скрытых преобразований.
    """
    normalized = unicodedata.normalize("NFC", text)
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    # Убираем хвостовые пробелы/табуляцию в строках, сохраняя содержимое.
    normalized = "\n".join(line.rstrip(" \t") for line in normalized.split("\n"))
    return normalized.strip()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compute_source_hash(source: bytes | str) -> str:
    """Хэш источника. Для строк используется UTF-8 без нормализации."""
    raw = source if isinstance(source, bytes) else source.encode("utf-8")
    return sha256_hex(raw)


def compute_text_hash(text: str, *, normalization_version: str = NORMALIZATION_VERSION) -> str:
    """Хэш извлечённого текста после детерминированной нормализации."""
    if normalization_version != NORMALIZATION_VERSION:
        # Версия нормализации — часть контракта; неизвестная версия не должна
        # тихо выдавать несовместимый хэш.
        raise ValueError(f"Unsupported normalization_version: {normalization_version}")
    return sha256_hex(normalize_text(text).encode("utf-8"))


@dataclass(frozen=True, slots=True)
class DocumentVersion:
    document_id: str
    source_hash: str
    text_hash: str
    version: int
    parser_version: str
    ocr_version: str
    created_at: datetime
    normalization_version: str = NORMALIZATION_VERSION

    @property
    def fingerprint(self) -> str:
        """Детерминированный отпечаток версии для сравнения/трассировки."""
        payload = "|".join(
            [
                self.document_id,
                self.source_hash,
                self.text_hash,
                str(self.version),
                self.parser_version,
                self.ocr_version,
                self.normalization_version,
            ]
        )
        return sha256_hex(payload.encode("utf-8"))


class DocumentVersionRegistry:
    """In-memory реестр версий документов.

    Ключом идентичности документа является document_id. Версии монотонно
    растут в пределах одного реестра и не записываются во внешнее хранилище.
    """

    def __init__(self) -> None:
        self._versions: dict[str, list[DocumentVersion]] = {}

    @staticmethod
    def _normalize_document_id(document_id: str | uuid.UUID) -> str:
        if isinstance(document_id, uuid.UUID):
            return str(document_id)
        value = str(document_id).strip()
        if not value:
            raise ValueError("document_id must not be empty")
        return value

    @staticmethod
    def _normalize_optional_version(value: str | None) -> str:
        return (value or "").strip()

    def register(
        self,
        *,
        document_id: str | uuid.UUID,
        source_hash: str,
        text: str,
        parser_version: str = "",
        ocr_version: str = "",
        created_at: datetime | None = None,
        normalization_version: str = NORMALIZATION_VERSION,
    ) -> DocumentVersion:
        """Регистрирует версию документа или возвращает существующую.

        Одна и та же комбинация source_hash/text_hash/parser_version/ocr_version
        для того же document_id идемпотентно даёт ту же версию.
        Изменение текста (а значит text_hash) создаёт новую версию.
        """
        doc_id = self._normalize_document_id(document_id)
        src_hash = str(source_hash).strip().lower()
        if len(src_hash) != 64:
            raise ValueError("source_hash must be a sha256 hex digest")
        txt_hash = compute_text_hash(text, normalization_version=normalization_version)
        parser = self._normalize_optional_version(parser_version)
        ocr = self._normalize_optional_version(ocr_version)
        created = created_at or _utcnow()
        if created.tzinfo is None:
            # Делаем время однозначным для сравнения; naive трактуем как UTC.
            created = created.replace(tzinfo=UTC)

        existing = self._versions.get(doc_id, [])
        for item in existing:
            if (
                item.source_hash == src_hash
                and item.text_hash == txt_hash
                and item.parser_version == parser
                and item.ocr_version == ocr
                and item.normalization_version == normalization_version
            ):
                return item

        version = DocumentVersion(
            document_id=doc_id,
            source_hash=src_hash,
            text_hash=txt_hash,
            version=len(existing) + 1,
            parser_version=parser,
            ocr_version=ocr,
            created_at=created,
            normalization_version=normalization_version,
        )
        self._versions.setdefault(doc_id, []).append(version)
        return version

    def latest(self, document_id: str | uuid.UUID) -> DocumentVersion | None:
        doc_id = self._normalize_document_id(document_id)
        items = self._versions.get(doc_id)
        if not items:
            return None
        return items[-1]

    def resolve(self, document_id: str | uuid.UUID, version: int) -> DocumentVersion | None:
        """Возвращает конкретную версию документа или None."""
        doc_id = self._normalize_document_id(document_id)
        if version < 1:
            return None
        for item in self._versions.get(doc_id, []):
            if item.version == version:
                return item
        return None

    def is_stale(
        self,
        record: DocumentVersion,
        *,
        source_hash: str | None = None,
        text: str | None = None,
        text_hash: str | None = None,
        parser_version: str | None = None,
        ocr_version: str | None = None,
        latest: DocumentVersion | None = None,
    ) -> bool:
        """Проверяет, устарела ли версия относительно текущих данных/контекста.

        Версия stale, если изменилась идентичность источника, извлечённый текст
        или версия parser/ocr. Если передан latest и он отличается от record,
        record тоже считается устаревшей.
        """
        if latest is not None and latest.fingerprint != record.fingerprint:
            return True

        if source_hash is not None and record.source_hash != str(source_hash).strip().lower():
            return True

        if text_hash is not None:
            current_text_hash = str(text_hash).strip().lower()
        elif text is not None:
            current_text_hash = compute_text_hash(
                text,
                normalization_version=record.normalization_version,
            )
        else:
            current_text_hash = None
        if current_text_hash is not None and record.text_hash != current_text_hash:
            return True

        if parser_version is not None:
            current_parser = self._normalize_optional_version(parser_version)
            if record.parser_version != current_parser:
                return True
        if ocr_version is not None:
            current_ocr = self._normalize_optional_version(ocr_version)
            if record.ocr_version != current_ocr:
                return True

        # Если запись не является последней известной в собственном реестре,
        # она тоже устарела.
        known_latest = self.latest(record.document_id)
        return known_latest is not None and known_latest.version != record.version

    def versions(self, document_id: str | uuid.UUID) -> tuple[DocumentVersion, ...]:
        """Возвращает копию списка версий для document_id."""
        doc_id = self._normalize_document_id(document_id)
        return tuple(self._versions.get(doc_id, []))
