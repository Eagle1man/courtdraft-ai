"""Проверки резолютивной части: только текст решения и метаданные дела.

Набор задан датасетом tests/data/resol_fixtures.json: каждое правило имеет хотя бы
одну фикстуру с меткой defect и ни одного ложного срабатывания на clean.

Правило без нужных метаданных молчит, а не угадывает: отсутствие данных в тексте
не равно отсутствию факта в деле.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from app.verification.laws import state_fee

# Разбивка только перед заглавной буквой: «…2 000,00 руб. и расходов на …» — одно предложение.
_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[«А-ЯЁ])")
_MONEY = re.compile(r"(\d[\d\s]*[.,]\d{2})\s*руб")
_FEE_TOTAL = re.compile(
    r"(?:(?:а\s+)?всего|итого)\s+"
    r"(?:подлежит\s+взысканию|взыскать|взыскано|взыскан\w*)\s*[:—-]?\s*"
    r"(\d[\d\s]*(?:[.,]\d{1,2})?)\s*(?:руб|₽)",
    re.I,
)
_VYSK = re.compile(r"^взыскать\b", re.I)
# Сумма с обязательной валютой. Копейки не требуются: в проектах
# встречается и «500 000 руб.», и «500 000,00 руб.».
_RUBLE_AMOUNT = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:[ \u00a0\u2009\u202f]\d{3})+|\d+)"
    r"(?:[.,](\d{1,2}))?\s*(?:руб(?:л(?:ей|я|ь))?|₽)",
    re.I,
)
# Признаки того, что сумма относится к расходам, а не к существу иска.
_FEE_CONTEXT = re.compile(r"пошлин|издержк|судебн\w*\s+расход|расход\w*\s+на", re.I)
# Неимущественные суммы, которых нет в цене иска: моральный вред и штраф
# потребителя. Их взыскание сверх цены иска — не арифметическая ошибка.
_NON_PRICE_CONTEXT = re.compile(r"моральн\w*\s+вред|компенсац\w*\s+моральн|штраф", re.I)
# Цена иска — не взысканная сумма: её нельзя складывать с пунктами «Взыскать».
_PRICE_CONTEXT = re.compile(r"цена\s+иска|стоимост\w*\s+иска", re.I)
# Обороты состава суммы: складывать итог и компоненты значило бы считать дважды.
_COMPOSITION = re.compile(r"в\s+том\s+числе|из\s+них|из\s+которых|а\s+всего", re.I)


@dataclass(frozen=True)
class Defect:
    """Одно срабатывание проверки в резолютивной части."""

    id: str
    severity: str
    fragment: str
    reason: str


def sentences(text: str) -> list[str]:
    """Разбивает резолютивную часть на предложения."""
    return [s.strip() for s in _SPLIT.split(text) if s.strip()]


def _amount(value: str) -> float:
    return float(value.replace(" ", "").replace("\u00a0", "").replace(",", "."))


def _kopecks(whole: str, fraction: str | None) -> int:
    """Сумма в копейках без потери точности на обычных рублях и копейках."""
    value = int(re.sub(r"\D", "", whole)) * 100
    if fraction:
        value += int((fraction + "0")[:2])
    return value


def _fmt_rubles(value: float) -> str:
    """Сумма для текста замечания: «500 000.00 руб.» с разрядами."""
    return f"{value:,.2f}".replace(",", " ") + " руб."


def _award_amounts(text: str, *, include_fees: bool) -> list[tuple[int, str]]:
    """Суммы в предложениях о взыскании: (копейки, фрагмент).

    Учитываются только явные суммы с валютой («руб», «рублей», «₽»).
    Сумма возле слов о пошлине или расходах пропускается: это не
    взыскание по существу иска. Сумма возле «цены иска» тоже: это
    реквизит расчёта, а не присуждённая сумма.
    """
    found: list[tuple[int, str]] = []
    for sentence in sentences(text):
        if not re.search(r"\bвзыскать\b|\bвзыскано\b|\bвзыскивается\b", sentence, re.I):
            continue
        # Строка итога — не отдельный пункт взыскания: иначе её сумма
        # сложится с теми же пунктами, из которых она состоит.
        if _FEE_TOTAL.search(sentence):
            continue
        for match in _RUBLE_AMOUNT.finditer(sentence):
            context = sentence[max(0, match.start() - 45) : match.end() + 25]
            if _PRICE_CONTEXT.search(context):
                continue
            if not include_fees and _FEE_CONTEXT.search(context):
                continue
            if not include_fees and _NON_PRICE_CONTEXT.search(context):
                continue
            found.append((_kopecks(match.group(1), match.group(2)), match.group(0)))
    return found


def _is_determination(text: str, meta: Mapping[str, Any]) -> bool:
    if meta.get("is_determination"):
        return True
    head = (text or "").lstrip()[:120].upper()
    return head.startswith("ОПРЕДЕЛИЛ")


def _no_costs(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 1: распределение госпошлины и судебных издержек отсутствует."""
    if _is_determination(text, meta):
        # Для процессуальных определений вопрос расходов решается по
        # основаниям и не всегда отражается отдельным пунктом как в решении.
        return []
    if re.search(r"пошлин|судебн\w*\s*расход|издержк", text, re.I):
        return []
    return [
        Defect(
            "RESOL_NO_COSTS",
            "HIGH",
            "",
            "нет пункта о распределении государственной пошлины и судебных издержек",
        )
    ]


