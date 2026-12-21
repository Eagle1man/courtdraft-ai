"""Draft template checker and skeleton generator (specific forms).

Checks required/optional elements for specific draft types and generates skeletons.
Deterministic, local-only. Signals only — not a legal determination; the user must review.
"""

from __future__ import annotations

import re
from typing import Any

# (key, label, regex, required)
_CHECKLISTS: dict[str, list[tuple[str, str, str, bool]]] = {
    "claim": [
        ("court", "Адресат (суд)", r"в\s+.{0,100}?суд", True),
        ("plaintiff", "Истец", r"истец", True),
        ("defendant", "Ответчик", r"ответчик", True),
        ("price", "Цена иска", r"цена\s+иска", False),
        ("circumstances", "Обстоятельства", r"обстоятельств", True),
        ("legal_basis", "Ссылки на нормы", r"(?:ст\.|стать[яи])\s*\d+", True),
        ("calculation", "Расчёт", r"расч[её]т", False),
        ("attachments", "Приложения", r"приложени", True),
        ("date", "Дата", r"\d{2}\.\d{2}\.\d{4}|\d{4}\s*г", True),
        ("signature", "Подпись/представитель", r"(?:подпись|представител|\/\s*[А-ЯA-Z]\.)", True),
    ],
    "claim_debt_receipt": [
        ("court", "Адресат (суд)", r"в\s+.{0,100}?суд", True),
        ("plaintiff", "Истец", r"истец", True),
        ("defendant", "Ответчик", r"ответчик", True),
        ("receipt", "Расписка", r"расписк", True),
        ("amount", "Сумма долга", r"(?:сумм[аы]|задолженност|долг)", True),
        ("receipt_date", "Дата расписки/долга", r"\d{2}\.\d{2}\.\d{4}", False),
        ("demand", "Требование/срок возврата", r"(?:требовани|возврат|срок\s+возврат)", False),
        ("legal_basis", "Нормы о займе (807/808/810/395)", r"ст\.\s*(?:807|808|810|395)", True),
        ("attachments", "Приложения", r"приложени", True),
        ("state_duty", "Госпошлина", r"(?:госпошлин|пошлин)", False),
        ("date", "Дата", r"\d{2}\.\d{2}\.\d{4}|\d{4}\s*г", True),
        ("signature", "Подпись/представитель", r"(?:подпись|представител|\/\s*[А-ЯA-Z]\.)", True),
    ],
    "claim_interest": [
        ("court", "Адресат (суд)", r"в\s+.{0,100}?суд", True),
        ("plaintiff", "Истец", r"истец", True),
        ("defendant", "Ответчик", r"ответчик", True),
        ("basis", "Основание (395/317.1/809/811)", r"ст\.\s*(?:395|317[.\s]?1|809|811)", True),
        ("period", "Период начисления", r"(?:период|с\s+\d{2}\.\d{2}\.\d{4}\s+по)", True),
        ("calculation", "Расчёт процентов", r"расч[её]т", True),
        (
            "rate",
            "Ставка",
            r"(?:ключев\w+\s+ставк|ставк\w+\s+рефинансирован|процентн\w+\s+ставк)",
            False,
        ),
        ("amount", "Сумма процентов", r"(?:сумм[аы]|процент)", True),
        ("attachments", "Приложения", r"приложени", True),
        ("date", "Дата", r"\d{2}\.\d{2}\.\d{4}|\d{4}\s*г", True),
        ("signature", "Подпись/представитель", r"(?:подпись|представител|\/\s*[А-ЯA-Z]\.)", True),
    ],
    "motion": [
        ("court", "Адресат (суд)", r"в\s+.{0,100}?суд", True),
        ("title", "Наименование заявления", r"заявлени", True),
        ("plaintiff", "Истец/заявитель", r"(?:истец|заявител)", True),
        ("defendant", "Ответчик", r"ответчик", False),
        ("request", "Просительная часть", r"(?:прошу|просит|уточн)", True),
        ("attachments", "Приложения", r"приложени", True),
        ("date", "Дата", r"\d{2}\.\d{2}\.\d{4}|\d{4}\s*г", True),
        ("signature", "Подпись/представитель", r"(?:подпись|представител|\/\s*[А-ЯA-Z]\.)", True),
    ],
    "motion_clarify": [
        ("court", "Адресат (суд)", r"в\s+.{0,100}?суд", True),
        ("case_number", "Номер дела", r"(?:дело\s*№|№\s*\d)", False),
        ("plaintiff", "Истец", r"истец", True),
        ("defendant", "Ответчик", r"ответчик", True),
        ("title", "Уточнение требований", r"уточнени", True),
        ("original", "Первоначальные требования", r"(?:первоначальн|ранее\s+заявленн)", False),
        ("new_claims", "Новые требования", r"(?:уточн|изложить|прошу)", True),
        ("reasons", "Основания уточнения", r"(?:основани|причин)", False),
        ("attachments", "Приложения", r"приложени", True),
        ("date", "Дата", r"\d{2}\.\d{2}\.\d{4}|\d{4}\s*г", True),
        ("signature", "Подпись/представитель", r"(?:подпись|представител|\/\s*[А-ЯA-Z]\.)", True),
    ],
}


