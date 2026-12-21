"""Конструктор искового заявления (фаза 0, без генерации моделью).

Собирает скелет по ст. 131/132 ГПК РФ, считает цену иска и госпошлину,
проверяет подсудность/давность/досудебный порядок и формирует список
приложений и пробелов. Ничего не выдумывает: отсутствие данных = пробел.

Ограничения (заявляются явно):
- подсудность — родовая (ст. 23 ГПК РФ) и только по цене/категории;
  территориальная подсудность и подсудность по связям дел не решаются;
- сроки давности — предупреждение по общему правилу (ст. 196 ГК РФ) или
  по переданному периоду, без учёта приостановления/перерыва;
- досудебный порядок — проверяется факт отметки/документа, а не его
  достаточность.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, overload

from app.verification.deadlines import DeadlineInput
from app.verification.deadlines import evaluate as evaluate_deadline
from app.verification.jurisdiction import CONSUMER_LIMIT, WORLD_LIMIT
from app.verification.state_fee import claim_fee

_MONEY_CLEAN = re.compile(r"[^\d,.-]")


def _to_decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return Decimal(str(value))
    text = str(value).strip().replace("\xa0", " ").replace(" ", "")
    text = text.replace(",", ".")
    text = _MONEY_CLEAN.sub("", text)
    if not text or text in {"-", ".", "-."}:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _clean_demand_label(label: str) -> str:
    """Убрать хвост «в размере», чтобы не получить «в размере в размере»."""
    text = (label or "").strip()
    text = re.sub(r"\s+в\s+размере\s*$", "", text, flags=re.IGNORECASE).strip(" ,;:-")
    return text or "требование"


def _is_human_basis(basis: str, kind: str) -> bool:
    """Показывать basis только если это не машинный код вида требования."""
    value = (basis or "").strip()
    if not value or value == kind:
        return False
    return not re.fullmatch(r"[a-z_]+", value)


@overload
def _money_str(value: None) -> None: ...


@overload
def _money_str(value: Decimal) -> str: ...


def _money_str(value: Decimal | None) -> str | None:
    if value is None:
        return None
    q = value.quantize(Decimal("0.01"))
    # trim trailing zeros but keep at least integer
    s = format(q, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


def parse_claim_amount(value: Any) -> tuple[Decimal, str] | None:
    """Вернуть сумму как Decimal и точную строку без научной нотации."""
    amount = _to_decimal(value)
    if amount is None:
        return None
    return amount, _money_str(amount)


@dataclass
class PartyInput:
    role: str  # plaintiff | defendant | third_party | representative
    kind: str = "person"  # person | org
    name: str = ""
    address: str = ""
    identifiers: str = ""  # ИНН/ОГРН/паспортные данные — как передали
    representative: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any], default_role: str = "") -> PartyInput:
        return cls(
            role=str(data.get("role") or default_role or "").strip(),
            kind=str(data.get("kind") or "person").strip() or "person",
            name=str(data.get("name") or "").strip(),
            address=str(data.get("address") or "").strip(),
            identifiers=str(data.get("identifiers") or "").strip(),
            representative=str(data.get("representative") or "").strip(),
        )


@dataclass
class ClaimDemandInput:
    kind: str = "debt"  # debt | penalty | interest | damages | obligation | termination | other
    amount: Any = None
    currency: str = "RUB"
    description: str = ""
    period_from: str | None = None
    period_to: str | None = None
    basis: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ClaimDemandInput:
        return cls(
            kind=str(data.get("kind") or "other").strip() or "other",
            amount=data.get("amount"),
            currency=str(data.get("currency") or "RUB").strip() or "RUB",
            description=str(data.get("description") or "").strip(),
            period_from=(str(data["period_from"]).strip() if data.get("period_from") else None),
            period_to=(str(data["period_to"]).strip() if data.get("period_to") else None),
            basis=str(data.get("basis") or "").strip(),
        )


@dataclass
class ClaimFactInput:
    date: str | None = None
    text: str = ""
    source_document: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ClaimFactInput:
        return cls(
            date=(str(data["date"]).strip() if data.get("date") else None),
            text=str(data.get("text") or "").strip(),
            source_document=(
                str(data["source_document"]).strip() if data.get("source_document") else None
            ),
        )


@dataclass
class ContractInput:
    number: str = ""
    date: str | None = None
    subject: str = ""
    amount: Any = None

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> ContractInput:
        data = data or {}
        return cls(
            number=str(data.get("number") or "").strip(),
            date=(str(data["date"]).strip() if data.get("date") else None),
            subject=str(data.get("subject") or "").strip(),
            amount=data.get("amount"),
        )


@dataclass
class PretrialInput:
    required: bool | None = None
    sent: bool | None = None
    date: str | None = None
    response: str = ""
    document: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> PretrialInput:
        data = data or {}
        return cls(
            required=data.get("required") if isinstance(data.get("required"), bool) else None,
            sent=data.get("sent") if isinstance(data.get("sent"), bool) else None,
            date=(str(data["date"]).strip() if data.get("date") else None),
            response=str(data.get("response") or "").strip(),
            document=str(data.get("document") or "").strip(),
        )


@dataclass
class AttachmentInput:
    name: str = ""
    document_id: str | None = None
    copies: int | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AttachmentInput:
        copies = data.get("copies")
        try:
            copies_i = int(copies) if copies is not None and copies != "" else None
        except (TypeError, ValueError):
            copies_i = None
        return cls(
            name=str(data.get("name") or "").strip(),
            document_id=(str(data["document_id"]).strip() if data.get("document_id") else None),
            copies=copies_i,
        )


@dataclass
class LegalBasisInput:
    ref: str = ""
    fragment: str = ""
    document_id: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LegalBasisInput:
        return cls(
            ref=str(data.get("ref") or "").strip(),
            fragment=str(data.get("fragment") or "").strip(),
            document_id=(str(data["document_id"]).strip() if data.get("document_id") else None),
        )


@dataclass
class ClaimBuildInput:
    court_level: str = ""  # magistrate | district | unknown
    court_name: str = ""
    court_address: str = ""
    category: str = ""  # loan | housing | contract_work | consumer | other
    plaintiff: PartyInput = field(default_factory=lambda: PartyInput(role="plaintiff"))
    defendant: PartyInput = field(default_factory=lambda: PartyInput(role="defendant"))
    third_parties: list[PartyInput] = field(default_factory=list)
    demands: list[ClaimDemandInput] = field(default_factory=list)
    facts: list[ClaimFactInput] = field(default_factory=list)
    contract: ContractInput = field(default_factory=ContractInput)
    pretrial: PretrialInput = field(default_factory=PretrialInput)
    legal_basis: list[LegalBasisInput] = field(default_factory=list)
    attachments: list[AttachmentInput] = field(default_factory=list)
    limitation_start_date: str | None = None
    filing_date: str | None = None
    notes: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ClaimBuildInput:
        plaintiff = PartyInput.from_dict(data.get("plaintiff") or {}, default_role="plaintiff")
        defendant = PartyInput.from_dict(data.get("defendant") or {}, default_role="defendant")
        third = [
            PartyInput.from_dict(x, default_role="third_party")
            for x in (data.get("third_parties") or [])
            if isinstance(x, dict)
        ]
        demands = [
            ClaimDemandInput.from_dict(x)
            for x in (data.get("demands") or [])
            if isinstance(x, dict)
        ]
        facts = [
            ClaimFactInput.from_dict(x) for x in (data.get("facts") or []) if isinstance(x, dict)
        ]
        legal_basis = [
            LegalBasisInput.from_dict(x)
            for x in (data.get("legal_basis") or [])
            if isinstance(x, dict)
        ]
        attachments = [
            AttachmentInput.from_dict(x)
            for x in (data.get("attachments") or [])
            if isinstance(x, dict)
        ]
        return cls(
            court_level=str(data.get("court_level") or "").strip(),
            court_name=str(data.get("court_name") or "").strip(),
            court_address=str(data.get("court_address") or "").strip(),
            category=str(data.get("category") or "").strip(),
            plaintiff=plaintiff,
            defendant=defendant,
            third_parties=third,
            demands=demands,
            facts=facts,
            contract=ContractInput.from_dict(
                data.get("contract") if isinstance(data.get("contract"), dict) else None
            ),
            pretrial=PretrialInput.from_dict(
                data.get("pretrial") if isinstance(data.get("pretrial"), dict) else None
            ),
            legal_basis=legal_basis,
            attachments=attachments,
            limitation_start_date=(
                str(data["limitation_start_date"]).strip()
                if data.get("limitation_start_date")
                else None
            ),
            filing_date=(str(data["filing_date"]).strip() if data.get("filing_date") else None),
            notes=str(data.get("notes") or "").strip(),
        )


def _party_block(label: str, party: PartyInput) -> str:
    lines = [f"{label}:"]
    name = party.name or "[требует проверки: ФИО/наименование]"
    lines.append(f"  {name}")
    meta = []
    if party.kind:
        meta.append("физическое лицо" if party.kind == "person" else "организация")
    if party.identifiers:
        meta.append(party.identifiers)
    if meta:
        lines.append(f"  ({', '.join(meta)})")
    lines.append(f"  Адрес/место нахождения: {party.address or '[требует проверки]'}")
    if party.representative:
        lines.append(f"  Представитель: {party.representative}")
    return "\n".join(lines)


def _jurisdiction_check(data: ClaimBuildInput, price: Decimal) -> dict[str, Any]:
    level = (data.court_level or "").strip().lower()
    category = (data.category or "").strip().lower()
    consumer = category in {"consumer", "zpp", "zppp"}
    limit = Decimal(str(CONSUMER_LIMIT if consumer else WORLD_LIMIT))
    if price <= 0:
        return {
            "status": "unknown",
            "reason": "цена иска не определена — родовая подсудность не проверена",
            "expected_level": None,
            "limit": str(limit),
            "consumer": consumer,
        }
    expected = "magistrate" if price <= limit else "district"
    expected_label = "мировой судья" if expected == "magistrate" else "районный суд"
    basis = "п. 5 ч. 1 ст. 23 ГПК РФ" if consumer else "п. 4 ч. 1 ст. 23 ГПК РФ"
    status = "unknown"
    reason = (
        f"при цене иска {_money_str(price)} руб. подсудно: {expected_label} "
        f"({basis}, порог {_money_str(limit)} руб.)"
    )
    if level in {"magistrate", "world", "мировой"}:
        actual = "magistrate"
    elif level in {"district", "районный", "city"}:
        actual = "district"
    else:
        actual = None
    if actual is None:
        reason += "; уровень суда не указан — сверьте вручную"
    elif actual == expected:
        status = "ok"
        reason += "; указанный уровень суда соответствует"
    else:
        status = "warn"
        actual_label = "мировой судья" if actual == "magistrate" else "районный суд"
        reason += f"; указан {actual_label} — требуется проверка подсудности"
    return {
        "status": status,
        "reason": reason
        + " (проверка родовая, по цене; территориальную подсудность сверьте отдельно)",
        "expected_level": expected,
        "limit": str(limit),
        "consumer": consumer,
    }


def _limitation_check(data: ClaimBuildInput) -> dict[str, Any] | None:
    if not data.limitation_start_date or not data.filing_date:
        return None
    try:
        report = evaluate_deadline(
            DeadlineInput(
                kind="limitation",
                start_date=data.limitation_start_date,
                filed_date=data.filing_date,
            )
        )
        return report.to_dict()
    except Exception as exc:  # noqa: BLE001
        return {"status": "unknown", "reason": f"срок давности не рассчитан: {exc}"}


def _pretrial_check(data: ClaimBuildInput) -> dict[str, Any]:
    category = (data.category or "").strip().lower()
    # Обязательный досудебный порядок зависит от категории/закона; здесь — сигнал, не решение.
    likely_required = category in {"consumer", "zpp", "zppp", "osago", "carrier", "transport"}
    if data.pretrial.required is not None:
        likely_required = data.pretrial.required
    has_evidence = bool(data.pretrial.sent or data.pretrial.date or data.pretrial.document)
    status = "unknown"
    if likely_required and not has_evidence:
        status = "warn"
        reason = (
            "досудебный порядок может быть обязателен, но отметка о претензии/уведомлении "
            "отсутствует — приложите доказательство направления или укажите основание "
            "необязательности"
        )
    elif likely_required and has_evidence:
        status = "ok"
        reason = "есть сведения о досудебном обращении; приложите подтверждающий документ"
    elif not likely_required and has_evidence:
        status = "ok"
        reason = "сведения о досудебном обращении указаны"
    else:
        status = "unknown"
        reason = (
            "необходимость досудебного порядка зависит от категории спора и договора — проверьте"
        )
    return {
        "status": status,
        "reason": reason,
        "likely_required": likely_required,
        "has_evidence": has_evidence,
    }


def _attachments_check(
    data: ClaimBuildInput, demands: list[ClaimDemandInput], price: Decimal
) -> tuple[list[dict[str, Any]], list[str]]:
    provided = [a for a in data.attachments if a.name]
    names_lower = " ".join(a.name.lower() for a in provided)
    gaps: list[str] = []
    if not provided:
        gaps.append("перечень приложений не указан")
    recommended: list[dict[str, Any]] = []

    def rec(name: str, reason: str, required: bool = False) -> None:
        recommended.append({"name": name, "reason": reason, "required": required})

    rec("Копии искового заявления для ответчика и третьих лиц", "ст. 132 ГПК РФ", required=True)
    rec(
        "Документ, подтверждающий уплату государственной пошлины",
        "ст. 132 ГПК РФ (при отсутствии льготы)",
        required=price > 0,
    )
    rec(
        "Доверенность или иной документ, удостоверяющий полномочия представителя",
        "при наличии представителя",
        required=bool(data.plaintiff.representative),
    )
    if data.contract.number or data.contract.date or data.contract.subject:
        rec(
            "Договор / документ, на котором основаны требования",
            "основание требований",
            required=True,
        )
    if any(_to_decimal(d.amount) is not None for d in demands):
        rec("Расчёт взыскиваемой суммы", "ст. 132 ГПК РФ", required=True)
    pretrial = _pretrial_check(data)
    if pretrial.get("likely_required") or pretrial.get("has_evidence"):
        rec(
            "Доказательство соблюдения досудебного порядка",
            "направление претензии/уведомления и ответ (если есть)",
            required=bool(pretrial.get("likely_required")),
        )

    # gaps for obviously missing required attachments among provided names
    if price > 0 and "пошлин" not in names_lower and "квитанц" not in names_lower:
        gaps.append("не указано приложение: подтверждение уплаты госпошлины")
    if (data.contract.number or data.contract.date or data.contract.subject) and not any(
        k in names_lower for k in ("договор", "расписк", "акт", "счет", "счёт")
    ):
        gaps.append("не указано приложение: договор/документ-основание")
    if (
        any(_to_decimal(d.amount) is not None for d in demands)
        and "расчет" not in names_lower
        and "расчёт" not in names_lower
    ):
        gaps.append("не указано приложение: расчёт взыскиваемой суммы")
    if (
        pretrial.get("likely_required")
        and not pretrial.get("has_evidence")
        and "претенз" not in names_lower
        and "уведом" not in names_lower
    ):
        gaps.append("не указано приложение: доказательство досудебного порядка")

    return recommended, gaps


def build_claim(data: ClaimBuildInput) -> dict[str, Any]:
    gaps: list[str] = []

    if not data.court_name:
        gaps.append("не указан суд (наименование)")
    if not data.plaintiff.name:
        gaps.append("не указан истец")
    if not data.defendant.name:
        gaps.append("не указан ответчик")
    if not data.demands:
        gaps.append("не указаны требования (просительная часть/предмет иска)")
    if not data.facts:
        gaps.append("не указаны обстоятельства, на которых основаны требования")

    money_demands = []
    price = Decimal("0")
    for d in data.demands:
        amt = _to_decimal(d.amount)
        if amt is not None:
            money_demands.append((d, amt))
            # Цена иска — сумма требований, а не судебные расходы:
            # госпошлина в неё не входит и рассчитывается отдельно.
            if d.kind not in {"fee", "costs"}:
                price += amt
    if (
        data.demands
        and not money_demands
        and any(d.kind in {"debt", "penalty", "interest", "damages"} for d in data.demands)
    ):
        gaps.append("денежные требования указаны без сумм — цена иска и расчёт не определены")

    fee = claim_fee(price) if price > 0 else None
    jurisdiction = _jurisdiction_check(data, price)
    limitation = _limitation_check(data)
    pretrial = _pretrial_check(data)
    recommended_attachments, attachment_gaps = _attachments_check(data, data.demands, price)
    gaps.extend(attachment_gaps)

    for idx, f in enumerate(data.facts, start=1):
        if f.text and not f.source_document:
            gaps.append(f"обстоятельство {idx} без ссылки на источник документа")

    # Skeleton per ст. 131 ГПК
    header = []
    header.append(f"В {data.court_name or '[наименование суда — требует проверки]'}")
    if data.court_address:
        header.append(data.court_address)
    header.append("")
    header.append(_party_block("Истец", data.plaintiff))
    header.append("")
    header.append(_party_block("Ответчик", data.defendant))
    for i, tp in enumerate(data.third_parties, start=1):
        header.append("")
        header.append(_party_block(f"Третье лицо {i}", tp))

    header.append("")
    if price > 0:
        header.append(f"Цена иска: {_money_str(price)} руб.")
        if fee is not None:
            header.append(
                f"Государственная пошлина (расчёт, {fee.basis}): {_money_str(fee.amount)} руб."
            )
            header.append(
                "Примечание: размер пошлины рассчитан автоматически и подлежит проверке; "
                "льготы и особенности уплаты не учтены."
            )
    else:
        header.append("Цена иска: не определяется по указанным данным [требует проверки]")
    header.append("")
    header.append("ИСКОВОЕ ЗАЯВЛЕНИЕ")
    subject = data.contract.subject or (data.demands[0].description if data.demands else "")
    if subject:
        header.append(subject if subject.lower().startswith("о ") else f"о {subject}")
    header.append("")

    # Circumstances
    header.append("1. Обстоятельства, на которых основаны исковые требования")
    if data.contract.number or data.contract.date or data.contract.subject:
        parts = []
        if data.contract.date:
            parts.append(f"от {data.contract.date}")
        if data.contract.number:
            parts.append(f"№ {data.contract.number}")
        ctext = " ".join(parts).strip()
        header.append(
            f"Между сторонами заключён договор {ctext}"
            f"{' (' + data.contract.subject + ')' if data.contract.subject else ''}."
        )
    if data.facts:
        for f in data.facts:
            prefix = f"{f.date}: " if f.date else "- "
            src = (
                f" [источник: {f.source_document}]"
                if f.source_document
                else " [требует проверки: источник]"
            )
            header.append(prefix + (f.text or "[требует проверки: обстоятельство]") + src)
    else:
        header.append("[требует проверки: изложите факты, даты, суммы и сошлитесь на документы]")
    header.append("")

    # Legal basis
    header.append("2. Правовое обоснование")
    norms = [item for item in data.legal_basis if item.ref]
    if norms:
        header.append("Как указано в исковом заявлении, требования основаны на следующих нормах:")
        for norm in norms:
            src_parts: list[str] = []
            if norm.document_id:
                src_parts.append(f"источник: {norm.document_id}")
            if norm.fragment:
                src_parts.append(f"фрагмент: «{norm.fragment}»")
            src = f" ({'; '.join(src_parts)})" if src_parts else ""
            header.append(f"- {norm.ref}{src}")
        header.append("Применение норм требует проверки специалистом.")
    else:
        header.append(
            "[требует проверки: укажите нормы права и основания требований; "
            "в автоматическом конструкторе нормы не подбираются]"
        )
    header.append("")

    # Calculation
    header.append("3. Расчёт взыскиваемых сумм")
    if money_demands:
        total_check = Decimal("0")
        for d, amt in money_demands:
            label = _clean_demand_label(d.description or d.kind)
            line = f"- {label}: {_money_str(amt)} руб."
            extra = []
            if d.period_from or d.period_to:
                extra.append(f"период {d.period_from or '…'} — {d.period_to or '…'}")
            # basis часто равен машинному виду требования (debt/interest/fee).
            # В текст суда такие метки не попадают.
            if _is_human_basis(d.basis, d.kind):
                extra.append(d.basis)
            if extra:
                line += f" ({'; '.join(extra)})"
            header.append(line)
            total_check += amt
        header.append(f"Итого: {_money_str(total_check)} руб.")
    else:
        header.append("[требует проверки: приведите расчёт по каждой сумме]")
    header.append("")

    # Request
    header.append("ПРОШУ:")
    if data.demands:
        for i, d in enumerate(data.demands, start=1):
            amt = _to_decimal(d.amount)
            desc = d.description or ""
            if amt is not None:
                req = desc or f"взыскать {_money_str(amt)} руб."
                if desc and _money_str(amt) not in desc:
                    req = f"{_clean_demand_label(desc)} в размере {_money_str(amt)} руб."
            else:
                req = desc or "[требует проверки: сформулируйте требование]"
            header.append(f"{i}. {req}")
    else:
        header.append("1. [требует проверки: требование]")
    header.append("")

    # Приложения печатаем только по явному перечню. Рекомендации остаются
    # в structured payload и не становятся якобы предоставленными документами.
    header.append("Приложения:")
    provided_attachments = [a for a in data.attachments if a.name]
    if provided_attachments:
        for i, attachment in enumerate(provided_attachments, start=1):
            suffix = f" — {attachment.copies} экз." if attachment.copies else ""
            header.append(f"{i}. {attachment.name}{suffix}")
    else:
        header.append("[требует проверки: перечень приложений]")
    header.append("")
    header.append("Дата: «___» __________ ____ г.")
    header.append("Подпись истца (представителя): ____________ / __________________ /")

    return {
        "document_kind": "claim",
        "template_name": "civil_claim",
        "disclaimer": (
            "Это черновик искового заявления, а не юридическая консультация и не судебный акт. "
            "Проверьте факты, суммы, нормы, подсудность и приложения перед подачей."
        ),
        "skeleton": "\n".join(header),
        "claim_price": _money_str(price) if price > 0 else None,
        "state_fee": fee.to_dict() if fee is not None else None,
        "jurisdiction": jurisdiction,
        "limitation": limitation,
        "pretrial": pretrial,
        "attachments": {
            "provided": [
                {"name": a.name, "document_id": a.document_id, "copies": a.copies}
                for a in data.attachments
                if a.name
            ],
            "recommended": recommended_attachments,
        },
        "gaps": gaps,
        "checks": {
            "has_price": price > 0,
            "has_demands": bool(data.demands),
            "has_facts": bool(data.facts),
            "has_parties": bool(data.plaintiff.name and data.defendant.name),
            "has_court": bool(data.court_name),
        },
    }
