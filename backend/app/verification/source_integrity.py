"""Проверки целостности источника и подтверждённости утверждения.

Модуль разделяет две независимые проверки (ТЗ §9, §11.2):
- Source Integrity: ссылка ведёт на реальный источник и цитата совпадает.
- Claim Support: у утверждения есть подтверждающий источник.

Проверка выполняется только по переданному словарю источников. Никаких
внешних запросов, догадок или выдуманных цитат.
"""

from __future__ import annotations

import ntpath
import re
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any

__all__ = [
    "ClaimSupportResult",
    "ClaimSupportStatus",
    "SourceIntegrityResult",
    "SourceIntegrityStatus",
    "SourceRef",
    "check_claim_support",
    "check_source_integrity",
    "evaluate_claims",
]

# Нормализация кавычек: все распространённые варианты приводим к ".
_QUOTE_CHARS = str.maketrans(
    {
        "\u00ab": '"',  # «
        "\u00bb": '"',  # »
        "\u201e": '"',  # „
        "\u201c": '"',  # “
        "\u201d": '"',  # ”
        "\u201f": '"',  # ‟
        "\u2039": '"',  # ‹
        "\u203a": '"',  # ›
        "'": '"',
        "\u2019": '"',  # ’
        "\u201a": '"',  # ‚
        "\u2018": '"',  # ‘
        "\u201b": '"',  # ‛
        "\u02bc": '"',  # ʼ
        "`": '"',
        "\u00b4": '"',  # ´
    }
)

_WS_RE = re.compile(r"\s+")


class SourceIntegrityStatus(StrEnum):
    """Статус проверки целостности ссылки на источник."""

    VALID = "VALID"
    DOCUMENT_NOT_FOUND = "DOCUMENT_NOT_FOUND"
    QUOTE_NOT_FOUND = "QUOTE_NOT_FOUND"
    EMPTY_QUOTE = "EMPTY_QUOTE"


class ClaimSupportStatus(StrEnum):
    """Статус подтверждённости утверждения источниками."""

    SUPPORTED = "SUPPORTED"
    UNSUPPORTED = "UNSUPPORTED"
    CONTRADICTED = "CONTRADICTED"
    UNVERIFIABLE = "UNVERIFIABLE"


@dataclass(frozen=True, slots=True)
class SourceRef:
    """Ссылка на фрагмент источника."""

    document: str
    quote: str
    page: int | None = None


@dataclass(frozen=True, slots=True)
class SourceIntegrityResult:
    """Результат проверки целостности ссылки на источник."""

    status: SourceIntegrityStatus
    document: str
    quote: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        """Сериализовать результат в обычный словарь."""
        data = asdict(self)
        data["status"] = self.status.value
        return data


@dataclass(frozen=True, slots=True)
class ClaimSupportResult:
    """Результат проверки подтверждённости утверждения."""

    claim: str
    status: ClaimSupportStatus
    supporting_documents: list[str]
    reason: str

    def to_dict(self) -> dict[str, Any]:
        """Сериализовать результат в обычный словарь."""
        data = asdict(self)
        data["status"] = self.status.value
        return data


def _normalize_text(value: str) -> str:
    """Нормализовать текст для сравнения цитат.

    Нормализация намеренно консервативна: схлопываем пробелы, приводим
    регистр, унифицируем «ё/е» и кавычки. Это убирает косметические
    расхождения, но не даёт «угадывать» смысл или пропущенные слова.
    """
    normalized = value.translate(_QUOTE_CHARS).casefold().replace("ё", "е")
    normalized = _WS_RE.sub(" ", normalized).strip()
    return normalized


def _basename(name: str) -> str:
    """Вернуть имя файла без пути, устойчиво к Windows/Unix-разделителям."""
    base = ntpath.basename(name.replace("/", "\\"))
    return base.strip()


def _find_document(name: str, sources: dict[str, str]) -> tuple[str, str] | None:
    """Найти документ по basename без учёта регистра.

    Возвращает пару (ключ_в_словаре, текст) или None.
    """
    target = _basename(name).casefold()
    if not target:
        return None
    for key, text in sources.items():
        if _basename(key).casefold() == target:
            return key, text
    return None


