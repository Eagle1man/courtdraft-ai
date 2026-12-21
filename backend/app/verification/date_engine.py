"""Расчёт процессуальных и материальных сроков по делу.

Раньше дата обращения угадывалась по «сегодняшнему дню», и проверка
давности молчала. Здесь дата подачи — явный вход (поле дела), а результат
всегда содержит причину и source-признак: если данных не хватает, модуль
возвращает CANNOT_VERIFY_LIMITATION вместо тишины.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class DateFinding:
    kind: str  # LIMITATION_EXPIRED | CANNOT_VERIFY_LIMITATION
    severity: str  # HIGH | MEDIUM
    reason: str
    quote: str = ""


_RU_DATE = r"(\d{1,2}\.\d{1,2}\.\d{4})"
_DISMISSAL_RE = re.compile(rf"уволен[^\n]{{0,30}}?{_RU_DATE}", re.IGNORECASE)
_DTP_RE = re.compile(rf"(?:ДТП|происшеств)[^\n]{{0,40}}?{_RU_DATE}", re.IGNORECASE)
_RETURN_RE = re.compile(
    rf"(?:срок\s+возврата|обязуюсь\s+вернуть|вернуть)[^\n]{{0,60}}?{_RU_DATE}",
    re.IGNORECASE,
)
_PURCHASE_RE = re.compile(
    rf"(?:приобрёл|приобрел|купил|кассовый\s+чек[^\n]{{0,20}}?от)[^\n]{{0,40}}?{_RU_DATE}",
    re.IGNORECASE,
)
_DISCOVERY_RE = re.compile(
    rf"(?:выш(?:ел|ла|ло)\s+из\s+строя|выявлен|обнаружен|недостаток)[^\n]{{0,40}}?{_RU_DATE}",
    re.IGNORECASE,
)
_ANY_DATE_RE = re.compile(_RU_DATE)


def _parse(raw: str) -> date | None:
    try:
        return date(int(raw[6:10]), int(raw[3:5]), int(raw[0:2]))
    except (ValueError, IndexError):
        return None


def _first(pattern: re.Pattern[str], *texts: str) -> tuple[date | None, str]:
    for text in texts:
        match = pattern.search(text or "")
        if match:
            parsed = _parse(match.group(1))
            if parsed is not None:
                return parsed, match.group(0).strip()
    return None, ""


def _plus_years(value: date, years: int) -> date:
    try:
        return value.replace(year=value.year + years)
    except ValueError:  # 29 февраля
        return value.replace(year=value.year + years, day=28)


def _expired(
    start: date | None, filing: date, years: int, reason: str, quote: str
) -> DateFinding | None:
    if start is None:
        return None
    deadline = _plus_years(start, years)
    if filing <= deadline:
        return None
    return DateFinding(
        kind="LIMITATION_EXPIRED",
        severity="HIGH",
        reason=(
            f"{reason}: {start:%d.%m.%Y} + {years} г. = "
            f"{deadline:%d.%m.%Y}, иск от {filing:%d.%m.%Y}"
        ),
        quote=quote[:200],
    )


def check_limitation(
    filing_date: date | None,
    claim_text: str,
    materials_text: str,
    category: str = "",
    today: date | None = None,
) -> list[DateFinding]:
    """Проверить сроки по делу.

    Возвращает находки и для «не могу проверить» — это принципиально:
    отсутствие даты подачи не должно выглядеть как «нарушений нет».
    """
    blob = f"{claim_text or ''}\n{materials_text or ''}"
    findings: list[DateFinding] = []

    # 1. Трудовой спор: 1 месяц на обжалование увольнения (ст. 392 ТК РФ).
    dismissal, quote = _first(_DISMISSAL_RE, claim_text, materials_text)
    if dismissal is not None:
        if filing_date is None:
            findings.append(
                DateFinding(
                    kind="CANNOT_VERIFY_LIMITATION",
                    severity="MEDIUM",
                    reason=(
                        f"увольнение {dismissal:%d.%m.%Y}, но дата подачи иска "
                        "неизвестна — проверьте месячный срок по ст. 392 ТК РФ"
                    ),
                    quote=quote,
                )
            )
        elif filing_date > dismissal + timedelta(days=31):
            findings.append(
                DateFinding(
                    kind="LIMITATION_EXPIRED",
                    severity="HIGH",
                    reason=(
                        f"увольнение {dismissal:%d.%m.%Y}, иск подан "
                        f"{filing_date:%d.%m.%Y}: пропущен 1-месячный срок "
                        "обжалования (ст. 392 ТК РФ)"
                    ),
                    quote=quote,
                )
            )

    # 2. ДТП и общий трёхлетний срок (ст. 196 ГК РФ).
    accident, quote = _first(_DTP_RE, claim_text, materials_text)
    if accident is not None:
        if filing_date is None:
            findings.append(
                DateFinding(
                    kind="CANNOT_VERIFY_LIMITATION",
                    severity="MEDIUM",
                    reason=(
                        f" ДТП {accident:%d.%m.%Y}, но дата подачи неизвестна — "
                        "проверьте трёхлетний срок (ст. 196 ГК РФ)"
                    ),
                    quote=quote,
                )
            )
        else:
            found = _expired(
                accident, filing_date, 3, "срок исковой давности по ДТП (ст. 196 ГК РФ)", quote
            )
            if found:
                findings.append(found)

    # 3. Заём: срок возврата + 3 года.
    due, quote = _first(_RETURN_RE, materials_text, claim_text)
    if due is not None and filing_date is not None:
        found = _expired(due, filing_date, 3, "срок исковой давности по займу", quote)
        if found:
            findings.append(found)

    # 4. Потребительский спор: гарантия 2 года и дата обнаружения.
    if "потребител" in blob.lower() or "зпп" in blob.lower():
        purchase, purchase_quote = _first(_PURCHASE_RE, claim_text, materials_text)
        discovery, discovery_quote = _first(_DISCOVERY_RE, claim_text)
        if purchase is not None and discovery is not None and discovery > _plus_years(purchase, 2):
            findings.append(
                DateFinding(
                    kind="LIMITATION_EXPIRED",
                    severity="MEDIUM",
                    reason=(
                        f"товар куплен {purchase:%d.%m.%Y}, недостаток обнаружен "
                        f"{discovery:%d.%m.%Y} — гарантийный срок 2 года истёк; "
                        "по ст. 19 ЗПП нужны доказательства возникновения "
                        "недостатка до передачи товара"
                    ),
                    quote=discovery_quote or purchase_quote,
                )
            )

    # 5. Даты есть, а подачи нет — честно сообщаем о невозможности проверки.
    if filing_date is None and not findings:
        parsed_dates = [_parse(m.group(1)) for m in _ANY_DATE_RE.finditer(blob)]
        valid_dates = [item for item in parsed_dates if item is not None]
        if valid_dates and (today or date.today()) > _plus_years(min(valid_dates), 3):
            findings.append(
                DateFinding(
                    kind="CANNOT_VERIFY_LIMITATION",
                    severity="MEDIUM",
                    reason=(
                        "в материалах есть даты событий, но дата подачи иска "
                        "не указана — сроки проверить нельзя"
                    ),
                    quote="",
                )
            )
    return findings
