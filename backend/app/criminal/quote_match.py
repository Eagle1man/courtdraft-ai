"""Сопоставление цитаты с источником: точное или после безопасной нормализации.

Зачем отдельный модуль. Гейт требовал побайтового совпадения, и любая
типографская разница — ё/е, кавычки-ёлочки, NBSP после OCR, перенос строки —
отклоняла верную цитату. При этом нельзя «прощать» замену цифры, буквы,
регистра или перестановку слов: это уже не цитата.

Поэтому нормализация перечислена явным списком. Каждая правка имеет класс,
и в лог попадают только классы и их количество — тексты цитат и документов
не логируются (персональные данные, AGENTS.md).

Гарантия, что буквы и цифры не подменяются: после нормализации сравниваются
последовательности слов цитаты до и после. Единственное допустимое изменение
внутри слова — ё→е; оно канонизируется при сравнении. Любая другая правка
внутри слова (замена цифры, буквы, регистра) ломает сравнение.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

#: Классы правок. Наружу (в лог) уходят только они.
EDIT_YO = "yo"
EDIT_QUOTES = "quotes"
EDIT_DASH = "dash"
EDIT_ELLIPSIS = "ellipsis"
EDIT_SPACE = "space"
EDIT_WHITESPACE = "whitespace"

#: Порядок классов фиксирован: тесты и логи не зависят от порядка set.
EDIT_ORDER: tuple[str, ...] = (
    EDIT_YO,
    EDIT_QUOTES,
    EDIT_DASH,
    EDIT_ELLIPSIS,
    EDIT_SPACE,
    EDIT_WHITESPACE,
)

_QUOTE_CHARS = "«»„“”`"
_DASH_CHARS = "–—−"
#: Неразрывный и «типографские» пробелы: их ставит вёрстка и OCR.
_SPACE_CHARS = (
    "\u00a0\u2000\u2001\u2002\u2003\u2004\u2005\u2006"
    "\u2007\u2008\u2009\u200a\u202f\u205f\u3000\ufeff"
)
_ELLIPSIS = "\u2026"

_QUOTE_TABLE = str.maketrans(dict.fromkeys(_QUOTE_CHARS, '"'))
_DASH_TABLE = str.maketrans(dict.fromkeys(_DASH_CHARS, "-"))
_SPACE_TABLE = str.maketrans(dict.fromkeys(_SPACE_CHARS, " "))
_WHITESPACE = re.compile(r"\s+", re.UNICODE)
_WORD = re.compile(r"\w+", re.UNICODE)


def _edit_classes(text: str) -> set[str]:
    """Какие правки потребует текст, если его нормализовать."""
    edits: set[str] = set()
    if _ELLIPSIS in text:
        edits.add(EDIT_ELLIPSIS)
    if any(char in text for char in _QUOTE_CHARS):
        edits.add(EDIT_QUOTES)
    if any(char in text for char in _DASH_CHARS):
        edits.add(EDIT_DASH)
    if any(char in text for char in _SPACE_CHARS):
        edits.add(EDIT_SPACE)
    if "ё" in text or "Ё" in text:
        edits.add(EDIT_YO)
    # Пространственные символы уже учтены как EDIT_SPACE; здесь — только
    # реальное схлопывание/обрезка обычных пробелов и переводов строк.
    scrubbed = text.translate(_SPACE_TABLE)
    if _WHITESPACE.sub(" ", scrubbed).strip() != scrubbed:
        edits.add(EDIT_WHITESPACE)
    return edits


def normalize(text: str) -> tuple[str, tuple[str, ...]]:
    """Нормализовать текст и вернуть классы применённых правок.

    Разрешено ровно: ё→е, кавычки → `"`, тире → `-`, многоточие → `...`,
    неразрывные/тонкие пробелы → обычный, схлопывание пробелов и переводов
    строк, trim. Регистр, буквы (кроме ё), цифры и порядок слов не меняются.
    """
    edits = _edit_classes(text)
    normalized = text.replace(_ELLIPSIS, "...")
    normalized = normalized.translate(_QUOTE_TABLE)
    normalized = normalized.translate(_DASH_TABLE)
    normalized = normalized.translate(_SPACE_TABLE)
    normalized = normalized.replace("ё", "е").replace("Ё", "Е")
    normalized = _WHITESPACE.sub(" ", normalized).strip()
    classes = tuple(name for name in EDIT_ORDER if name in edits)
    return normalized, classes


def _words(text: str) -> tuple[str, ...]:
    """Слова текста с канонизированной ё: база для проверки подмены."""
    return tuple(
        match.group(0).replace("ё", "е").replace("Ё", "Е")
        for match in _WORD.finditer(text)
    )


@dataclass(frozen=True)
class MatchResult:
    """Результат сопоставления.

    `exact` — цитата найдена дословно; `normalized` — только после
    разрешённой нормализации; `classes` — какие правки для этого понадобились.
    """

    exact: bool
    normalized: bool
    classes: tuple[str, ...]

    @property
    def matched(self) -> bool:
        return self.exact or self.normalized


def _merge_classes(*groups: Iterable[str]) -> tuple[str, ...]:
    present: set[str] = set()
    for group in groups:
        present.update(group)
    return tuple(name for name in EDIT_ORDER if name in present)


def match_quote(quote: str, source: str) -> MatchResult:
    """Найти цитату в источнике: сначала точную, затем нормализованную.

    Нормализованное совпадение засчитывается, только если нормализация не
    изменила ни одной буквы/цифры внутри слова. Это отсекает подмену цифры
    или буквы, смену регистра и перестановку слов: они не дают подстроки.
    """
    if not quote or not source:
        return MatchResult(exact=False, normalized=False, classes=())
    if quote in source:
        return MatchResult(exact=True, normalized=False, classes=())

    normalized_quote, quote_classes = normalize(quote)
    normalized_source, source_classes = normalize(source)
    classes = _merge_classes(quote_classes, source_classes)
    if not normalized_quote or normalized_quote not in normalized_source:
        return MatchResult(exact=False, normalized=False, classes=classes)
    if _words(quote) != _words(normalized_quote):
        return MatchResult(exact=False, normalized=False, classes=classes)
    return MatchResult(exact=False, normalized=True, classes=classes)