def check_source_integrity(
    ref: SourceRef, sources: dict[str, str]
) -> SourceIntegrityResult:
    """Проверить, что ссылка указывает на реальный источник и цитата совпадает.

    Проверка не использует внешние данные: только ``sources``.
    """
    document_name = ref.document.strip()
    found = _find_document(document_name, sources)
    if found is None:
        return SourceIntegrityResult(
            status=SourceIntegrityStatus.DOCUMENT_NOT_FOUND,
            document=document_name,
            quote=ref.quote,
            reason=f"Документ не найден в источниках: {document_name or '<пусто>'}",
        )

    source_key, source_text = found
    if not ref.quote.strip():
        return SourceIntegrityResult(
            status=SourceIntegrityStatus.EMPTY_QUOTE,
            document=source_key,
            quote=ref.quote,
            reason="Цитата пуста",
        )

    normalized_quote = _normalize_text(ref.quote)
    normalized_source = _normalize_text(source_text)
    if normalized_quote in normalized_source:
        return SourceIntegrityResult(
            status=SourceIntegrityStatus.VALID,
            document=source_key,
            quote=ref.quote,
            reason="Цитата подтверждена в источнике",
        )

    return SourceIntegrityResult(
        status=SourceIntegrityStatus.QUOTE_NOT_FOUND,
        document=source_key,
        quote=ref.quote,
        reason="Цитата не найдена в тексте документа",
    )


def check_claim_support(
    claim: str,
    refs: list[SourceRef],
    sources: dict[str, str],
    *,
    contradicted_by: list[str] | None = None,
) -> ClaimSupportResult:
    """Проверить, подтверждено ли утверждение валидными источниками.

    ``contradicted_by`` содержит внешне установленные противоречащие источники
    для этого утверждения. Сам факт противоречия не выводится из текста,
    чтобы не придумывать смысловой анализ.
    """
    claim_text = claim.strip()
    if not claim_text:
        return ClaimSupportResult(
            claim=claim,
            status=ClaimSupportStatus.UNVERIFIABLE,
            supporting_documents=[],
            reason="Утверждение пустое",
        )

    contradictions = [item for item in (contradicted_by or []) if item.strip()]
    if contradictions:
        return ClaimSupportResult(
            claim=claim,
            status=ClaimSupportStatus.CONTRADICTED,
            supporting_documents=[],
            reason="Утверждение противоречит указанным источникам",
        )

    supporting_documents: list[str] = []
    seen: set[str] = set()
    for ref in refs:
        integrity = check_source_integrity(ref, sources)
        if integrity.status is not SourceIntegrityStatus.VALID:
            continue
        doc_name = integrity.document
        marker = doc_name.casefold()
        if marker in seen:
            continue
        seen.add(marker)
        supporting_documents.append(doc_name)

    if supporting_documents:
        return ClaimSupportResult(
            claim=claim,
            status=ClaimSupportStatus.SUPPORTED,
            supporting_documents=supporting_documents,
            reason="Найден подтверждающий источник с валидной цитатой",
        )

    return ClaimSupportResult(
        claim=claim,
        status=ClaimSupportStatus.UNSUPPORTED,
        supporting_documents=[],
        reason="Нет валидных подтверждающих источников",
    )


def evaluate_claims(
    claims: list[tuple[str, list[SourceRef]]],
    sources: dict[str, str],
    *,
    contradicted: dict[str, list[str]] | None = None,
) -> list[ClaimSupportResult]:
    """Пакетно проверить подтверждённость утверждений.

    ``contradicted`` — отображение текста утверждения в список противоречащих
    источников. Ключ сравнивается как есть (без нормализации), чтобы не
    приписывать противоречие другому утверждению.
    """
    contradicted_map = contradicted or {}
    results: list[ClaimSupportResult] = []
    for claim, refs in claims:
        results.append(
            check_claim_support(
                claim,
                refs,
                sources,
                contradicted_by=contradicted_map.get(claim),
            )
        )
    return results