# Связки, которыми пошлина и иные издержки свалены в один пункт.
_MERGE_LINK = re.compile(
    r"состоящие из|а всего|в том числе|и расход\w* на|и судебн\w* издержк",
    re.I,
)


def _costs_merged(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 2: госпошлина и иные издержки в одном пункте, а не раздельно."""
    out: list[Defect] = []
    for s in sentences(text):
        if not _VYSK.search(s):
            continue
        if not re.search(r"пошлин", s, re.I):
            continue
        if not re.search(r"представител|экспертиз|издержк", s, re.I):
            continue
        if _MERGE_LINK.search(s):
            out.append(
                Defect(
                    "RESOL_COSTS_MERGED",
                    "MEDIUM",
                    s[:120],
                    "госпошлина и иные издержки объединены в одном пункте",
                )
            )
    return out


def _total_mismatch(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 3: строка «Всего» не равна сумме пунктов резолютивной части.

    Итог сверяется с двумя наборами составляющих: со всеми пунктами
    «Взыскать» и только с суммами по существу (без пошлины и издержек).
    Совпадение хотя бы с одним набором — не дефект: в практике итог
    включает расходы не всегда, и ложное срабатывание здесь дороже
    пропуска.
    """
    m = _FEE_TOTAL.search(text)
    if not m:
        return []
    total = _amount(m.group(1))
    with_fees = sum(amount for amount, _ in _award_amounts(text, include_fees=True)) / 100
    without_fees = sum(amount for amount, _ in _award_amounts(text, include_fees=False)) / 100
    if abs(with_fees - total) <= 0.011 or abs(without_fees - total) <= 0.011:
        return []
    return [
        Defect(
            "RESOL_TOTAL_MISMATCH",
            "HIGH",
            m.group(0),
            f"итог {_fmt_rubles(total)} не сходится с составляющими: "
            f"с расходами {_fmt_rubles(with_fees)}, без расходов {_fmt_rubles(without_fees)}.",
        )
    ]


def _award_exceeds_claim(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 23: взыскано больше, чем истец просил.

    Сумма взыскания по существу (без пошлины и издержек) сравнивается с
    ценой иска из материалов. Правило молчит, если цена иска неизвестна:
    отсутствие данных в пакете не равно отсутствию требования.

    Складывать пункты можно не всегда: при оборотах «в том числе»,
    «из них» итог и компоненты пересекаются. Тогда проверяется только
    каждая сумма по отдельности — одиночное взыскание больше цены иска
    всё равно доказывает превышение, а сумма пересекающихся частей нет.
    """
    claim = meta.get("claim_price")
    if claim is None:
        return []
    try:
        claim_amount = float(claim)
    except (TypeError, ValueError):
        return []
    if claim_amount <= 0:
        return []

    awards = _award_amounts(text, include_fees=False)
    if not awards:
        return []

    total = sum(amount for amount, _ in awards) / 100
    single = max((amount for amount, _ in awards), default=0) / 100
    composed = bool(_COMPOSITION.search(text))
    exceeded = single > claim_amount + 0.011 or (not composed and total > claim_amount + 0.011)
    if not exceeded:
        return []

    fragments: list[str] = []
    for amount, raw in awards:
        if amount / 100 > claim_amount + 0.011:
            fragments.append(raw)
    fragment = "; ".join(dict.fromkeys(fragments)) or "; ".join(
        raw for _, raw in awards
    )
    return [
        Defect(
            "RESOL_AWARD_EXCEEDS_CLAIM",
            "HIGH",
            fragment[:200],
            f"в резолютивной части взыскано {_fmt_rubles(total)}, а в иске "
            f"заявлено {_fmt_rubles(claim_amount)} — суд не может взыскать "
            "больше заявленного",
        )
    ]


def _no_amount(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 4: имущественное требование без определённой суммы."""
    out: list[Defect] = []
    for s in sentences(text):
        if not re.search(r"в размере", s, re.I):
            continue
        if not re.search(r"подлежащем определению|подлежит установлению", s, re.I):
            continue
        if _MONEY.search(s):
            continue
        out.append(Defect("RESOL_NO_AMOUNT", "HIGH", s[:120], "размер требования не определён"))
    return out


def _fully_partially(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 5: «удовлетворить полностью» вместе с отказом в остальной части."""
    if not re.search(r"удовлетворить полностью", text, re.I):
        return []
    if not re.search(r"в остальной части", text, re.I) or not re.search(r"отказать", text, re.I):
        return []
    return [
        Defect(
            "RESOL_FULLY_PARTIALLY",
            "HIGH",
            "",
            "полное удовлетворение совмещено с отказом в остальной части",
        )
    ]


def _partial_without_denial(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 22: частичное удовлетворение без отказа в остальной части.

    Проверка 5 ловит противоречие («полностью» вместе с отказом), эта —
    вторую сторону той же ошибки R02: суд удовлетворил требования
    частично, но не сказал, что в остальной части отказано, и проект
    остался без ясного исхода по неудовлетворённой части.
    """
    if not re.search(
        r"(удовлетвор\w+[^\n.]{0,80}частично|частичн\w+[^\n.]{0,80}удовлетвор)",
        text,
        re.I,
    ):
        return []
    if re.search(r"остальной части", text, re.I) and re.search(r"отказать", text, re.I):
        return []
    return [
        Defect(
            "RESOL_PARTIAL_NO_DENIAL",
            "HIGH",
            "",
            "удовлетворение частичное, а в резолютивной нет отказа "
            "в удовлетворении остальной части иска (R02)",
        )
    ]


Rule = Callable[[str, Mapping[str, Any]], list[Defect]]

# ── Пачка 2: стороны ───────────────────────────────────────────────────────
_PARTY_ORG = r"(?:ООО|АО|ПАО|ЗАО|ГУП|МУП)\s+«[^»]+»"
_PARTY_IP = r"ИП\s+[А-ЯЁ][а-яё-]+(?:\s+[А-ЯЁ][а-яё-]+){0,2}"
_PARTY_NAME = r"[А-ЯЁ][а-яё-]+\s+[А-ЯЁ][а-яё-]+(?:\s+[А-ЯЁ][а-яё-]+){1,2}"
_PARTY = rf"(?:{_PARTY_ORG}|{_PARTY_IP}|{_PARTY_NAME})"
_RECIPIENT = re.compile(rf"в пользу\s+({_PARTY})")
_DEBTOR = re.compile(rf"взыскать\s+с\s+({_PARTY})", re.I)
_ID = re.compile(r"ИНН|ОГРНИП|ОГРН|СНИЛС|паспорт|свидетельств|водит", re.I)
_SIDE_STOP = re.compile(r"\s+в\s+|\s+и\s+|\s+доход\b|[,.;]")
_COSTS = re.compile(r"пошлин|расход|издержк|бюджет", re.I)


def _identified(s: str, start: int) -> bool:
    """Есть ли идентификатор у стороны сразу после имени.

    Идентификатор обычно стоит после запятой («Иванов Иван Иванович,
    СНИЛС …»), а `_window` обрывается на запятой, чтобы не захватить
    следующую сторону. Поэтому дополнительно просматриваем короткий
    хвост до следующего взыскания или смены стороны.
    """
    if _ID.search(_window(s, start)):
        return True
    tail = s[start : start + 120]
    tail = re.split(r"\s(?:в\s+пользу|взыскать)\b", tail, maxsplit=1)[0]
    return bool(_ID.search(tail))


def _window(s: str, start: int) -> str:
    """Текст между концом имени стороны и ближайшим концом этой конструкции."""
    m = _SIDE_STOP.search(s, start)
    return s[start : m.start()] if m else s[start:]


def _no_whom(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 6: взыскание без указания, с кого и в чью пользу."""
    out: list[Defect] = []
    for s in sentences(text):
        if not _VYSK.search(s) or _COSTS.search(s):
            continue
        if _RECIPIENT.search(s) or re.search(r"в\s+доход\b|\bс\s+[«А-ЯЁ]", s):
            continue
        out.append(
            Defect("RESOL_NO_WHOM", "HIGH", s[:120], "не указано, с кого и в чью пользу взыскание")
        )
    return out


def _is_org_party(party: str) -> bool:
    """Организация/ИП: для них в резолютиве ожидаем ИНН/ОГРН."""
    return bool(re.match(r"^(?:ООО|АО|ПАО|ЗАО|ОАО|ИП)\b", party.strip(), re.I))


def _surname(party: str) -> str:
    """Фамилия физлица (первое слово) для проверки однофамильцев."""
    parts = party.strip().split()
    return parts[0].lower() if parts else ""


def _person_names(text: str) -> list[str]:
    """Физлица (ФИО), упомянутые как стороны в резолютиве."""
    names: list[str] = []
    seen: set[str] = set()
    for s in sentences(text):
        for pattern in (_DEBTOR, _RECIPIENT):
            for m in pattern.finditer(s):
                party = m.group(1).strip()
                if _is_org_party(party):
                    continue
                key = " ".join(party.lower().split())
                if key in seen:
                    continue
                seen.add(key)
                names.append(party)
    return names


def _has_same_surname_ambiguity(party: str, persons: list[str]) -> bool:
    """Есть ли в тексте другое физлицо с той же фамилией."""
    surname = _surname(party)
    if not surname:
        return False
    party_key = " ".join(party.lower().split())
    for other in persons:
        other_key = " ".join(other.lower().split())
        if other_key == party_key:
            continue
        if _surname(other) == surname:
            return True
    return False


def _no_id(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверка 9: у стороны рядом с именем нет идентификатора.

    Для физлиц в резолютивной части достаточно ФИО; отдельный идентификатор
    (паспорт/СНИЛС и т.п.) нужен только при неоднозначности однофамильцев.
    Для организаций и ИП идентификатор обязателен (ИНН/ОГРН/ОГРНИП).
    """
    out: list[Defect] = []
    seen: set[str] = set()
    persons = _person_names(text)
    for s in sentences(text):
        for pattern in (_DEBTOR, _RECIPIENT):
            for m in pattern.finditer(s):
                party = m.group(1)
                # Одну и ту же сторону выносим в первую точку взыскания:
                # без дедупликации обращается шесть одинаковых замечаний на
                # двадцать строк, и полезное замечание тонет в шуме.
                key = " ".join(party.lower().split())
                if key in seen:
                    continue
                if _identified(s, m.end()):
                    continue
                if _is_org_party(party):
                    # Организация/ИП: нужен ИНН/ОГРН.
                    pass
                else:
                    # Физлицо: без идентификатора допустимо, если нет однофамильцев.
                    if not _has_same_surname_ambiguity(party, persons):
                        continue
                seen.add(key)
                out.append(
                    Defect(
                        "RESOL_NO_ID",
                        "MEDIUM",
                        party,
                        "у стороны рядом с именем нет ИНН/ОГРН/паспорта",
                    )
                )
    return out


def _no_shares(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 10: несколько ответчиков в одном взыскании без долей и без солидарности."""
    out: list[Defect] = []
    for s in sentences(text):
        if not _VYSK.search(s) or re.search(r"солидарн", s, re.I):
            continue
        m = _DEBTOR.search(s)
        if not m:
            continue
        seg = s[m.start() :]
        seg = re.split(r" в пользу | в доход ", seg, maxsplit=1)[0]
        # «и» внутри названия (ООО «Кузьмин и партнёры») соединением сторон не является.
        seg = re.sub(r"«[^»]*»", "", seg)
        if re.search(r"\sи\s+[«А-ЯЁ]", seg) and not re.search(r"дол|1/\d", seg):
            out.append(
                Defect(
                    "RESOL_NO_SHARES",
                    "HIGH",
                    seg[:120],
                    "несколько ответчиков без солидарной ответственности или долей",
                )
            )
    return out


# ── Пачка 3: форма и сроки ────────────────────────────────────────────────


def _no_appeal(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 7: в резолютивной части нет порядка и срока обжалования."""
    if re.search(r"обжалован|частн\w*\s+жалоб", text, re.I):
        return []
    if _is_determination(text, meta):
        # Для определений порядок обжалования (частная жалоба) зависит от
        # вида и инстанции; отсутствие стандартной фразы для решения не
        # считаем безусловным дефектом.
        return []
    return [Defect("RESOL_NO_APPEAL", "HIGH", "", "не указан порядок и срок обжалования")]


def _appeal_order(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 21: порядок обжалования не подходит под суд и производство.

    Срок и инстанция обжалования зависят от того, кто и как рассмат­ривал
    дело: мировой судья отправляет жалобу в районный суд (ст. 320.1 ГПК
    РФ), упрощённый порядок даёт 15 дней вместо месяца (ст. 232.4 ГПК
    РФ). Правило молчит, когда пункта об обжаловании вовсе нет — это
    ловит RESOL_NO_APPEAL, и правило не должно повторяться.
    """
    if not re.search(r"обжалован", text, re.I):
        return []
    out: list[Defect] = []
    if meta.get("world_court") and not re.search(r"район\w*\s+суд", text, re.I):
        out.append(
            Defect(
                "RESOL_APPEAL_COURT",
                "MEDIUM",
                "",
                "дело рассматривал мировой судья, а инстанция обжалования не "
                "названа: жалоба подаётся в районный суд (ст. 320.1 ГПК РФ)",
            )
        )
    if meta.get("simplified") and re.search(r"в течение\s+месяц", text, re.I):
        out.append(
            Defect(
                "RESOL_APPEAL_TERM",
                "MEDIUM",
                "",
                "в упрощённом порядке апелляционная жалоба подаётся в течение "
                "15 дней со дня вынесения решения (ст. 232.4 ГПК РФ), "
                "в тексте указан месяц",
            )
        )
    return out


def _no_motivated(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 8: указан мировой судья, но нет блока 3/15 дней (ч. 4 ст. 199 ГПК)."""
    if _is_determination(text, meta):
        return []
    if not re.search(r"миров\w*\s+судь", text, re.I):
        return []
    have_all = (
        re.search(r"мотивированн", text, re.I)
        and re.search(r"тр[её]х\s+дней", text, re.I)
        and re.search(r"пятнадцати", text, re.I)
    )
    if have_all:
        return []
    return [
        Defect(
            "RESOL_NO_MOTIVATED",
            "MEDIUM",
            "",
            "нет блока о подаче заявления о мотивированном решении (3/15 дней)",
        )
    ]


def _no_immediate(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 11: решения по ст. 211 ГПК без фразы о немедленном исполнении."""
    if re.search(r"немедленному исполнению", text, re.I):
        return []
    for s in sentences(text):
        is_alimony = re.search(r"алимент", s, re.I)
        is_wage = bool(
            re.search(r"заработн\w*\s+плат", s, re.I)
            and re.search(r"за\s+три\s+месяца|тр[её]х\s+месяцев", s, re.I)
        )
        is_reinstate = bool(
            re.search(r"восстанов", s, re.I) and re.search(r"на\s+работ", s, re.I)
        )
        if is_alimony or is_wage or is_reinstate:
            return [
                Defect(
                    "RESOL_NO_IMMEDIATE",
                    "HIGH",
                    s[:120],
                    "решение по ст. 211 ГПК без указания на немедленное исполнение",
                )
            ]
    return []


def _no_deadline(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 13: обязательство без срока (дата в договоре сроком не считается)."""
    out: list[Defect] = []
    for s in sentences(text):
        if not re.search(r"обязать", s, re.I):
            continue
        has_term = re.search(
            r"немедленн|в\s+течение[^.!?]*(?:дн\w*|дес\w*|мес\w*|год)|до\s+\d{2}\.\d{2}\.\d{4}",
            s,
            re.I,
        )
        if not has_term:
            out.append(Defect("RESOL_NO_DEADLINE", "MEDIUM", s[:120], "не указан срок исполнения"))
    return out


def _no_property_value(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 12: обязать передать/изъять имущество без указания его стоимости."""
    out: list[Defect] = []
    for s in sentences(text):
        if not re.search(r"обязать", s, re.I) or not re.search(r"передать|изъять", s, re.I):
            continue
        if not re.search(r"стоимост", s, re.I):
            out.append(
                Defect(
                    "RESOL_NO_PROPERTY_VALUE",
                    "MEDIUM",
                    s[:120],
                    "не указана стоимость передаваемого (изымаемого) имущества",
                )
            )
    return out


def _zaochno_no_otmena(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 19: заочное решение без блока об отмене (7 дней со дня вручения)."""
    if not meta.get("default_judgment"):
        return []
    for s in sentences(text):
        if not re.search(r"отмен", s, re.I):
            continue
        if re.search(r"семь|семи|\b7\b", s, re.I) and re.search(r"вручен", s, re.I):
            return []
    return [
        Defect(
            "RESOL_ZAOCHNO_NO_OTMENA_ORDER",
            "HIGH",
            "",
            "нет блока о праве ответчика на отмену заочного решения в семидневный срок",
        )
    ]


def _alimony_indexation(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 20: алименты в твёрдой сумме без порядка индексации (п. 1 ст. 117 СК)."""
    if not re.search(r"алимент", text, re.I) or not re.search(r"тв[её]рд", text, re.I):
        return []
    if re.search(r"индексац", text, re.I):
        return []
    return [
        Defect(
            "RESOL_ALIMONY_NO_INDEXATION",
            "HIGH",
            "",
            "алименты в твёрдой сумме без порядка их индексации",
        )
    ]


def _alimony_period(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 21: не указан период алиментов — начиная с чего и до какого срока."""
    if not re.search(r"алимент", text, re.I):
        return []
    start = re.search(r"начиная\s+с|с\s+момента\s+обращения|с\s+момента\s+подачи", text, re.I)
    end = re.search(r"до\s+совершеннолетия|до\s+достижения", text, re.I)
    if start and end:
        return []
    return [
        Defect(
            "RESOL_ALIMONY_NO_PERIOD",
            "HIGH",
            "",
            "не указан период: начиная с какого момента и до какого срока",
        )
    ]


# ── Пачка 4: пропорция, льготы, мотивировка ───────────────────────────────
_MOTIVATION_MARKERS = re.compile(
    r"поскольку|так\s+как|в\s+связи\s+с\s+тем,\s+что|исходя\s+из",
    re.I,
)
# В должнике бывает указан идентификатор — «(СНИЛС: …)», его надо отбросить.
_FEE_ID = re.compile(r"\s*\([^)]*\)\s*$")
_FEE_FROM = re.compile(
    r"взыскать\s+с\s+(.*?)(?:\s+в\s+доход|\s+в\s+пользу|\s+государственную\s+пошлину|\s+расход)",
    re.I,
)


def _no_consumer_fine(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 14: потребительский спор без штрафа (п. 6 ст. 13 ЗоЗПП)."""
    if not meta.get("consumer_case"):
        return []
    if not re.search(r"товар|услуг", text, re.I) or "в пользу" not in text:
        return []
    if re.search(r"штраф", text, re.I):
        return []
    return [
        Defect(
            "RESOL_NO_CONSUMER_FINE",
            "HIGH",
            "",
            "по делу о правах потребителя не взыскан штраф по п. 6 ст. 13 ЗоЗПП",
        )
    ]


def _proportion_non_property(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 15: пропорциональное деление взято по неимущественным требованиям."""
    if not re.search(r"пропорциональн", text, re.I):
        return []
    if not re.search(r"моральн", text, re.I) or not re.search(r"вред", text, re.I):
        return []
    return [
        Defect(
            "RESOL_PROPORTION_NON_PROPERTY",
            "HIGH",
            "",
            "пропорциональное деление применено к моральному вреду (неимущественному требованию)",
        )
    ]


def _proportion_reduced(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 16: пропорциональность взята по мотиву снижения по ст. 333 ГК РФ."""
    if not re.search(r"пропорциональн", text, re.I):
        return []
    if not re.search(r"ст\.\s*333|333\s+ГК", text, re.I):
        return []
    return [
        Defect(
            "RESOL_PROPORTION_REDUCED",
            "HIGH",
            "",
            "пропорция отнесена к снижению неустойки по ст. 333 ГК РФ",
        )
    ]


def _fee_from_exempt(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 17: пошлина взыскана с льготного истца (ст. 333.36 НК РФ)."""
    if not meta.get("claimant_exempt"):
        return []
    recipients = {m.group(1).strip() for m in _RECIPIENT.finditer(text)}
    out: list[Defect] = []
    for s in sentences(text):
        if not _VYSK.search(s) or not re.search(r"пошлин", s, re.I):
            continue
        m = _FEE_FROM.search(s)
        debtor = _FEE_ID.sub("", m.group(1)).strip() if m else ""
        if debtor and debtor in recipients:
            out.append(
                Defect(
                    "RESOL_FEE_FROM_EXEMPT",
                    "HIGH",
                    s[:120],
                    "госпошлина взыскана с истца, имеющего льготу по ст. 333.36 НК РФ",
                )
            )
    return out


def _motivation_in_operative(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 18: в резолютивную часть перенесена мотивировка (ч. 4 ст. 198 ГПК)."""
    out: list[Defect] = []
    for s in sentences(text):
        if not _VYSK.search(s):
            continue
        if _MOTIVATION_MARKERS.search(s):
            out.append(
                Defect(
                    "RESOL_MOTIVATION_IN_OPERATIVE",
                    "MEDIUM",
                    s[:120],
                    "мотивировка в резолютивной части",
                )
            )
    return out


# ── Пачка 5: пошлина по материалам дела ───────────────────────────────────
#: Допуск в рубль — тот же, что у сверки пошлины в engine.py.
_FEE_TOLERANCE = 1.0
#: Даты-представители редакций: определяют, чьей сеткой уплачена пошлина.
_FEE_EDITIONS: tuple[tuple[str, date], ...] = (
    ("редакцией до 29.01.2010", date(2005, 1, 1)),
    ("редакцией от 29.01.2010 до 08.09.2024", date(2020, 1, 1)),
    ("редакцией с 09.09.2024", date(2025, 1, 1)),
)


def _wrong_fee_edition(text: str, meta: Mapping[str, Any]) -> list[Defect]:
    """Проверки 22: пошлина уплачена по редакции ст. 333.19, не действовавшей на дату подачи.

    Метаданные обязательны: без даты подачи, цены иска и уплаченной суммы
    проверка молчит. Расхождение, не сходящееся ни с одной редакцией, — это
    арифметика, а не неверная редакция, и оно тоже молчит.
    """
    claim_date = meta.get("claim_date") or meta.get("filing_date")
    claim_price = meta.get("claim_price")
    paid = meta.get("paid_fee")
    if not claim_date or claim_price is None or paid is None:
        return []
    try:
        on = date.fromisoformat(str(claim_date)[:10])
        price = float(claim_price)
        paid_fee = float(paid)
    except (TypeError, ValueError):
        return []
    expected = state_fee(price, on)
    if abs(expected - paid_fee) <= _FEE_TOLERANCE:
        return []
    for label, moment in _FEE_EDITIONS:
        if abs(state_fee(price, moment) - paid_fee) <= _FEE_TOLERANCE:
            return [
                Defect(
                    "RESOL_WRONG_FEE_EDITION",
                    "HIGH",
                    f"{paid_fee:.2f} руб. при цене иска {price:.2f} руб. на {on.isoformat()}",
                    f"сумма сходится с {label}, но на дату подачи действовала другая "
                    f"(расчёт {expected:.2f} руб.)",
                )
            ]
    return []


RULES: list[Rule] = [
    _no_costs,
    _costs_merged,
    _total_mismatch,
    _award_exceeds_claim,
    _no_amount,
    _fully_partially,
    _partial_without_denial,
    _no_whom,
    _no_id,
    _no_shares,
    _no_appeal,
    _appeal_order,
    _no_motivated,
    _no_immediate,
    _no_deadline,
    _no_property_value,
    _zaochno_no_otmena,
    _alimony_indexation,
    _alimony_period,
    _no_consumer_fine,
    _proportion_non_property,
    _proportion_reduced,
    _fee_from_exempt,
    _motivation_in_operative,
    _wrong_fee_edition,
]


def check_resolution(text: str, meta: Mapping[str, Any] | None = None) -> list[Defect]:
    """Возвращает все срабатывания проверок для текста резолютивной части."""
    data: Mapping[str, Any] = meta or {}
    out: list[Defect] = []
    for rule in RULES:
        out.extend(rule(text, data))
    return out