def check_draft(text: str, template_type: str = "claim") -> dict[str, Any]:
    checks = _CHECKLISTS.get(template_type) or _CHECKLISTS["claim"]
    src = text or ""
    results, present, missing = [], [], []
    for key, label, pat, required in checks:
        m = re.search(pat, src, re.IGNORECASE | re.DOTALL)
        found = m is not None
        evidence = ""
        if m is not None:
            s = max(0, m.start() - 20)
            evidence = re.sub(r"\s+", " ", src[s: m.end() + 40]).strip()[:120]
            present.append(key)
        elif required:
            missing.append(key)
        results.append(
            {
                "key": key,
                "label": label,
                "found": found,
                "required": required,
                "evidence": evidence,
            }
        )
    return {
        "template_type": template_type,
        "present": present,
        "missing_required": missing,
        "ok": not missing,
        "results": results,
        "note": "structured signal; not a legal determination",
    }


_SKELETONS: dict[str, str] = {
    "claim": """В {court}
Истец: {plaintiff}
Ответчик: {defendant}

ИСКОВОЕ ЗАЯВЛЕНИЕ
{title}

Цена иска: {price}

Обстоятельства:
{circumstances}

Правовое обоснование:
{legal_basis}

Расчёт:
{calculation}

Прошу:
{request}

Приложения:
{attachments}

Дата: {date}
Подпись: {signature}
""",
    "motion": """В {court}
Заявитель (истец): {plaintiff}
Ответчик: {defendant}

ЗАЯВЛЕНИЕ
{title}

{request}

Приложения:
{attachments}

Дата: {date}
Подпись: {signature}
""",
    "claim_debt_receipt": """В {court}
Истец: {plaintiff}
Ответчик: {defendant}

ИСКОВОЕ ЗАЯВЛЕНИЕ
о взыскании задолженности по расписке

Цена иска: {price}

Обстоятельства: {circumstances}
Расписка от {receipt_date} на сумму {amount}; срок возврата/требование: {demand}.

Правовое обоснование: ст. 807, 808, 810, 395 ГК РФ.
Расчёт: {calculation}
Госпошлина: {state_duty}

Прошу: {request}

Приложения: {attachments}

Дата: {date}
Подпись: {signature}
""",
    "claim_interest": """В {court}
Истец: {plaintiff}
Ответчик: {defendant}

ИСКОВОЕ ЗАЯВЛЕНИЕ
о взыскании процентов

Период: {period}
Сумма процентов: {amount}
Ставка: {rate}

Правовое обоснование: ст. 395 (317.1/809/811) ГК РФ.
Расчёт: {calculation}

Прошу: {request}

Приложения: {attachments}

Дата: {date}
Подпись: {signature}
""",
    "motion_clarify": """В {court}
По делу № {case_number}
Истец: {plaintiff}
Ответчик: {defendant}

ЗАЯВЛЕНИЕ
об уточнении исковых требований

Первоначальные требования: {original}
Уточнённые требования: {new_claims}
Основания: {reasons}

Приложения: {attachments}

Дата: {date}
Подпись: {signature}
""",
}
_SKELETONS["motion"] = _SKELETONS["motion"]

_DEFAULTS = {
    "court": "________ суд",
    "plaintiff": "________",
    "defendant": "________",
    "title": "________",
    "price": "________",
    "circumstances": "________",
    "legal_basis": "________",
    "calculation": "________",
    "request": "________",
    "attachments": "________",
    "date": "________",
    "signature": "________",
    "receipt_date": "________",
    "amount": "________",
    "demand": "________",
    "state_duty": "________",
    "period": "________",
    "rate": "________",
    "case_number": "________",
    "original": "________",
    "new_claims": "________",
    "reasons": "________",
}


def draft_skeleton(template_type: str = "claim", fields: dict[str, str] | None = None) -> str:
    tpl = _SKELETONS.get(template_type) or _SKELETONS["claim"]
    data = dict(_DEFAULTS)
    if fields:
        data.update({k: str(v) for k, v in fields.items()})
    try:
        return tpl.format(**data)
    except KeyError:
        return tpl
