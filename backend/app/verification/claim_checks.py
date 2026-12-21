"""Детерминированные проверки искового заявления по материалам дела.

Проверки судебного акта живут в ``engine`` и привязаны к резолютивной
части. У иска другой набор ошибок: пошлина в шапке, цена иска, срок
исполнения, приложения. Пока эти проверки не запускались, 13 дел подряд
получали только «раздел требует проверки», а завышенная неустойка,
пропущенная давность и отсутствующий расчёт в приложениях проходили
молча.

Модуль ничего не решает за юриста: он находит расхождение и показывает
оба числа/даты. Все проверки текстовые и воспроизводимые.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime


@dataclass(frozen=True)
class ClaimFinding:
    kind: str  # имя IssueType в engine
    severity: str  # LOW | MEDIUM | HIGH | CRITICAL
    reason: str
    quote: str = ""


_NUM_DATE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b")

_DUE_RE = re.compile(
    r"(?:срок\s+возврата|вернуть|возврат)[^\n]{0,60}?(\d{1,2}\.\d{1,2}\.\d{4})",
    re.IGNORECASE,
)
_FILING_RE = re.compile(
    r"(?:дата(?:\s+подачи|\s+направления)?|дата\s+иска)[^\n]{0,20}?"
    r"(\d{1,2}\.\d{1,2}\.\d{4})",
    re.IGNORECASE,
)

_DEADLINE_RE = re.compile(
    r"срок[^\n]{0,40}?(\d{1,2}\.\d{1,2}\.\d{4})",
    re.IGNORECASE,
)

_PENALTY_CAP_RE = re.compile(
    r"неустойк\w*[^\n]{0,100}?(\d+(?:[.,]\d+)?)\s*%[^\n]{0,60}?"
    r"не\s+более\s+(\d+(?:[.,]\d+)?)\s*%",
    re.IGNORECASE,
)
_PENALTY_RATE_RE = re.compile(
    r"неустойк\w*[^\n]{0,100}?(\d+(?:[.,]\d+)?)\s*%",
    re.IGNORECASE,
)
_WORK_DUE_RE = re.compile(
    r"срок\s+(?:выполнения|исполнения|работ)[^\n]{0,25}?(\d{1,2}\.\d{1,2}\.\d{4})",
    re.IGNORECASE,
)
_MONEY = r"(\d[\d\s\u00a0]{0,12})\s*(?:руб|₽)"
_BASE_RE = re.compile(
    r"(?:стоимость\s+(?:работ|договора)|аванс|сумма\s+невыполненных\s+работ)"
    r"[^\n]{0,30}?(\d[\d\s\u00a0]{0,12})(?:\s*(?:руб|₽))?",
    re.IGNORECASE,
)
_CLAIMED_PENALTY_RE = re.compile(
    r"неустойк\w*[^\n]{0,80}?(\d[\d\s\u00a0]{0,12})\s*(?:руб|₽)",
    re.IGNORECASE,
)

_DEFENDANT_RE = re.compile(r"Ответчик:\s*([^\n]+)", re.IGNORECASE)
_CONTRACT_PARTY_RE = re.compile(r"(?:Заказчик|Покупатель|Ответчик):\s*([^\n]+)", re.IGNORECASE)
_QUOTED_ORG_RE = re.compile(r'"([^"]{3,60})"')


def check_qualification(claim_text: str, materials_text: str) -> list[ClaimFinding]:
    """ЗПП не применяется к предпринимательской деятельности (ст. 9 ЗПП)."""
    claim = (claim_text or "").lower()
    materials = (materials_text or "").lower()
    if "зпп" not in claim and "потребител" not in claim:
        return []
    if not any(
        marker in materials for marker in ("для ип", "ип ", "индивидуальн", "предпринимател")
    ):
        return []
    if "закон о защите прав потребителей не применяется" in claim:
        return []
    return [
        ClaimFinding(
            kind="QUALIFICATION_WRONG",
            severity="HIGH",
            reason=(
                "истец ссылается на ЗПП, но материалы указывают на ИП/"
                "предпринимательскую цель использования: по ст. 9 ЗПП закон "
                "не применяется, нужны нормы ГК РФ"
            ),
            quote="",
        )
    ]


def check_contributory_fault(claim_text: str, materials_text: str) -> list[ClaimFinding]:
    """Обоюдная вина: требование полной суммы без учёта доли истца."""
    materials = (materials_text or "").lower()
    claim = (claim_text or "").lower()
    if not re.search(r"обоюдн\w*\s+вина|вина\w*\s*\d{1,3}\s*%", materials):
        return []
    if not any(marker in claim for marker in ("полную сумму", "полный ущерб")) and not re.search(
        r"требую\s+взыскать\s+полн", claim
    ):
        return []
    match = re.search(r"обоюдн\w*\s+вина[^\n]{0,100}", materials_text or "", re.I)
    return [
        ClaimFinding(
            kind="CONTRIBUTORY_FAULT_IGNORED",
            severity="HIGH",
            reason=(
                "в материалах установлена обоюдная вина, а истец требует "
                "полное возмещение: по ст. 1083 ГК РФ размер уменьшается "
                "пропорционально вине истца"
            ),
            quote=(match.group(0) if match else "")[:200],
        )
    ]


def check_wrong_defendant(claim_text: str, materials_text: str) -> list[ClaimFinding]:
    """Ответчик в иске против стороны договора в материалах."""
    claim_match = _DEFENDANT_RE.search(claim_text or "")
    if claim_match is None:
        return []
    claim_defendant = claim_match.group(1).lower()
    for raw in (materials_text or "").splitlines():
        match = _CONTRACT_PARTY_RE.search(raw)
        if match is None:
            continue
        for org in _QUOTED_ORG_RE.findall(match.group(1)):
            if org.lower() not in claim_defendant:
                return [
                    ClaimFinding(
                        kind="WRONG_DEFENDANT",
                        severity="CRITICAL",
                        reason=(
                            f"в иске ответчик «{claim_match.group(1).strip()}», а "
                            f"в документе-основании сторона — «{org}»: "
                            "иск предъявлен ненадлежащему ответчику"
                        ),
                        quote=raw.strip()[:200],
                    )
                ]
    return []


def check_facts_contradiction(claim_text: str, materials_text: str) -> list[ClaimFinding]:
    """«Без согласия» против подписанного документа в материалах."""
    claim = (claim_text or "").lower()
    materials = (materials_text or "").lower()
    if "без согласия" not in claim and "без письменного согласован" not in claim:
        return []
    if not ("подпись истца имеется" in materials or "подпись истца" in materials):
        return []
    return [
        ClaimFinding(
            kind="FACTS_CONTRADICTION",
            severity="HIGH",
            reason=(
                "истец утверждает, что согласия не было, но в материалах "
                "есть подписанный им документ — сверьте факты до вывода "
                "о незаконности изменения условий"
            ),
            quote="",
        )
    ]


def _date(raw: str) -> date | None:
    try:
        return datetime.strptime(raw, "%d.%m.%Y").date()
    except ValueError:
        return None


def _dates(text: str) -> list[date]:
    found = []
    for m in _NUM_DATE.finditer(text or ""):
        raw = f"{m.group(1)}.{m.group(2)}.{m.group(3)}"
        parsed = _date(raw)
        if parsed is not None:
            found.append(parsed)
    return found


def _amount(raw: str) -> float | None:
    cleaned = raw.replace("\u00a0", "").replace(" ", "").replace(",", ".")
    try:
        value = float(cleaned)
    except ValueError:
        return None
    return value if 0 < value < 10**12 else None


def _plus_years(value: date, years: int) -> date:
    try:
        return value.replace(year=value.year + years)
    except ValueError:  # 29 февраля
        return value.replace(year=value.year + years, day=28)


def check_limitation(
    draft_text: str, materials_text: str, today: date | None = None
) -> list[ClaimFinding]:
    """Срок исковой давности против даты обращения.

    Дата обращения берётся из проекта («Дата:»), а если её нет — сегодня:
    проект готовится к подаче сейчас, и молчание о дате не повод молчать
    о давности.
    """
    due_dates = []
    for m in _DUE_RE.finditer(materials_text or ""):
        parsed = _date(m.group(1))
        if parsed is not None:
            due_dates.append((parsed, m.group(0).strip()))
    if not due_dates:
        return []

    filing = None
    filing_match = _FILING_RE.search(draft_text or "")
    if filing_match:
        filing = _date(filing_match.group(1))
    filing = filing or today or date.today()

    findings = []
    seen = set()
    for due, quote in due_dates:
        if due in seen:
            continue
        seen.add(due)
        expires = _plus_years(due, 3)
        if filing > expires:
            findings.append(
                ClaimFinding(
                    kind="LIMITATION_EXPIRED",
                    severity="HIGH",
                    reason=(
                        f"срок исполнения {due:%d.%m.%Y}, трёхлетний срок "
                        f"истёк {expires:%d.%m.%Y}, а обращение — "
                        f"{filing:%d.%m.%Y}: ответчик может заявить о пропуске "
                        "срока (ст. 196, 199 ГК РФ) — риск отказа"
                    ),
                    quote=quote[:200],
                )
            )
    return findings


def _deadline_dates(text: str) -> set[date]:
    """Все даты в строках, где говорится о сроке.

    Раньше шаблон захватывал только первую дату строки, и диапазон
    «с 15.01.2026 по 15.02.2026» давал ложное расхождение: в проекте
    15.02.2026, а в материалах находилось только 15.01.2026.
    """
    found: set[date] = set()
    for line in (text or "").splitlines():
        if "срок" not in line.lower():
            continue
        found.update(_dates(line))
    return found


def check_deadline_contradiction(draft_text: str, materials_text: str) -> list[ClaimFinding]:
    """Срок в проекте против срока в документе-основании.

    Сравниваются множества дат рядом со словом «срок». Дата, которой нет
    в материалах, — не доказанная ошибка (в деле бывает несколько
    сроков), поэтому это HIGH-вопрос, а не приговор.
    """
    draft_dates = _deadline_dates(draft_text)
    material_dates = _deadline_dates(materials_text)
    if not draft_dates or not material_dates:
        return []
    missing = sorted(draft_dates - material_dates)
    if not missing:
        return []
    return [
        ClaimFinding(
            kind="CONTRADICTION",
            severity="HIGH",
            reason=(
                "срок в проекте "
                + ", ".join(f"{d:%d.%m.%Y}" for d in missing)
                + " не встречается в документах-основаниях (там: "
                + ", ".join(f"{d:%d.%m.%Y}" for d in sorted(material_dates))
                + ") — сверьте даты"
            ),
            quote="",
        )
    ]


def check_attachments(draft_text: str, attachments_text: str) -> list[ClaimFinding]:
    """Документ упомянут в тексте, но не указан в приложениях."""
    body = (draft_text or "").lower()
    listed = (attachments_text or "").lower()
    findings: list[ClaimFinding] = []

    def _add(reason: str) -> None:
        findings.append(
            ClaimFinding(
                kind="ATTACHMENT_MISSING",
                severity="HIGH",
                reason=reason,
                quote=attachments_text[:200],
            )
        )

    if ("расчёт" in body or "расчет" in body) and not any(
        word in listed for word in ("расчёт", "расчет", "акт сверки")
    ):
        _add(
            "в тексте есть расчёт, но в приложениях нет расчёта "
            "задолженности (или акта сверки) — суд не сможет проверить сумму"
        )
    if "детализац" in body and not any(
        word in listed for word in ("детализац", "акт сверки", "расчёт", "расчет")
    ):
        _add(
            "в тексте упомянута детализация начислений, в приложениях "
            "её нет — требование не подтверждено по периодам"
        )
    if "смет" in body and "смет" not in listed:
        _add("в тексте упомянута смета, в приложениях её нет")
    if "экспертиз" in body and "экспертиз" not in listed:
        _add("в тексте упомянута экспертиза, в приложениях её нет")
    if (
        "претензи" in body
        and ("направлен" in body or "досудебн" in body)
        and not any(word in listed for word in ("претензи", "почтов", "опись"))
    ):
        _add(
            "в тексте сказано, что претензия направлена, но в приложениях "
            "нет ни претензии, ни почтовой квитанции/описи — досудебный "
            "порядок не подтверждён"
        )
    return findings


_CONTRACT_RATE_RE = re.compile(
    r"неустойк\w*[^\n]{0,100}?\d+(?:[.,]\d+)?\s*%[^\n]{0,60}?за\s+каждый\s+день",
    re.IGNORECASE,
)
_CLAIMED_RATE_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*%[^\n]{0,40}?(?:за каждый день|в день|день)",
    re.IGNORECASE,
)


def check_penalty(
    draft_text: str,
    request_text: str,
    materials_text: str,
    today: date | None = None,
) -> list[ClaimFinding]:
    """Неустойка: договорный лимит и расчёт по ставке.

    Лимит проверяется, когда в договоре есть «не более N%». Если лимита
    нет, но есть ставка и срок, сравнивается заявленная сумма с расчётом
    по ставке за период просрочки. Оба случая — вопрос судье, а не
    автоматическое уменьшение.
    """
    materials = materials_text or ""
    request = request_text or ""
    claimed_match = _CLAIMED_PENALTY_RE.search(request) or _CLAIMED_PENALTY_RE.search(
        draft_text or ""
    )
    if not claimed_match:
        return []
    claimed = _amount(claimed_match.group(1))
    if claimed is None:
        return []

    base_match = _BASE_RE.search(materials)
    base = _amount(base_match.group(1)) if base_match else None

    cap_match = _PENALTY_CAP_RE.search(materials)
    if cap_match and base:
        cap_pct = _amount(cap_match.group(2))
        if cap_pct is not None:
            limit = base * cap_pct / 100
            if claimed > limit + 1:
                return [
                    ClaimFinding(
                        kind="PENALTY_EXCEEDS_LIMIT",
                        severity="HIGH",
                        reason=(
                            f"неустойка {claimed:.0f} руб. превышает "
                            f"договорный лимит {cap_pct:g}% от {base:.0f} руб. "
                            f"= {limit:.0f} руб."
                        ),
                        quote=cap_match.group(0)[:200],
                    )
                ]

    rate_match = _PENALTY_RATE_RE.search(materials)
    due_match = _WORK_DUE_RE.search(materials)
    if rate_match and due_match and base:
        rate = _amount(rate_match.group(1))
        due = _date(due_match.group(1))
        moment = today or date.today()
        if rate is not None and due is not None and moment > due:
            days = (moment - due).days
            expected = base * rate / 100 * days
            if claimed > expected * 1.3 + 1:
                return [
                    ClaimFinding(
                        kind="PENALTY_MISCALCULATED",
                        severity="MEDIUM",
                        reason=(
                            f"неустойка {claimed:.0f} руб. больше расчёта по "
                            f"договору: {base:.0f} × {rate:g}% × {days} дн. "
                            f"(с {due:%d.%m.%Y}) = {expected:.0f} руб. — "
                            "проверьте период и базу"
                        ),
                        quote=rate_match.group(0)[:200],
                    )
                ]

    # Ставка в иске без договорного основания: 3% в день для
    # потребительского спора — это не расчёт, а завышение. По ст. 28 ЗПП
    # неустойка 1% в день; договорной ставки в материалах нет.
    claimed_rate_match = _CLAIMED_RATE_RE.search(request) or _CLAIMED_RATE_RE.search(
        draft_text or ""
    )
    if claimed_rate_match and not _CONTRACT_RATE_RE.search(materials):
        claimed_rate = _amount(claimed_rate_match.group(1))
        if claimed_rate is not None and claimed_rate > 1:
            return [
                ClaimFinding(
                    kind="PENALTY_MISCALCULATED",
                    severity="MEDIUM",
                    reason=(
                        f"в иске ставка неустойки {claimed_rate:g}% в день, "
                        "а договорного основания в материалах нет: для "
                        "потребительского спора ст. 28 ЗПП — 1% в день, "
                        "пересчитайте неустойку"
                    ),
                    quote=claimed_rate_match.group(0)[:200],
                )
            ]
    return []
