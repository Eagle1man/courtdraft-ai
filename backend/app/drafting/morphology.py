"""Консервативное склонение полного ФИО через pymorphy3.

Морфологический разбор — производный факт, а не источник. Если библиотека
недоступна, имя не похоже на ФИО или среди равноправных разборов есть разные
формы, функция возвращает ``ambiguous``/``unsupported``. Вызывающий обязан
оставить поле на проверку человеку, а не подставить догадку.
"""

from __future__ import annotations

import importlib
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

_CYR_FULL = re.compile(r"^[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)*$")
_CASES = {
    "genitive": {"gent"},
    "instrumental": {"ablt"},
    "dative": {"datv"},
    "prepositional": {"loct"},
    "accusative": {"accs"},
}
_EXPECTED = ("Surn", "Name", "Patr")


@dataclass(frozen=True, slots=True)
class DeclensionResult:
    value: str
    status: str
    candidates: tuple[str, ...] = ()
    note: str = ""


class MorphologyUnavailableError(RuntimeError):
    """pymorphy3 не установлен или не смог загрузить словарь."""


@lru_cache(maxsize=1)
def _analyzer() -> Any:
    try:
        module = importlib.import_module("pymorphy3")
        return module.MorphAnalyzer()
    except Exception as exc:  # noqa: BLE001 - зависимость может быть не установлена
        raise MorphologyUnavailableError("pymorphy3 недоступен") from exc


def decline_full_name(name: str, case: str) -> DeclensionResult:
    """Склонить ФИО из именительного падежа.

    Для имени из трёх частей каждая часть разбирается только в своей роли:
    фамилия как ``Surn``, имя как ``Name``, отчество как ``Patr``. Это
    заметно снижает число ошибок на редких именах и двойных фамилиях.
    """

    text = " ".join(name.strip().split())
    if not text:
        return DeclensionResult(text, "unsupported", note="пустое ФИО")
    target = _CASES.get(case)
    if target is None:
        return DeclensionResult(text, "unsupported", note="неизвестный падеж")
    parts = text.split()
    if len(parts) != 3 or any(_CYR_FULL.fullmatch(part) is None for part in parts):
        return DeclensionResult(text, "unsupported", note="ожидается полное ФИО из трёх слов")

    try:
        analyzer = _analyzer()
    except MorphologyUnavailableError as exc:
        return DeclensionResult(text, "unsupported", note=str(exc))

    declined: list[str] = []
    for part, expected in zip(parts, _EXPECTED, strict=True):
        parses = [parse for parse in analyzer.parse(part) if expected in parse.tag]
        if not parses:
            return DeclensionResult(text, "unsupported", note=f"не распознана роль «{expected}»")
        best_score = max(float(parse.score) for parse in parses)
        forms = {
            str(parse.inflect(target).word)
            for parse in parses
            if abs(float(parse.score) - best_score) < 1e-9 and parse.inflect(target) is not None
        }
        forms.discard("")
        if not forms:
            return DeclensionResult(text, "unsupported", note=f"нет формы падежа {case}")
        if len(forms) > 1:
            return DeclensionResult(
                text,
                "ambiguous",
                candidates=tuple(sorted(forms)),
                note=f"неоднозначный разбор: {expected}",
            )
        form = next(iter(forms))
        if part[:1].isupper():
            form = "-".join(part[:1].upper() + part[1:] for part in form.split("-"))
        declined.append(form)

    value = " ".join(declined)
    return DeclensionResult(
        value,
        "derived",
        candidates=(value,),
        note=f"pymorphy3, {case}",
    )


def name_variants(name: str) -> tuple[str, ...]:
    """Подтверждённое ФИО и его однозначные падежные формы для masking."""

    text = " ".join(name.strip().split())
    if not text:
        return ()
    variants = {text}
    for case in _CASES:
        result = decline_full_name(text, case)
        if result.status == "derived":
            variants.add(result.value)
    return tuple(sorted(variants, key=lambda item: (-len(item), item)))
