"""Определение вида судебного акта по материалам дела.

Правило детерминированное: смотрим ПОЛНЫЕ тексты документов
(`pack.documents`), а не размеченные фразы (`pack.items`).

Определение, если есть маркер процессуального определения И нет «решил»:
- заголовок `ОПРЕДЕЛЕНИЕ` в начале ключевых документов (первые ~700 знаков
  `00_case_info`, `05_protocol`, `01_claim` или любого документа), либо
- сильная процессуальная фраза (мировое соглашение, прекратить
  производство, оставить без рассмотрения, отказ от иска).

Одного вхождения слова «определение» в середине текста недостаточно
(«определение об обеспечении иска», «определение стоимости» не делают
акт определением). «Мировой судья» не делает акт определением.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Any


class ActType(StrEnum):
    DECISION = "decision"
    DETERMINATION = "determination"


_DECISION_MARKER_RE = re.compile(r"\bрешил\b", re.IGNORECASE)
_HEADER_RE = re.compile(r"^\s*ОПРЕДЕЛЕНИЕ\b", re.IGNORECASE | re.MULTILINE)
_STRONG_PHRASES_RE = re.compile(
    r"миров\w*\s+соглашени"
    r"|прекратить\s+производство|прекращени\w*\s+производства"
    r"|оставить\s+(?:заявление\s+)?без\s+рассмотрения"
    r"|отказ\w*\s+(?:истца\s+)?от\s+иска",
    re.IGNORECASE,
)
_KEY_DOC_PREFIXES = ("00_case_info", "05_protocol", "01_claim")


def _documents_items(pack: Any) -> list[tuple[str, str]]:
    documents = getattr(pack, "documents", None) or {}
    if isinstance(documents, dict):
        return [(str(name), str(text)) for name, text in documents.items()]
    try:
        return [(str(name), str(text)) for name, text in documents]
    except Exception:  # noqa: BLE001
        return []


def _documents_text(pack: Any) -> str:
    return "\n".join(text for _, text in _documents_items(pack))


def _has_determination_header(items: list[tuple[str, str]]) -> bool:
    # Сначала проверяем начало ключевых документов.
    for name, text in items:
        lower = name.lower()
        if any(prefix in lower for prefix in _KEY_DOC_PREFIXES) and _HEADER_RE.search(text[:700]):
            return True
    # Затем — начало любых документов (на случай нестандартных имён).
    return any(_HEADER_RE.search(text[:700]) for _, text in items)


def detect_act_type(pack: Any) -> ActType:
    """Определить вид акта: решение или определение."""
    items = _documents_items(pack)
    text = "\n".join(t for _, t in items)
    if _DECISION_MARKER_RE.search(text):
        return ActType.DECISION
    if _has_determination_header(items) or _STRONG_PHRASES_RE.search(text):
        return ActType.DETERMINATION
    return ActType.DECISION
