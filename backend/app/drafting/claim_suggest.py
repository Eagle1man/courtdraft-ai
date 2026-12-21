"""Автозаполнение данных искового заявления из материалов дела.

Детерминированное извлечение без вызова модели: использует тексты
документов, пакет доказательств и уже имеющиеся экстракторы. Ничего
не придумывает — каждое значение помечается источником, а то, чего в
материалах нет, возвращается отдельным списком «дозаполните».
"""

from __future__ import annotations

import re
from typing import Any

from app.agents.evidence_pack import build_evidence_pack
from app.drafting.requirements import extract_requirements
from app.drafting.totals import total_from_texts
from app.ingestion.case_card import extract_case_card
from app.models.entities import Case, CaseDocument

# ── Утилиты ──────────────────────────────────────────────────────────


def _clean_space(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()


def _short(text: str, limit: int = 280) -> str:
    text = _clean_space(text)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _money_value(value: Any) -> str | int | float | None:
    if value is None:
        return None
    try:
        num = float(value)
        if num.is_integer():
            return int(num)
        return round(num, 2)
    except Exception:
        return _clean_space(str(value)) or None


# ── Стороны ──────────────────────────────────────────────────────────

_ROLE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "plaintiff",
        re.compile(
            r"(?:^|\n)\s*(?:Истец|Взыскатель|Заявитель)\s*[:\-–—]\s*(.+?)"
            r"(?=\n\s*(?:Ответчик|Должник|Заинтересованное лицо|Третье лицо|"
            r"Представитель\s+ответчика|Представитель\s+истца|Цена\s+иска|"
            r"Государственная\s+пошлина|Госпошлина|Приложени[ея])\s*[:\-–—]?"
            r"|\n\s*(?:Прошу|Исковое\s+заявление)\b|\Z)",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        "defendant",
        re.compile(
            r"(?:^|\n)\s*(?:Ответчик|Должник)\s*[:\-–—]\s*(.+?)"
            r"(?=\n\s*(?:Истец|Взыскатель|Заявитель|Третье лицо|Заинтересованное лицо|"
            r"Представитель\s+ответчика|Представитель\s+истца|Цена\s+иска|"
            r"Государственная\s+пошлина|Госпошлина|Приложени[ея])\s*[:\-–—]?"
            r"|\n\s*(?:Прошу|Исковое\s+заявление)\b|\Z)",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
)


def _split_party_block(raw: str) -> dict[str, str]:
    """Разобрать блок стороны «Имя, адрес/реквизиты…» на имя и адрес."""
    text = _clean_space(raw).strip(" ;,")
    if not text:
        return {"name": "", "address": "", "identifiers": ""}
    # Частый формат: ФИО/название, адрес: ..., ИНН ...
    parts = [p.strip(" ;,") for p in re.split(r"[;\n]+", raw) if p.strip()]
    if not parts:
        parts = [text]
    name = _clean_space(parts[0])
    # Отрезаем адрес/идентификаторы от имени, если они в одной строке
    addr_match = re.search(
        r"(?:адрес(?:\s+места\s+жительства|\s+регистрации|\s+нахождения)?|"
        r"место\s+жительства|место\s+нахождения|зарегистрирован(?:а|ный)?|"
        r"проживающ(?:ий|ая))\s*[:\-–—]?\s*(.+)",
        " ".join(parts[1:]) if len(parts) > 1 else text,
        re.IGNORECASE,
    )
    address = _clean_space(addr_match.group(1)) if addr_match else ""
    if not address and len(parts) > 1:
        address = _clean_space(" ".join(parts[1:]))
    # Если адрес прилип к имени после запятой — пробуем отделить
    if not address and "," in name and len(name) > 50:
        head, tail = name.split(",", 1)
        if re.search(
            r"\b(ул\.?|г\.?|город|просп|пер\.?|д\.|кв\.?|дом|обл\.?)\b", tail, re.IGNORECASE
        ):
            name, address = head.strip(), tail.strip(" ;,")
    identifiers = ""
    inn = re.search(
        r"\b(?:ИНН|ОГРН|ОГРНИП|паспорт)\s*[:\-–—]?\s*[\d\s№N]{5,30}", raw, re.IGNORECASE
    )
    if inn:
        identifiers = _clean_space(inn.group(0))
    return {"name": name, "address": address, "identifiers": identifiers}


def _parties_from_pack(
    pack: Any, documents: list[CaseDocument]
) -> tuple[dict[str, str], dict[str, str], list[dict[str, str]]]:
    plaintiff: dict[str, str] = {"name": "", "address": "", "identifiers": ""}
    defendant: dict[str, str] = {"name": "", "address": "", "identifiers": ""}
    sources: list[dict[str, str]] = []

    # 1) pack.participants: "ФИО (истец/ответчик)"
    for entry in getattr(pack, "participants", []) or []:
        m = re.match(r"^(.*?)\s*\((истец|ответчик)\)\s*$", str(entry).strip(), re.IGNORECASE)
        if not m:
            continue
        name, role = _clean_space(m.group(1)), m.group(2).lower()
        if role == "истец" and not plaintiff["name"]:
            plaintiff["name"] = name
            sources.append(
                {"field": "plaintiff.name", "source": "материалы дела", "quote": str(entry)}
            )
        elif role == "ответчик" and not defendant["name"]:
            defendant["name"] = name
            sources.append(
                {"field": "defendant.name", "source": "материалы дела", "quote": str(entry)}
            )

    # 2) явные блоки «Истец: … / Ответчик: …» в текстах документов
    for doc in documents:
        text = doc.text or ""
        if not text.strip():
            continue
        for role, pattern in _ROLE_PATTERNS:
            target = plaintiff if role == "plaintiff" else defendant
            if target.get("name") and target.get("address"):
                continue
            found = pattern.search(text)
            if not found:
                continue
            parsed = _split_party_block(found.group(1)[:700])
            changed = False
            for key in ("name", "address", "identifiers"):
                if parsed.get(key) and not target.get(key):
                    target[key] = parsed[key]
                    changed = True
            if changed:
                sources.append(
                    {
                        "field": f"{role}.name/address",
                        "source": doc.filename,
                        "quote": _short(found.group(1), 180),
                    }
                )

    return plaintiff, defendant, sources


# ── Требования и суммы ───────────────────────────────────────────────

_BASIS_KIND: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("debt", re.compile(r"долг|задолжен|займ|основн\w*\s+долг|сумм\w*\s+займа", re.IGNORECASE)),
    ("penalty", re.compile(r"неусто|штраф|пен[яи]", re.IGNORECASE)),
    ("interest", re.compile(r"процент|395|ст\.?\s*395", re.IGNORECASE)),
    ("damages", re.compile(r"убыт|ущерб|вред", re.IGNORECASE)),
)

_AMOUNT_RE = re.compile(
    r"(\d[\d\s\u00a0]{0,12}(?:[.,]\d{1,2})?)\s*(?:руб(?:л(?:ей|я|ь))?|₽)",
    re.IGNORECASE,
)
_DEMAND_SENT_RE = re.compile(
    r"(?:прошу|взыскать|обязать|признать|расторгнуть)[^.\n]{0,260}?\d[\d\s\u00a0]{0,12}(?:[.,]\d{1,2})?\s*(?:руб(?:л(?:ей|я|ь))?|₽)",
    re.IGNORECASE,
)


def _guess_demand_kind(basis: str, description: str) -> str:
    blob = f"{basis} {description}"
    for kind, pat in _BASIS_KIND:
        if pat.search(blob):
            return kind
    return "other"


def _parse_amount(text: str) -> int | float | None:
    if not text:
        return None
    cleaned = text.replace("\xa0", " ").replace(" ", "").replace(",", ".")
    try:
        num = float(cleaned)
        if num <= 0 or num > 10**12:
            return None
        return int(num) if num.is_integer() else round(num, 2)
    except Exception:
        return None


def _demands_from_texts(
    documents: list[CaseDocument],
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    demands: list[dict[str, Any]] = []
    sources: list[dict[str, str]] = []
    seen: set[tuple[str, int | float]] = set()
    for doc in documents:
        text = doc.text or ""
        if not text.strip():
            continue
        for sent in _DEMAND_SENT_RE.findall(text):
            sent_clean = _clean_space(sent)
            for m in _AMOUNT_RE.finditer(sent):
                amount = _parse_amount(m.group(1))
                if amount is None:
                    continue
                # отсекаем явный мусор: очень маленькие суммы без контекста пошлины/штрафа?
                key = (re.sub(r"\W+", "", sent_clean.lower())[:80], amount)
                if key in seen:
                    continue
                seen.add(key)
                demands.append(
                    {
                        "kind": _guess_demand_kind("", sent_clean),
                        "amount": amount,
                        "description": _short(sent_clean, 260),
                        "basis": "",
                        "period_from": None,
                        "period_to": None,
                    }
                )
                sources.append(
                    {"field": "demands", "source": doc.filename, "quote": _short(sent_clean, 140)}
                )
        if len(demands) >= 8:
            break
    return demands, sources


def _extract_demands(
    pack: Any, documents: list[CaseDocument]
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    demands: list[dict[str, Any]] = []
    sources: list[dict[str, str]] = []
    try:
        money, other, _unrec = extract_requirements(pack)
    except Exception:
        money, other = [], []

    for claim in money:
        amount = _money_value(getattr(claim, "amount", None))
        if amount is None:
            continue
        basis = _clean_space(getattr(claim, "basis", "") or "")
        desc = _clean_space(getattr(claim, "description", "") or basis or "взыскать сумму")
        source_doc = _clean_space(getattr(claim, "source", "") or "")
        demands.append(
            {
                "kind": _guess_demand_kind(basis, desc),
                "amount": amount,
                "description": desc[:300] or "взыскать сумму",
                "basis": (basis or source_doc)[:300],
                "period_from": None,
                "period_to": None,
            }
        )
        sources.append(
            {
                "field": "demands",
                "source": source_doc or "материалы дела",
                "quote": _short(desc or basis, 140),
            }
        )

    # Неденежные требования
    seen_desc = {_clean_space(d.get("description", "")).lower() for d in demands}
    for non_money_claim in other[:4]:
        desc = _clean_space(
            getattr(non_money_claim, "description", "")
            or getattr(non_money_claim, "text", "")
            or ""
        )
        if not desc:
            continue
        key = desc.lower()
        if key in seen_desc:
            continue
        seen_desc.add(key)
        demands.append(
            {
                "kind": "other",
                "amount": None,
                "description": desc[:300],
                "basis": "",
                "period_from": None,
                "period_to": None,
            }
        )

    # Фолбэк по текстам, если пакет ничего не дал
    if not demands:
        demands, sources = _demands_from_texts(documents)
    else:
        # дополним из текстов, если нашли явные суммы, которых нет
        existing_amounts = {d.get("amount") for d in demands if d.get("amount") is not None}
        extra_demands, extra_sources = _demands_from_texts(documents)
        for d, s in zip(extra_demands, extra_sources, strict=True):
            if d.get("amount") in existing_amounts:
                continue
            demands.append(d)
            sources.append(s)
            existing_amounts.add(d.get("amount"))

    # Последний фолбэк: расчётный документ без глагола «взыскать».
    # В материалах сумма стоит строкой «Итого требования: 360 000», а не
    # в просительной части. Без неё цена иска остаётся неопределённой, и
    # дальше не считаются ни пошлина, ни родовая подсудность — проверки
    # молчат, хотя ошибка в сумме есть.
    if not any(d.get("amount") is not None for d in demands):
        # Сначала расчётный документ: в расписке/договоре тоже бывают строки
        # «проценты 20%» или «аванс 100 000», которые не являются требованием.
        def _calc_first(doc: Any) -> int:
            filename = (doc.filename or "").lower()
            return 0 if ("расч" in filename or "расчет" in filename) else 1

        for doc in sorted(documents, key=_calc_first):
            found = total_from_texts([doc.text or ""])
            if found is None:
                continue
            demands.append(
                {
                    "kind": "debt",
                    "amount": found.amount,
                    "description": f"Взыскать задолженность по расчёту: {found.quote}",
                    "basis": doc.filename or "расчёт задолженности",
                    "period_from": None,
                    "period_to": None,
                }
            )
            sources.append({"field": "demands", "source": doc.filename or "", "quote": found.quote})
            break

    return demands[:8], sources


# ── Обстоятельства, договор, претензия, приложения ────────────────────

_DATE_RE = re.compile(r"\b(\d{1,2}[./]\d{1,2}[./]\d{2,4}|\d{4}-\d{2}-\d{2})\b")

#: Процессуальные бумаги и описи — не источник обстоятельств спора.
#: Их текст описывает полномочия и перечни, а не факты; извлечённые
#: оттуда «обстоятельства» юристу только мешают (наблюдалось на реальном
#: деле: в факты попадало «представлять мои интересы во всех судах»
#: из доверенности, а не обстоятельство спора).
_NON_FACT_NAME_RE = re.compile(
    r"доверенност|ходатайств|опись|заявлени[ея]\s+о\s+рассмотрени|"
    r"без\s+участия|сопроводительн|уведомлени[ея]\s+о\s+вручени|реестр|"
    r"протокол|protocol",
    re.IGNORECASE,
)

#: Признак обстоятельства материального спора: обязательство, деньги,
#: нарушение, предмет договора. Одной даты или слова «требование» мало.
_SUBSTANTIVE_FACT_RE = re.compile(
    r"займ|долг|задолж|расписк|переда|получ|оплат|плат[её]ж|"
    r"верн(?:ул|уть|ула|ули)|возвращ|не\s+исполн|наруш|"
    r"договор|соглашени|подряд|работ|услуг|"
    r"акт\s+(?:выполн|оказ)|ущерб|вред|процент|неустой|штраф|пен[яи]|"
    r"квартплат|жк[ух]|коммунал|обязательств|исполнени",
    re.IGNORECASE,
)

#: Действие/событие в предложении. Отсекает обрывки вроде
#: «по договору займа от 10.02.2024»: тема есть, а факта нет.
_FACT_VERB_RE = re.compile(
    r"переда|получ|верн(?:ул|уть|ула|ули)|возвращ|оплат|заключ|"
    r"исполн|наруш|взыск|призна|отказ|подтвержд|составля|начисл|"
    r"прожива|зарегистрирова|являет|уплат|понес|причин|оказан|выполн",
    re.IGNORECASE,
)

#: Реквизитные, процессуальные и заголовочные фразы.
_PROCEDURAL_PHRASE_RE = re.compile(
    r"представля(?:ть|ю|ет)\s+мои\s+интересы|"
    r"настоящ(?:ая|им)\s+доверенност|доверяю|"
    r"рассмотреть\s+дело\s+без|"
    r"прошу\s+(?:приобщить|истребовать|рассмотреть|отложить|назначить)|"
    r"не\s+возражаю|полномочи[яй]|"
    r"паспорт\s+\d|ИНН\s*\d|ОГРН(?:ИП)?\s*\d|"
    r"приложени[яе]\s+к\s+|"
    r"по\s+материалам\s+дела|изложение\s+требований|"
    r"сведения\s+о\s+деле|ход\s+судебного\s+заседания|"
    r"исковое\s+заявление\s+истца",
    re.IGNORECASE,
)


def _is_substantive_fact(text: str) -> bool:
    """Годится ли предложение в обстоятельства дела.

    Отсекаем реквизиты, процессуальные формулы и заголовки документов:
    «представлять мои интересы», паспорт/ИНН, «СВЕДЕНИЯ О ДЕЛЕ»,
    «изложение требований по материалам дела». Такие строки формально
    содержат даты, но обстоятельством спора не являются.
    """
    text = _clean_space(text)
    if len(text) < 25:
        return False
    return not _PROCEDURAL_PHRASE_RE.search(text)


def _fact_doc_rank(doc: CaseDocument) -> int | None:
    """Приоритет документа как источника фактов; None — не источник.

    Иск, доказательства и договоры — первыми; возражения — после;
    процессуальные бумаги и описи исключены полностью: именно из них
    в факты попадали полномочия по доверенности и просьбы ходатайств.
    """
    name = doc.filename or ""
    if _NON_FACT_NAME_RE.search(name):
        return None
    doc_type = (getattr(doc, "document_type", "") or "").upper()
    if doc_type in {"MOTION", "PROTOCOL"}:
        return None
    if doc_type in {"CLAIM", "EVIDENCE", "CONTRACT", "RECEIPT", "ACT"}:
        return 0
    if doc_type in {"RESPONSE", "OBJECTION"}:
        return 2
    return 1


def _extract_facts(
    pack: Any, documents: list[CaseDocument]
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    facts: list[dict[str, Any]] = []
    sources: list[dict[str, str]] = []
    seen: set[str] = set()
    per_doc: dict[str, int] = {}
    preferred = {"claims", "established_facts", "evidence"}
    items = [
        i for i in (getattr(pack, "items", []) or []) if getattr(i, "category", "") in preferred
    ]
    items.sort(
        key=lambda i: (
            0
            if (
                getattr(i, "dates", None)
                or getattr(i, "amounts", None)
                or _DATE_RE.search(getattr(i, "text", "") or "")
            )
            else 1
        )
    )

    def _add_fact(text: str, src: str | None) -> None:
        text = _clean_space(text)
        if not _is_substantive_fact(text):
            return
        # Одна дата или слово «требование» — ещё не обстоятельство.
        # Нужна тема спора (долг/договор/услуги…) или сумма, и при этом
        # действие или сумма. Это отсекает заголовки и обрывки вроде
        # «по договору займа от 10.02.2024».
        has_topic = bool(_SUBSTANTIVE_FACT_RE.search(text))
        has_amount = bool(_AMOUNT_RE.search(text))
        has_action = bool(_FACT_VERB_RE.search(text))
        if not ((has_topic or has_amount) and (has_action or has_amount)):
            return
        if src and _NON_FACT_NAME_RE.search(src):
            return
        norm = re.sub(r"\W+", "", text.lower())[:120]
        if not norm or norm in seen:
            return
        # Не больше трёх обстоятельств из одного документа: иначе один
        # пространный текст вытесняет материалы остальных.
        src_key = (src or "").lower()
        if per_doc.get(src_key, 0) >= 3:
            return
        seen.add(norm)
        per_doc[src_key] = per_doc.get(src_key, 0) + 1
        date = None
        dm = _DATE_RE.search(text)
        if dm:
            date = dm.group(1)
        facts.append({"date": date, "text": _short(text, 320), "source_document": src or None})
        sources.append(
            {"field": "facts", "source": src or "материалы дела", "quote": _short(text, 120)}
        )

    for item in items:
        _add_fact(
            getattr(item, "text", "") or "",
            _clean_space(getattr(item, "source_document", "") or ""),
        )
        if len(facts) >= 6:
            break

    # Фолбэк: осмысленные предложения только из содержательных документов,
    # в порядке приоритета (иск/доказательства → прочие → возражения).
    # Одной даты мало: нужен признак обязательства, денег или нарушения,
    # иначе в факты попадают реквизиты и полномочия.
    if len(facts) < 6:
        ranked: list[tuple[int, CaseDocument]] = []
        for doc in documents:
            rank = _fact_doc_rank(doc)
            if rank is not None:
                ranked.append((rank, doc))
        ranked.sort(key=lambda pair: pair[0])
        for _rank, doc in ranked:
            text = doc.text or ""
            if not text.strip():
                continue
            for part in re.split(r"(?<=[.!?])\s+|\n+", text):
                part = _clean_space(part)
                if not _is_substantive_fact(part):
                    continue
                if not (_SUBSTANTIVE_FACT_RE.search(part) or _AMOUNT_RE.search(part)):
                    continue
                _add_fact(part, doc.filename)
                if len(facts) >= 6:
                    break
            if len(facts) >= 6:
                break

    return facts, sources


def _extract_contract(documents: list[CaseDocument]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    contract: dict[str, Any] = {"number": "", "date": None, "subject": "", "amount": None}
    sources: list[dict[str, str]] = []
    patterns = [
        re.compile(
            r"(договор(?:\s+[а-яё\-]+){0,4})\s*(?:от\s*(\d{1,2}[./]\d{1,2}[./]\d{2,4}))\s*(?:№|N|#)?\s*([A-Za-zА-Яа-я0-9\-\/]{1,30})?",
            re.IGNORECASE,
        ),
        re.compile(
            r"(договор(?:\s+[а-яё\-]+){0,4})\s*(?:№|N|#)\s*([A-Za-zА-Яа-я0-9\-\/]{1,30})\s*(?:от\s*(\d{1,2}[./]\d{1,2}[./]\d{2,4}))?",
            re.IGNORECASE,
        ),
        re.compile(
            r"(договор(?:\s+[а-яё\-]+){0,4})\s*(?:от\s*(\d{1,2}[./]\d{1,2}[./]\d{2,4}))",
            re.IGNORECASE,
        ),
        re.compile(r"(расписк[аеиу]?)\s*(?:от\s*(\d{1,2}[./]\d{1,2}[./]\d{2,4}))?", re.IGNORECASE),
    ]
    for doc in documents:
        text = (doc.text or "")[:5000]
        for pat in patterns:
            m = pat.search(text)
            if not m:
                continue
            subject = _clean_space(m.group(1) or "")[:200]
            date = None
            number = ""
            for g in m.groups()[1:]:
                if not g:
                    continue
                gs = str(g).strip()
                if re.match(r"^\d{1,2}[./]\d{1,2}[./]\d{2,4}$", gs):
                    date = gs
                elif gs and gs.lower() != (m.group(1) or "").lower():
                    number = _clean_space(gs).strip("-/ ")[:80]
            contract["subject"] = subject
            if number and not contract.get("number"):
                contract["number"] = number
            if date and not contract.get("date"):
                contract["date"] = date
            sources.append(
                {"field": "contract", "source": doc.filename, "quote": _short(m.group(0), 160)}
            )
            if contract.get("date") or contract.get("subject"):
                return contract, sources
    return contract, sources


def _extract_pretrial(documents: list[CaseDocument]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    pretrial: dict[str, Any] = {
        "required": None,
        "sent": None,
        "date": None,
        "response": "",
        "document": "",
    }
    sources: list[dict[str, str]] = []
    markers = re.compile(r"претенз|досудеб|уведомлени|требовани[ея]\s+об?\s+уплат", re.IGNORECASE)
    for doc in documents:
        blob = f"{doc.filename}\n{(doc.text or '')[:3000]}"
        m = markers.search(blob)
        if not m:
            continue
        pretrial["sent"] = True
        pretrial["document"] = doc.filename
        # дата рядом с упоминанием претензии/уведомления, иначе первая в документе
        window = (doc.text or doc.filename or "")[max(0, m.start() - 20) : m.start() + 120]
        dm = _DATE_RE.search(window) or _DATE_RE.search(doc.text or doc.filename or "")
        if dm and not pretrial.get("date"):
            pretrial["date"] = dm.group(1)
        sources.append({"field": "pretrial", "source": doc.filename, "quote": _short(blob, 140)})
        break
    return pretrial, sources


def _extract_attachments(
    documents: list[CaseDocument],
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    attachments: list[dict[str, Any]] = []
    sources: list[dict[str, str]] = []
    seen: set[str] = set()
    for doc in documents:
        name = _clean_space(doc.filename)
        if not name:
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        attachments.append({"name": name})
        sources.append({"field": "attachments", "source": name, "quote": name})
    if len(attachments) > 12:
        attachments = attachments[:12]
    return attachments, sources


def _guess_category(
    case: Case, documents: list[CaseDocument], demands: list[dict[str, Any]]
) -> str:
    existing = _clean_space(getattr(case, "category", "") or "")
    if existing:
        return existing
    blob = " ".join(
        [(doc.filename or "") + " " + (doc.text or "")[:800] for doc in documents[:10]]
    ).lower()
    blob += " " + " ".join(str(d.get("description", "")).lower() for d in demands)
    if re.search(r"жк[ух]|коммун|управляющ|квартплат|жилищ|тсж", blob):
        return "housing"
    if re.search(r"подряд|работ|услуг|акт\s+(?:выполн|оказ)", blob):
        return "contract_work"
    if re.search(r"займ|расписк|долг|кредит|микрозайм", blob):
        return "loan"
    return ""


# ── Публичный API ────────────────────────────────────────────────────


def suggest_claim_data(case: Case, documents: list[CaseDocument]) -> dict[str, Any]:
    """Подготовить данные формы иска из материалов дела."""
    texts = [d.text or "" for d in documents if (d.text or "").strip()]
    if not texts:
        return {
            "claim_data": {
                "court_name": getattr(case, "court_name", "") or "",
                "court_level": "",
                "court_address": "",
                "category": getattr(case, "category", "") or "",
                "plaintiff": {"name": "", "address": "", "representative": ""},
                "defendant": {"name": "", "address": ""},
                "contract": {"date": None, "number": "", "subject": ""},
                "demands": [],
                "facts": [],
                "attachments": [],
                "pretrial": {"required": None, "sent": None, "date": None},
            },
            "filled_fields": [],
            "missing_fields": [
                "court_name",
                "plaintiff.name",
                "defendant.name",
                "demands",
                "facts",
                "contract",
                "attachments",
            ],
            "sources": [],
            "message": "В деле нет текстов документов — заполните форму вручную.",
        }

    try:
        pack = build_evidence_pack(
            getattr(case, "case_number", "") or "",
            getattr(case, "court_name", "") or "",
            getattr(case, "category", "") or "",
            documents,
            case_type=getattr(case, "case_type", "") or "",
        )
    except Exception:
        pack = type("_P", (), {"participants": [], "items": [], "court_from_docs": ""})()

    all_sources: list[dict[str, str]] = []
    filled: list[str] = []
    missing: list[str] = []

    # Суд
    court_name = _clean_space(getattr(case, "court_name", "") or "") or _clean_space(
        getattr(pack, "court_from_docs", "") or ""
    )
    court_source = (
        "карточка дела"
        if getattr(case, "court_name", "")
        else ("материалы дела" if court_name else "")
    )
    if not court_name:
        cn, cc = extract_case_card(texts)
        court_name = court_name or cc
        if cc:
            court_source = "материалы дела"
    if court_name:
        filled.append("court_name")
        if court_source:
            all_sources.append({"field": "court_name", "source": court_source, "quote": court_name})

    # Стороны
    plaintiff, defendant, party_sources = _parties_from_pack(pack, documents)
    all_sources.extend(party_sources)
    if plaintiff.get("name"):
        filled.append("plaintiff.name")
    else:
        missing.append("plaintiff.name")
    if defendant.get("name"):
        filled.append("defendant.name")
    else:
        missing.append("defendant.name")
    if not plaintiff.get("address"):
        missing.append("plaintiff.address")
    if not defendant.get("address"):
        missing.append("defendant.address")

    # Требования
    demands, demand_sources = _extract_demands(pack, documents)
    all_sources.extend(demand_sources)
    if demands:
        filled.append("demands")
    else:
        missing.append("demands")

    # Обстоятельства
    facts, fact_sources = _extract_facts(pack, documents)
    all_sources.extend(fact_sources)
    if facts:
        filled.append("facts")
    else:
        missing.append("facts")

    # Договор
    contract, contract_sources = _extract_contract(documents)
    all_sources.extend(contract_sources)
    if contract.get("subject") or contract.get("date") or contract.get("number"):
        filled.append("contract")
    else:
        missing.append("contract")

    # Досудебный порядок
    pretrial, pretrial_sources = _extract_pretrial(documents)
    all_sources.extend(pretrial_sources)
    if pretrial.get("sent") or pretrial.get("document"):
        filled.append("pretrial")
    else:
        missing.append("pretrial")

    # Приложения
    attachments, attach_sources = _extract_attachments(documents)
    all_sources.extend(attach_sources)
    if attachments:
        filled.append("attachments")
    else:
        missing.append("attachments")

    category = _guess_category(case, documents, demands)
    if category:
        filled.append("category")
    else:
        missing.append("category")

    # дедуп источников
    uniq_sources: list[dict[str, str]] = []
    seen_src: set[tuple[str, str, str]] = set()
    for s in all_sources:
        key = (s.get("field", ""), s.get("source", ""), s.get("quote", ""))
        if key in seen_src:
            continue
        seen_src.add(key)
        uniq_sources.append(s)

    claim_data = {
        "court_name": court_name,
        "court_level": "",
        "court_address": "",
        "category": category,
        "plaintiff": {
            "name": plaintiff.get("name", ""),
            "address": plaintiff.get("address", ""),
            "representative": "",
            "identifiers": plaintiff.get("identifiers", ""),
        },
        "defendant": {
            "name": defendant.get("name", ""),
            "address": defendant.get("address", ""),
            "identifiers": defendant.get("identifiers", ""),
        },
        "contract": contract,
        "demands": demands,
        "facts": facts,
        "attachments": attachments,
        "pretrial": pretrial,
    }

    if filled:
        missing_text = ", ".join(missing) if missing else "нет"
        message = (
            f"Заполнено из материалов: {len(filled)} блок(ов). "
            f"Дозаполните: {missing_text}. Проверьте извлечённые данные."
        )
    else:
        message = "Из материалов не удалось извлечь данные — заполните форму вручную."

    return {
        "claim_data": claim_data,
        "filled_fields": filled,
        "missing_fields": missing,
        "sources": uniq_sources[:40],
        "message": message,
    }
