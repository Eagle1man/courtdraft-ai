"""Детерминированный построитель паспорта из текста искового заявления.

Нужен для случая, когда паспорт дела не загружен отдельно, но в деле есть
документ-иск. Извлекаем только то, что прямо видно в тексте; недостающее
помечаем как требующее проверки. Ничего не придумываем: суммы, ФИО,
даты и нормы берутся только из документа.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.agents.claim_phrases import extract_legal_basis_refs

_REVIEW = "ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ"

_DATE_DOT = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(20\d{2})\b")
_DATE_ISO = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")

_CASE_NUMBER = re.compile(
    r"(?:дел[аеу]\s*)?№\s*([0-9A-Za-zА-Яа-я.\-/]+(?:/[0-9A-Za-zА-Яа-я.\-]+)*)",
    re.IGNORECASE,
)

_COURT = re.compile(
    r"((?:В\s+)?(?:Арбитражный|Мировой|Районный|Городской|Областной|"
    r"Верховный|Третейский|Гарнизонный|Ленинский|Октябрьский|Советский|"
    r"Кировский|Дзержинский|Центральный|Железнодорожный|Московский|"
    r"[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?)\s+(?:районный\s+)?суд"
    r"(?:\s+[^\n,;]{0,120})?)",
    re.IGNORECASE,
)

_PARTY_BLOCK = {
    "plaintiff": re.compile(
        r"(?:^|\n)\s*(?:Истец|Истица|Заявитель)\s*[:\-\u2014]\s*(.+?)"
        r"(?=\n\s*(?:Ответчик|Должник|Заинтересованное\s+лицо|Цена\s+иска|Представитель|"
        r"Третье\s+лицо|Государственная\s+пошлина|Госпошлина|Приложени[ея])\s*[:\-\u2014]?"
        r"|\n\s*(?:Прошу|Исковое\s+заявление)\b|\n\s*\n|\Z)",
        re.IGNORECASE | re.DOTALL,
    ),
    "defendant": re.compile(
        r"(?:^|\n)\s*(?:Ответчик|Должник)\s*[:\-\u2014]\s*(.+?)"
        r"(?=\n\s*(?:Истец|Истица|Заявитель|Цена\s+иска|Заинтересованное\s+лицо|Представитель|"
        r"Третье\s+лицо|Государственная\s+пошлина|Госпошлина|Приложени[ея])\s*[:\-\u2014]?"
        r"|\n\s*(?:Прошу|Исковое\s+заявление)\b|\n\s*\n|\Z)",
        re.IGNORECASE | re.DOTALL,
    ),
}

_SUBJECT = re.compile(
    r"(?:о\s+взыскании|о\s+признании|о\s+расторжении|о\s+возмещении|о\s+понуждении|"
    r"об\s+обязании|об\s+истребовании|об\s+оспаривании|о\s+защите)\s+(.+?)(?=\n\s*\n|\Z)",
    re.IGNORECASE | re.DOTALL,
)

_PRICE = re.compile(
    r"(?:Цена\s+иска|Сумма\s+иска)\s*[:\-\u2014]?\s*"
    r"([0-9][0-9\s\u00a0]*(?:[.,][0-9]{1,2})?)\s*(?:руб(?:\.|л(?:я|ей|ь))?|₽)",
    re.IGNORECASE,
)

_FILING = re.compile(
    r"(?:Дата\s+подачи|Дата\s+иска|дата)\s*[:\-\u2014]?\s*"
    r"(\d{1,2}[./-]\d{1,2}[./-]20\d{2}|20\d{2}-\d{2}-\d{2})",
    re.IGNORECASE,
)

_CONTRACT = re.compile(
    r"(?:по\s+договору|договор)\s*(?:№|N|No\.?)?\s*([0-9A-Za-zА-Яа-я./-]{1,40})?"
    r"(?:\s+от\s+(\d{1,2}[./-]\d{1,2}[./-]20\d{2}|20\d{2}-\d{2}-\d{2}))?",
    re.IGNORECASE,
)

_MONEY_RE = re.compile(
    r"([0-9][0-9\s\u00a0]*(?:[.,][0-9]{1,2})?)\s*(?:руб(?:\.|л(?:я|ей|ь))?|₽)",
    re.IGNORECASE,
)

_DEMAND_KIND = [
    ("penalty", re.compile(r"неустойк|пени|штраф", re.IGNORECASE)),
    ("interest", re.compile(r"процент", re.IGNORECASE)),
    ("debt", re.compile(r"долг|задолжен|основн", re.IGNORECASE)),
    ("damages", re.compile(r"убытк|ущерб", re.IGNORECASE)),
    ("morals", re.compile(r"моральн", re.IGNORECASE)),
    ("fee", re.compile(r"госпошлин", re.IGNORECASE)),
]


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()


def _short(text: str, limit: int = 220) -> str:
    text = _clean(text)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _normalize_date(raw: str) -> str | None:
    raw = (raw or "").strip()
    m = _DATE_DOT.search(raw)
    if m:
        return f"{int(m.group(1)):02d}.{int(m.group(2)):02d}.{m.group(3)}"
    m = _DATE_ISO.search(raw)
    if m:
        return f"{int(m.group(3)):02d}.{int(m.group(2)):02d}.{m.group(1)}"
    months = {
        "января": "01",
        "февраля": "02",
        "марта": "03",
        "апреля": "04",
        "мая": "05",
        "июня": "06",
        "июля": "07",
        "августа": "08",
        "сентября": "09",
        "октября": "10",
        "ноября": "11",
        "декабря": "12",
    }
    m2 = re.search(r"(\d{1,2})\s+([а-я]+)\s+(20\d{2})", raw, re.IGNORECASE)
    if m2:
        month = months.get(m2.group(2).lower())
        if month:
            return f"{int(m2.group(1)):02d}.{month}.{m2.group(3)}"
    return None


def _parse_amount(raw: str) -> str | None:
    raw_str = (raw or "").strip()
    cleaned = raw_str.replace("\xa0", " ").replace(" ", "").replace(",", ".")
    if not cleaned:
        return None
    try:
        from decimal import Decimal, InvalidOperation

        value = Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return None
    if value < 0:
        return None
    # Сохраняем десятичные знаки как в источнике (не придумываем и не теряем).
    dec_match = re.search(r"[.,](\d{1,2})$", raw_str.replace(" ", "").replace("\xa0", ""))
    if dec_match:
        dec_len = len(dec_match.group(1))
        quant = Decimal("0." + ("0" * dec_len))
        return format(value.quantize(quant), "f")
    normalized = format(value.quantize(Decimal("0.01")), "f")
    if "." in normalized:
        normalized = normalized.rstrip("0").rstrip(".")
    return normalized


def _split_party(raw: str) -> dict[str, str]:
    text = _clean(raw).strip(" ;,")
    if not text:
        return {"name": "", "address": ""}
    parts = [p.strip(" ;,") for p in re.split(r"[;\n]+", raw) if p.strip()]
    name = _clean(parts[0]) if parts else text
    address = ""
    tail = " ".join(parts[1:]) if len(parts) > 1 else ""
    addr_match = re.search(
        r"(?:адрес(?:\s+места\s+жительства|\s+регистрации|\s+нахождения)?|"
        r"место\s+жительства|место\s+нахождения|зарегистрирован(?:а|ный)?|"
        r"проживающ(?:ий|ая))\s*[:\-\u2014]?\s*(.+)",
        tail or text,
        re.IGNORECASE,
    )
    if addr_match:
        address = _clean(addr_match.group(1))
        name = _clean(
            re.split(
                r"(?:адрес(?:\s+места\s+жительства|\s+регистрации|\s+нахождения)?|место\s+жительства|место\s+нахождения|зарегистрирован(?:а|ный)?|проживающ(?:ий|ая))\s*[:\-\u2014]?",
                name,
                maxsplit=1,
                flags=re.IGNORECASE,
            )[0]
        ).strip(" ,;")
    elif len(parts) > 1:
        address = _clean(tail)
    if not address and "," in name and len(name) > 55:
        head, tail2 = name.split(",", 1)
        if re.search(r"\b(г\.?|ул\.?|город|д\.?|дом|кв\.?|пр\.?|пер\.?)\b", tail2, re.IGNORECASE):
            name, address = head.strip(), tail2.strip(" ;,")
    return {"name": name, "address": address}


@dataclass(frozen=True, slots=True)
class FieldSource:
    field: str
    value: Any
    found: bool
    document_id: str | None = None
    fragment: str = ""
    page: int | None = None
    note: str = ""


@dataclass(slots=True)
class PassportExtraction:
    document_id: str | None
    case_number: str | None
    court: str | None
    plaintiff: dict[str, str]
    defendant: dict[str, str]
    subject: str | None
    price: str | None
    demands: list[dict[str, Any]]
    filing_date: str | None
    contract: dict[str, str | None]
    legal_basis: list[dict[str, Any]] = field(default_factory=list)
    fields: list[FieldSource] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)

    def to_claim_data(
        self, *, case_number_hint: str = "", court_hint: str = "", category_hint: str = ""
    ) -> dict[str, Any]:
        court_name = self.court or court_hint or ""
        demands = [
            {
                "kind": str(item.get("kind") or "other"),
                "amount": item.get("amount"),
                "description": str(item.get("description") or ""),
                "basis": str(item.get("basis") or ""),
            }
            for item in self.demands
        ]
        facts: list[dict[str, Any]] = []
        if self.subject:
            facts.append(
                {
                    "date": self.filing_date,
                    "text": self.subject,
                    "source_document": self.document_id,
                }
            )
        legal_basis = [
            {
                "ref": str(item.get("ref") or "").strip(),
                "fragment": str(item.get("fragment") or "").strip(),
                "document_id": item.get("document_id") or self.document_id,
            }
            for item in self.legal_basis
            if str(item.get("ref") or "").strip()
        ]
        return {
            "court_name": court_name,
            "category": category_hint or "",
            "plaintiff": {
                "name": self.plaintiff.get("name", ""),
                "address": self.plaintiff.get("address", ""),
                "representative": "",
            },
            "defendant": {
                "name": self.defendant.get("name", ""),
                "address": self.defendant.get("address", ""),
            },
            "contract": {
                "number": (self.contract.get("number") or ""),
                "date": self.contract.get("date"),
                "subject": self.subject or "",
            },
            "demands": demands,
            "facts": facts,
            "legal_basis": legal_basis,
            "attachments": [],
            "pretrial": {"required": None, "sent": None, "date": None},
            "notes": (
                "Паспорт собран автоматически из искового заявления; "
                "извлечённые данные требуют проверки специалистом."
            ),
            "_auto_passport_from_claim": True,
            "_auto_passport_case_number": self.case_number or case_number_hint or "",
        }

    def completeness_report(self) -> dict[str, Any]:
        return {
            "source": "claim_auto",
            "document_id": self.document_id,
            "fields": [
                {
                    "field": item.field,
                    "found": item.found,
                    "value": item.value,
                    "document_id": item.document_id,
                    "fragment": item.fragment,
                    "page": item.page,
                    "note": item.note,
                }
                for item in self.fields
            ],
            "gaps": list(self.gaps),
            "needs_review": True,
        }

    def to_passport_payload(
        self,
        *,
        case_number_hint: str = "",
        court_hint: str = "",
        category_hint: str = "",
    ) -> dict[str, Any]:
        """Собрать payload формального паспорта (case-passport/3.1) без выдумывания.

        Заполняются только найденные значения. Числовые поля, которые схема
        требует как int, получают 0 только как структурный placeholder; при этом
        несогласованность ловится инвариантами и попадает в gaps/issues.
        Неизвестные даты/строки оставляются пустыми.
        """

        def _kopecks(amount: str | None) -> int:
            if not amount:
                return 0
            try:
                from decimal import Decimal, InvalidOperation

                value = Decimal(str(amount))
            except (InvalidOperation, ValueError):
                return 0
            if value < 0:
                return 0
            return int((value * 100).to_integral_value())

        price_kop = _kopecks(self.price)
        # Если цена не извлечена, но есть ровно одно требование с суммой — берём его
        # как цену иска. Это не выдумывание, а использование найденного значения.
        if price_kop == 0 and len(self.demands) == 1:
            price_kop = _kopecks(self.demands[0].get("amount"))

        claim_items: list[dict[str, Any]] = []
        for idx, demand in enumerate(self.demands, start=1):
            amount_kop = _kopecks(demand.get("amount"))
            desc = str(demand.get("description") or "").strip()
            kind = str(demand.get("kind") or "other")
            claim_items.append(
                {
                    "n": idx,
                    "kind": kind,
                    "amount_kopecks": amount_kop,
                    "text": desc or f"Требование {idx}",
                }
            )

        contract_date = self.contract.get("date") or ""
        # due_date обязателен схемой; если не найден — пустая строка (честный пробел).
        payload: dict[str, Any] = {
            "schema": "case-passport/3.1",
            "mode": "CLEAN",
            "case": {
                "number": self.case_number or case_number_hint or "",
                "court_for_header": self.court or court_hint or "",
                "city": "",
                "court_address": "",
                "judge": "",
                "decision_date": "",
            },
            "parties": {
                "plaintiff": {
                    "full": self.plaintiff.get("name", "") or "",
                    "short": "",
                    "genitive": "",
                    "instrumental": "",
                    "address": self.plaintiff.get("address", "") or "",
                    "phone": "",
                    "identifier": "",
                    "representative": None,
                },
                "defendant": {
                    "full": self.defendant.get("name", "") or "",
                    "short": "",
                    "genitive": "",
                    "instrumental": "",
                    "address": self.defendant.get("address", "") or "",
                    "phone": "",
                    "identifier": "",
                    "representative": None,
                },
            },
            # Денежные поля: известна только цена (если найдена). Остальное 0 как
            # структурный placeholder; инварианты честно покажут несогласованность.
            "money_kopecks": {
                "loan": 0,
                "repaid": 0,
                "principal": 0,
                "interest": 0,
                "fee_paid": 0,
                "price": price_kop,
                "total": price_kop,
            },
            "interest": {
                "norm": "ст. 395 ГК РФ",
                "from": "",
                "to": "",
                "days": 0,
                "base_kopecks": 0,
                "periods": [],
                "closure_applied": False,
                "closure_k": None,
                "raw_sum_kopecks": None,
                "delta_kopecks": None,
            },
            "claims": claim_items,
            "contract": {
                "number": self.contract.get("number") or "",
                "date": contract_date,
                "due_date": "",
                "interest_free": True,
                "subject": self.subject or "",
            },
            "pretrial": None,
            "fee_receipt": {
                "id": "",
                "date": "",
                "amount_kopecks": 0,
            },
            "events": [],
            "suit_date": self.filing_date or "",
            "suit_rpo": "",
            "law": {"material": [], "procedural": []},
            "documents": [],
            "gaps": list(self.gaps),
            "deviations": [],
        }
        if category_hint:
            payload["case"]["category"] = category_hint
        return payload


def _field(
    name: str,
    value: Any,
    *,
    found: bool,
    document_id: str | None,
    fragment: str = "",
    note: str = "",
) -> FieldSource:
    marker_note = note
    if not found and not marker_note:
        marker_note = _REVIEW
    return FieldSource(
        field=name,
        value=value,
        found=found,
        document_id=document_id if found else None,
        fragment=fragment if found else "",
        note=marker_note,
    )


def _find_case_number(text: str) -> tuple[str | None, str]:
    for m in _CASE_NUMBER.finditer(text or ""):
        value = _clean(m.group(1)).strip(" .;,")
        if not value or len(value) < 3:
            continue
        if re.fullmatch(r"\d{1,4}", value):
            prefix = (text or "")[max(0, m.start() - 20) : m.start()].lower()
            if "дел" not in prefix:
                continue
        if re.fullmatch(r"\d{1,2}[./-]\d{1,2}[./-]\d{2,4}", value):
            continue
        if re.fullmatch(r"20\d{2}", value):
            continue
        return value, _short(m.group(0))
    return None, ""


def _find_court(text: str) -> tuple[str | None, str]:
    m = _COURT.search(text or "")
    if not m:
        return None, ""
    value = _clean(m.group(1)).strip(" ,;")
    value = re.sub(r"^В\s+", "", value, flags=re.IGNORECASE).strip()
    value = re.sub(
        r"\s*(Истец|Ответчик|Заявитель|Истца|Ответчика)\s*$", "", value, flags=re.IGNORECASE
    ).strip()
    return value or None, _short(m.group(0))


def _find_party(text: str, role: str) -> tuple[dict[str, str] | None, str]:
    pattern = _PARTY_BLOCK[role]
    m = pattern.search(text or "")
    if not m:
        return None, ""
    parsed = _split_party(m.group(1)[:700])
    if not parsed.get("name"):
        return None, ""
    return parsed, _short(m.group(0), 260)


def _find_subject(text: str) -> tuple[str | None, str]:
    m = _SUBJECT.search(text or "")
    if m:
        value = _clean(m.group(1))
        value = re.split(r"\n\s*\n", value)[0]
        value = _clean(value).strip(" .;")
        if value:
            return value[:300], _short(m.group(0), 260)
    for line in (text or "").splitlines():
        line = _clean(line)
        low = line.lower()
        if low.startswith("о ") and 8 < len(line) < 220:
            subject = line[2:].strip(" .;")
            if subject:
                return subject[:300], line[:260]
    return None, ""


def _find_price(text: str) -> tuple[str | None, str]:
    m = _PRICE.search(text or "")
    if not m:
        return None, ""
    amount = _parse_amount(m.group(1))
    if amount is None:
        return None, ""
    return amount, _short(m.group(0))


def _find_filing_date(text: str) -> tuple[str | None, str]:
    m = _FILING.search(text or "")
    if m:
        normalized = _normalize_date(m.group(1))
        if normalized:
            return normalized, _short(m.group(0))
    tail = "\n".join((text or "").splitlines()[-30:])
    m2 = re.search(
        r"(?:^|\n)\s*(?:Дата\s*)?[:\-\u2014]?\s*[«\"]?(\d{1,2}[./-]\d{1,2}[./-]20\d{2}|\d{1,2}\s+[а-я]+\s+20\d{2})[»\"]?",
        tail,
        re.IGNORECASE,
    )
    if m2:
        normalized = _normalize_date(m2.group(1))
        if normalized:
            return normalized, _short(m2.group(0))
    return None, ""


def _find_contract(text: str) -> dict[str, str | None]:
    m = _CONTRACT.search(text or "")
    if not m:
        return {"number": None, "date": None}
    number = _clean(m.group(1) or "").strip(" .;,") or None
    date = _normalize_date(m.group(2) or "") if m.group(2) else None
    if not number and not date:
        return {"number": None, "date": None}
    return {"number": number, "date": date}


def _detect_kind(text: str) -> str:
    for kind, pattern in _DEMAND_KIND:
        if pattern.search(text or ""):
            return kind
    return "other"


def _kind_before(text: str, position: int, *, window: int = 90) -> str:
    """Вид требования по словам перед суммой.

    В одном пункте перечисления бывает несколько сумм: «задолженность
    300 000, проценты 12 500, расходы 9 200». Определять вид по всему
    пункту нельзя — «проценты» в конце делают процентом и долг. Берём
    окно перед конкретной суммой; порядок правил задаёт приоритет.
    """
    start = max(0, position - window)
    span = text[start:position]
    # Берём не первое правило, а ближайшее к сумме слово: в окне могут
    # оказаться и «проценты», и «расходы по госпошлине».
    best_kind = "other"
    best_at = -1
    for kind, pattern in _DEMAND_KIND:
        for match in pattern.finditer(span):
            if match.start() >= best_at:
                best_at = match.start()
                best_kind = kind
    return best_kind if best_at >= 0 else _detect_kind(text)


def _demands_from_text(text: str) -> list[dict[str, Any]]:
    source = text or ""
    m = re.search(
        r"(?:ПРОШУ|ПРОСИМ|ИСКОВЫЕ\s+ТРЕБОВАНИЯ)\s*:?(.*?)(?=\n\s*(?:Приложени[ея]|Приложение\s*:)|\Z)",
        source,
        re.IGNORECASE | re.DOTALL,
    )
    block = m.group(1) if m else source
    lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
    candidates: list[str] = []
    for ln in lines:
        cleaned = re.sub(r"^[\-\*\d\.\)\(]+\s*", "", ln).strip()
        if not cleaned:
            continue
        if re.search(r"взыскат|обязат|признать|расторг|истреб|понуд", cleaned, re.IGNORECASE):
            candidates.append(cleaned)
    if not candidates:
        for ln in lines:
            cleaned = re.sub(r"^[\-\*\d\.\)\(]+\s*", "", ln).strip()
            if cleaned and _MONEY_RE.search(cleaned):
                candidates.append(cleaned)

    out: list[dict[str, Any]] = []
    for item_text in candidates:
        money_matches = list(_MONEY_RE.finditer(item_text))
        amounts = [_parse_amount(x.group(1)) for x in money_matches]
        amounts = [a for a in amounts if a is not None]
        if len(amounts) <= 1:
            out.append(
                {
                    "kind": _detect_kind(item_text),
                    "amount": amounts[0] if amounts else None,
                    "description": _clean(item_text)[:500],
                    "basis": _detect_kind(item_text),
                    "fragment": _clean(item_text)[:260],
                }
            )
            continue
        used = 0
        for match in money_matches:
            amt = _parse_amount(match.group(1))
            if amt is None:
                continue
            kind = _kind_before(item_text, match.start())
            # Описание — ближайший сегмент до суммы, а не весь пункт:
            # иначе в каждом требовании повторяется весь перечень.
            segment_start = max(
                item_text.rfind(",", 0, match.start()),
                item_text.rfind(";", 0, match.start()),
            )
            description = _clean(item_text[segment_start + 1 : match.start()]).strip(" ,;")
            out.append(
                {
                    "kind": kind,
                    "amount": amt,
                    "description": description or _clean(item_text)[:500],
                    "basis": kind,
                    "fragment": _clean(item_text)[:260],
                }
            )
            used += 1
        if used == 0:
            out.append(
                {
                    "kind": _detect_kind(item_text),
                    "amount": amounts[0],
                    "description": _clean(item_text)[:500],
                    "basis": _detect_kind(item_text),
                    "fragment": _clean(item_text)[:260],
                }
            )
    return out


def extract_passport_from_claim(
    text: str,
    *,
    document_id: str | None = None,
    case_number_hint: str = "",
    court_hint: str = "",
    category_hint: str = "",
) -> PassportExtraction:
    """Извлекает паспортные данные из иска. Берёт только то, что есть в тексте."""
    source_text = text or ""
    case_number, case_frag = _find_case_number(source_text)
    court, court_frag = _find_court(source_text)
    plaintiff, plaintiff_frag = _find_party(source_text, "plaintiff")
    defendant, defendant_frag = _find_party(source_text, "defendant")
    subject, subject_frag = _find_subject(source_text)
    price, price_frag = _find_price(source_text)
    filing_date, filing_frag = _find_filing_date(source_text)
    contract = _find_contract(source_text)
    demands = _demands_from_text(source_text)
    legal_basis = [
        {**item, "document_id": document_id}
        for item in extract_legal_basis_refs(source_text)
    ]

    fields: list[FieldSource] = []
    gaps: list[str] = []

    def add(name: str, value: Any, found: bool, fragment: str = "", note: str = "") -> None:
        fields.append(
            _field(name, value, found=found, document_id=document_id, fragment=fragment, note=note)
        )
        if not found:
            gaps.append(f"{name}: {_REVIEW}")

    add(
        "case_number",
        case_number or case_number_hint or None,
        bool(case_number or case_number_hint),
        case_frag,
        "" if case_number else ("взято из карточки дела" if case_number_hint else ""),
    )
    add(
        "court",
        court or court_hint or None,
        bool(court or court_hint),
        court_frag,
        "" if court else ("взято из карточки дела" if court_hint else ""),
    )
    add(
        "plaintiff",
        (plaintiff or {}).get("name") or None,
        bool(plaintiff and plaintiff.get("name")),
        plaintiff_frag,
    )
    add(
        "plaintiff_address",
        (plaintiff or {}).get("address") or None,
        bool(plaintiff and plaintiff.get("address")),
        plaintiff_frag,
    )
    add(
        "defendant",
        (defendant or {}).get("name") or None,
        bool(defendant and defendant.get("name")),
        defendant_frag,
    )
    add(
        "defendant_address",
        (defendant or {}).get("address") or None,
        bool(defendant and defendant.get("address")),
        defendant_frag,
    )
    add("subject", subject, bool(subject), subject_frag)
    add("price", price, bool(price), price_frag)
    add("filing_date", filing_date, bool(filing_date), filing_frag)
    add("contract_number", contract.get("number"), bool(contract.get("number")), "")
    add("contract_date", contract.get("date"), bool(contract.get("date")), "")

    if demands:
        for idx, demand in enumerate(demands, start=1):
            fields.append(
                _field(
                    f"demand_{idx}",
                    {"amount": demand.get("amount"), "text": demand.get("description")},
                    found=True,
                    document_id=document_id,
                    fragment=str(demand.get("fragment") or ""),
                    note="" if demand.get("amount") else "сумма не указана в тексте иска",
                )
            )
            if not demand.get("amount"):
                gaps.append(f"demand_{idx}.amount: {_REVIEW}")
    else:
        add("demands", [], False, "")

    if legal_basis:
        for idx, norm in enumerate(legal_basis, start=1):
            fields.append(
                _field(
                    f"legal_basis_{idx}",
                    norm.get("ref"),
                    found=True,
                    document_id=document_id,
                    fragment=str(norm.get("fragment") or ""),
                    note="применение нормы требует проверки специалистом",
                )
            )
    else:
        add("legal_basis", [], False, "")

    return PassportExtraction(
        document_id=document_id,
        case_number=case_number or (case_number_hint or None),
        court=court or (court_hint or None),
        plaintiff=plaintiff or {"name": "", "address": ""},
        defendant=defendant or {"name": "", "address": ""},
        subject=subject,
        price=price,
        demands=demands,
        filing_date=filing_date,
        contract=contract,
        legal_basis=legal_basis,
        fields=fields,
        gaps=gaps,
    )


def looks_like_claim_document(name: str, text: str) -> bool:
    """Эвристика: документ похож на исковое заявление по имени/тексту."""
    blob = f"{name or ''}\n{(text or '')[:2000]}".lower()
    if "исковое" in blob and "заявлен" in blob:
        return True
    return bool("заявление" in blob and "взыскан" in blob)


def find_claim_document(documents: dict[str, str]) -> tuple[str, str] | None:
    """Находит документ, похожий на исковое заявление."""
    best: tuple[str, str] | None = None
    for name, text in (documents or {}).items():
        if not (text or "").strip():
            continue
        if looks_like_claim_document(name, text):
            if "паспорт" in (name or "").lower():
                continue
            best = (str(name), str(text))
            low = name.lower()
            if "isk" in low or "исков" in low or "claim" in low:
                return best
    return best
