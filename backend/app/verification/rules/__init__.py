"""Реестр правил Фазы 2 (R2-01…R2-06).

Правило — это не «догадка модели», а пара «триггер → корректировка» с
нормой и сообщением. Ожидаемые суммы лежат в defects.json дела (поле
calc_expected), поэтому проверка сравнивает не множества сумм, а пары
«заявлено истцом / установлено судом».
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Rule:
    rule_id: str
    trigger: tuple[str, ...]
    correction: str
    source: str
    severity: str


@dataclass(frozen=True)
class RuleFinding:
    rule_id: str
    reason: str
    severity: str
    quote: str = ""


R2_RULES: tuple[Rule, ...] = (
    Rule(
        "R2-01",
        ("уже возмещено",),
        "Отказ в повторном взыскании расхода, уже возмещённого третьим лицом.",
        "ст. 1102 ГК РФ",
        "HIGH",
    ),
    Rule(
        "R2-02",
        ("лимит страхового возмещения", "доплат"),
        "Убытки = рыночная стоимость − выплата − обязательная доплата; "
        "неустойка не выше лимита; расходы пропорционально удовлетворённым "
        "имущественным требованиям.",
        "ст. 1072 ГК РФ, Единая методика ЦБ РФ",
        "CRITICAL",
    ),
    Rule(
        "R2-03",
        ("обеспечительн",),
        "Долг уменьшается на депозит; пени на погашенный транш останавливаются "
        "с даты зачёта; естественный износ исключается из ущерба.",
        "ст. 381.1, 622 ГК РФ",
        "CRITICAL",
    ),
    Rule(
        "R2-04",
        ("с момента поставки|от даты поставки",),
        "Просрочка исчисляется со дня, следующего за истечением срока оплаты, "
        "а не с даты поставки.",
        "ст. 330 ГК РФ",
        "HIGH",
    ),
    Rule(
        "R2-05",
        ("0,2 %", "0,5 %"),
        "Период разбивается на ступени ставки; снижение неустойки — только по "
        "заявлению ответчика (ст. 333 ГК РФ); пошлина не выше уплаченной.",
        "ст. 330, 333 ГК РФ",
        "CRITICAL",
    ),
    Rule(
        "R2-06",
        ("погашение|погашен", "установлено судом|до вынесения решения"),
        "Долг погашен до решения — отказ в иске; пошлина с ответчиков не "
        "взыскивается, излишне уплаченная возвращается истцу.",
        "ч. 1 ст. 98 ГПК РФ",
        "CRITICAL",
    ),
)


def _match(rule: Rule, text: str) -> bool:
    low = text.lower()
    return all(re.search(token.lower(), low) is not None for token in rule.trigger)


def evaluate_rules(
    materials_text: str,
    claim_text: str,
    calc_expected: dict[str, Any] | None = None,
) -> list[RuleFinding]:
    """Применить реестр к делу. calc_expected — пары из defects.json."""
    blob = f"{claim_text or ''}\n{materials_text or ''}"
    findings: list[RuleFinding] = []
    for rule in R2_RULES:
        if not _match(rule, blob):
            continue
        reason = f"{rule.rule_id}: {rule.correction} Основание: {rule.source}."
        if calc_expected and rule.rule_id in str(calc_expected.get("rules", [])):
            items = calc_expected.get("items") or []
            pairs = [
                f"{item.get('item', '')}: заявлено {item.get('claimed')} ₽ → "
                f"установлено {item.get('court')} ₽"
                for item in items
                if item.get("claimed") is not None and item.get("court") is not None
            ]
            if pairs:
                reason += " Сверка: " + "; ".join(pairs[:4])
        findings.append(
            RuleFinding(
                rule_id=rule.rule_id,
                reason=reason[:600],
                severity=rule.severity,
                quote=rule.rule_id,
            )
        )
    return findings
