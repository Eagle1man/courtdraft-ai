"""Госпошлина по ст. 333.19 НК РФ (редакция, действующая с 01.10.2026).

Зачем кодом: пошлина — ступенчатая функция от цены иска, и «на глаз»
её считают неправильно чаще, чем что-либо ещё в иске. Неверная пошлина —
оставление иска без движения.

Суммы взяты из текста ст. 333.19, переданного 17.11.2026 (редакция от
04.08.2026, действует с 01.10.2026; размеры введены 259-ФЗ и применяются
к заявлениям, направленным после 08.09.2024). Каждая функция возвращает
не только сумму, но и основание: без него цифру нельзя проверить.

Не покрыто намеренно: льготы и отсрочка (ст. 333.20, 333.41), уменьшение
цены иска, встречные требования — это решения суда, а не арифметика.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

EDITION = "ст. 333.19 НК РФ, ред. от 04.08.2026 (действует с 01.10.2026)"

# (нижняя граница включительно, верхняя граница включительно, база, процент сверх нижней)
_CLAIM_BRACKETS: tuple[tuple[int, int | None, int, str], ...] = (
    (0, 100_000, 0, "0"),  # до 100 000 — 4000 (см. ниже)
    (100_001, 300_000, 4_000, "3"),
    (300_001, 500_000, 10_000, "2.5"),
    (500_001, 1_000_000, 15_000, "2"),
    (1_000_001, 3_000_000, 25_000, "1"),
    (3_000_001, 8_000_000, 45_000, "0.7"),
    (8_000_001, 24_000_000, 80_000, "0.35"),
    (24_000_001, 50_000_000, 136_000, "0.3"),
    (50_000_001, 100_000_000, 214_000, "0.2"),
    (100_000_001, None, 314_000, "0.15"),
)

FLAT_FEES = {
    "non_property_individual": 3_000,
    "non_property_organization": 20_000,
    "contract_dispute_individual": 3_000,
    "contract_dispute_organization": 20_000,
    "divorce": 5_000,
    "appeal_individual": 3_000,
    "appeal_organization": 15_000,
    "cassation_individual": 5_000,
    "cassation_organization": 20_000,
    "cassation_supreme_individual": 7_000,
    "cassation_supreme_organization": 25_000,
    "injunction": 10_000,
    "revision_new_circumstances": 10_000,
    "alimony": 150,
}

MAX_FEE = 900_000


@dataclass(frozen=True)
class FeeResult:
    amount: Decimal
    basis: str
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "amount": str(self.amount),
            "amount_rub": str(self.amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "basis": self.basis,
            "edition": EDITION,
            "notes": list(self.notes),
        }


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def claim_fee(amount: Decimal | str | int | float) -> FeeResult:
    """Пошлина по имущественному иску, подлежащему оценке (пп. 1 п. 1)."""
    value = Decimal(str(amount))
    if value < 0:
        raise ValueError("цена иска не может быть отрицательной")
    if value <= 100_000:
        return FeeResult(Decimal("4000"), "пп. 1 п. 1 ст. 333.19: до 100 000 руб. — 4000 руб.")

    for low, high, base, pct in _CLAIM_BRACKETS:
        if low <= value and (high is None or value <= high):
            over = value - Decimal(low - 1) if low > 0 else value
            fee = Decimal(base) + over * Decimal(pct) / Decimal("100")
            capped = fee > MAX_FEE and high is None
            amount = Decimal(MAX_FEE) if capped else _money(fee)
            notes = ("применён предельный размер 900 000 руб.",) if capped else ()
            return FeeResult(
                amount=amount,
                basis=(
                    f"пп. 1 п. 1 ст. 333.19: {base} руб. + {pct}% суммы, "
                    f"превышающей {(low - 1):,} руб.".replace(",", " ")
                ),
                notes=notes,
            )
    raise ValueError("цена иска вне диапазона")


def arbitration_fee(amount: Decimal | str | int | float) -> FeeResult:
    """Пошлина в арбитражном суде (ст. 333.19 НК РФ, сетка АПК).

    Отличается от гражданской: до 100 000 — 10 000, 100 001–1 000 000 —
    10 000 + 5%, 1 000 001–10 000 000 — 55 000 + 3%, далее 325 000 + 1%
    и 725 000 + 0,5% с потолком 10 000 000.
    """
    value = Decimal(str(amount))
    if value <= 100_000:
        return FeeResult(Decimal("10000"), "ст. 333.19 НК РФ (АПК): до 100 000 — 10 000 руб.")
    brackets = (
        (100_001, 1_000_000, Decimal("10000"), Decimal("5")),
        (1_000_001, 10_000_000, Decimal("55000"), Decimal("3")),
        (10_000_001, 50_000_000, Decimal("325000"), Decimal("1")),
        (50_000_001, None, Decimal("725000"), Decimal("0.5")),
    )
    for low, high, base, pct in brackets:
        if low <= value and (high is None or value <= high):
            fee = base + (value - Decimal(low - 1)) * pct / Decimal("100")
            if high is None:
                fee = min(fee, Decimal("10000000"))
            return FeeResult(
                _money(fee),
                f"ст. 333.19 НК РФ (АПК): {base} + {pct}% суммы свыше {low - 1:,} руб.".replace(
                    ",", " "
                ),
            )
    raise ValueError("цена иска вне диапазона")


def order_fee(amount: Decimal | str | int | float) -> FeeResult:
    """Пошлина за судебный приказ — 50 % от пошлины по имущественному иску."""
    base = claim_fee(amount).amount
    return FeeResult(
        amount=_money(base / 2),
        basis="пп. 2 п. 1 ст. 333.19: 50 % пошлины за иск имущественного характера",
    )


def flat_fee(kind: str) -> FeeResult:
    """Фиксированные пошлины: апелляция, кассация, неимущественные требования."""
    if kind not in FLAT_FEES:
        raise KeyError(f"неизвестный вид: {kind}")
    return FeeResult(
        Decimal(FLAT_FEES[kind]),
        f"ст. 333.19 НК РФ: {kind.replace('_', ' ')}",
    )
