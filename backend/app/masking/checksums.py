"""Контрольные суммы ИНН, СНИЛС и номеров банковских карт.

Проверка нужна не для «улучшения» regex, а чтобы отличить настоящий
идентификатор от похожей на него последовательности цифр. Часть ИНН и
СНИЛС на практике состоит из случайных цифр, и без контрольной суммы
детектор считал ПДн даже номер заказа из шестнадцати знаков.

Функции намеренно не бросают исключений: любая некорректная строка — это
просто «не подтверждено». ``snils_is_valid`` возвращает ``None``, когда
проверку выполнить нельзя (молодые номера СНИЛС выдавались без контрольного
числа по этому алгоритму), и вызывающий код сохраняет исходную уверенность.
"""

from __future__ import annotations

import re

_NON_DIGITS = re.compile(r"\D+")

#: Веса контрольного числа ИНН из 10 знаков.
_INN_10_WEIGHTS = (2, 4, 10, 3, 5, 9, 4, 6, 8)
#: Веса для 11-го (первого контрольного) знака ИНН из 12 знаков.
_INN_11_WEIGHTS = (7, 2, 4, 10, 3, 5, 9, 4, 6, 8)
#: Веса для 12-го (второго контрольного) знака.
_INN_12_WEIGHTS = (3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8)

#: Веса СНИЛС: девятка старших разрядов номера, затем по убыванию.
_SNILS_WEIGHTS = (9, 8, 7, 6, 5, 4, 3, 2, 1)
#: Для номеров не больше 001-001-998 контрольное число не рассчитывалось:
#: проверить их нельзя, но это не значит, что номер поддельный.
_SNILS_UNVERIFIABLE_MAX = 1_001_998


def _digits(value: str) -> str:
    """Оставить только цифры: разделители в номерах не значимы."""
    return _NON_DIGITS.sub("", value)


def _inn_checksum(digits: str, weights: tuple[int, ...]) -> int:
    total = sum(int(digit) * weight for digit, weight in zip(digits, weights, strict=True))
    return total % 11 % 10


def inn_is_valid(value: str) -> bool:
    """Проверить контрольные числа ИНН из 10 или 12 знаков."""
    digits = _digits(value)
    if len(digits) == 10:
        return _inn_checksum(digits[:9], _INN_10_WEIGHTS) == int(digits[9])
    if len(digits) == 12:
        first = _inn_checksum(digits[:10], _INN_11_WEIGHTS) == int(digits[10])
        second = _inn_checksum(digits[:11], _INN_12_WEIGHTS) == int(digits[11])
        return first and second
    return False


def snils_is_valid(value: str) -> bool | None:
    """Проверить контрольное число СНИЛС. ``None`` — проверить нельзя."""
    digits = _digits(value)
    if len(digits) != 11:
        return False
    if int(digits[:9]) <= _SNILS_UNVERIFIABLE_MAX:
        return None

    total = sum(
        int(digit) * weight for digit, weight in zip(digits[:9], _SNILS_WEIGHTS, strict=True)
    )
    if total < 100:
        control = total
    elif total in (100, 101):
        control = 0
    else:
        control = total % 101
        if control == 100:
            control = 0
    return control == int(digits[9:])


def luhn_is_valid(value: str) -> bool:
    """Алгоритм Луна для номера банковской карты."""
    digits = _digits(value)
    if not 13 <= len(digits) <= 19:
        return False

    total = 0
    for index, char in enumerate(reversed(digits)):
        digit = int(char)
        if index % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0
