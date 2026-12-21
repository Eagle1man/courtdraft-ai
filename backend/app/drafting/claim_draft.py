"""Генерация и проверка искового заявления (фаза 1).

Фокус: facts, request, calculation, legal_basis. Детерминированные разделы
(шапка, стороны, цена/пошлина, приложения, подпись) собираются из данных
конструктора и материалов дела; факты и правовое обоснование могут
дополняться моделью, но только с проверками:
- запрещены формулировки судебного акта;
- нормы и суммы без источника помечаются [требует проверки];
- ссылки на нормы принимаются только при наличии подтверждения в контексте.
"""

from __future__ import annotations

import contextlib
import logging
import re
from decimal import Decimal
from typing import Any

from app.agents.draft_agent import NEEDS_REVIEW, DraftResult, SectionDraft, _postprocess
from app.config import Settings, get_settings
from app.drafting.claim_builder import (
    ClaimBuildInput,
    _money_str,
    build_claim,
    parse_claim_amount,
)
from app.llm.base import LLMMessage, LLMProvider, LLMRequest, LLMRole
from app.rag.retrieval import BM25Index, Document
from app.verification.engine import (
    Issue,
    IssueType,
    Severity,
    VerificationReport,
    VerificationStatus,
    verify_draft,
)

logger = logging.getLogger(__name__)

FORBIDDEN_JUDGMENT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("суд установил", re.compile(r"\bсуд(?:ом)?\s+установ", re.IGNORECASE)),
    (
        "суд приходит к выводу",
        re.compile(r"\bсуд(?:ом)?\s+при[хш][оё]д\w*\s+к\s+вывод", re.IGNORECASE),
    ),
    ("суд считает", re.compile(r"\bсуд(?:ом)?\s+счита", re.IGNORECASE)),
    (
        "суд постановил/решил",
        re.compile(r"\bсуд(?:ом)?\s+(?:постанов|решил|определил)", re.IGNORECASE),
    ),
    ("ст. 198 ГПК", re.compile(r"\bст(?:атьи|\.)?\s*198\s*ГПК", re.IGNORECASE)),
    ("именем Российской Федерации", re.compile(r"именем\s+Российской\s+Федерации", re.IGNORECASE)),
    ("резолютивная часть", re.compile(r"\bрезолютивн\w*\s+част", re.IGNORECASE)),
)

CLAIM_SECTION_ORDER = [
    "header",
    "parties",
    "price",
    "facts",
    "legal_basis",
    "calculation",
    "request",
    "attachments",
    "signature",
]

CLAIM_SECTION_NAMES = {
    "header": "Шапка и адресат",
    "parties": "Стороны",
    "price": "Цена иска и госпошлина",
    "facts": "Обстоятельства",
    "legal_basis": "Правовое обоснование",
    "calculation": "Расчёт требований",
    "request": "Просительная часть",
    "attachments": "Приложения",
    "signature": "Дата и подпись",
}


def _claim_input_from_context(
    claim_data: dict[str, Any] | None, case: Any = None
) -> ClaimBuildInput:
    data = dict(claim_data or {})
    if case is not None:
        if not str(data.get("court_name") or "").strip() and getattr(case, "court_name", None):
            data["court_name"] = case.court_name
        if not str(data.get("category") or "").strip() and getattr(case, "category", None):
            data["category"] = case.category
    return ClaimBuildInput.from_dict(data)


def _deterministic_sections(
    template: dict[str, Any], pack: Any, claim_data: dict[str, Any] | None, case: Any = None
) -> tuple[dict[str, SectionDraft], dict[str, Any]]:
    claim_input = _claim_input_from_context(claim_data, case)
    built = build_claim(claim_input)
    price_text = f"Цена иска: {built.get('claim_price') or 'не определена'} руб."
    if built.get("state_fee"):
        fee = built["state_fee"]
        price_text += (
            f"\nГосударственная пошлина (расчёт): {fee.get('amount_rub') or fee.get('amount')} руб."
            f"\nОснование: {fee.get('basis', '')}\n"
            "Размер рассчитан автоматически, льготы и подтверждение уплаты требуют проверки."
        )
    else:
        price_text += "\nГосударственная пошлина: [требует проверки]"

    facts_lines = []
    for f in claim_input.facts:
        prefix = f"{f.date}: " if f.date else "- "
        src = (
            f" [источник: {f.source_document}]"
            if f.source_document
            else f" [{NEEDS_REVIEW}: источник]"
        )
        facts_lines.append(prefix + (f.text or f"[{NEEDS_REVIEW}: обстоятельство]") + src)
    facts_text = (
        "\n".join(facts_lines) if facts_lines else f"[{NEEDS_REVIEW}: обстоятельства не указаны]"
    )

    calc_text = _calculation_text(claim_input, built)
    req_text = _request_text(claim_input)
    attach_text = _attachments_text(claim_input)
    parties_text = _parties_text(claim_input)
    header_text = claim_input.court_name or "[требует проверки: наименование суда]"
    if claim_input.court_address:
        header_text += f"\n{claim_input.court_address}"
    signature_text = (
        "Дата: «___» __________ ____ г.\n"
        "Подпись истца (представителя): ____________ / __________________ /"
    )

    legal_basis_text = _legal_basis_text(claim_input)

    mapping = {
        "header": header_text,
        "parties": parties_text,
        "price": price_text,
        "facts": facts_text,
        "legal_basis": legal_basis_text,
        "calculation": calc_text,
        "request": req_text,
        "attachments": attach_text,
        "signature": signature_text,
    }

    # build by template sections if present, else default order
    sections_def = template.get("sections") or [
        {"key": key, "name": CLAIM_SECTION_NAMES[key]} for key in CLAIM_SECTION_ORDER
    ]
    out: dict[str, SectionDraft] = {}
    for sec in sections_def:
        key = sec.get("key", "")
        name = sec.get("name", key)
        text = mapping.get(key, f"[{NEEDS_REVIEW}: раздел не сформирован]")
        needs_review = NEEDS_REVIEW in text or "требует проверки" in text.lower()
        gaps = []
        if key == "facts" and not claim_input.facts:
            gaps.append("обстоятельства не указаны")
        if key == "calculation" and not any(
            getattr(d, "amount", None) is not None for d in claim_input.demands
        ):
            gaps.append("расчёт не подтверждён суммами")
        if key == "legal_basis":
            if any(item.ref for item in claim_input.legal_basis):
                gaps.append("применение норм из иска требует проверки специалистом")
            else:
                gaps.append("нормы права не подтверждены источниками")
        if key == "attachments" and not any(a.name for a in claim_input.attachments):
            gaps.append("перечень приложений не указан; рекомендации не предоставлены")
        out[key] = SectionDraft(
            key=key,
            name=name,
            text=text,
            is_mock=False,
            needs_review=needs_review or bool(gaps),
            built_by="rules",
            gaps=gaps,
        )
    return out, built


def _parties_text(data: ClaimBuildInput) -> str:
    def fmt(label: str, p: Any) -> str:
        name = p.name or f"[{NEEDS_REVIEW}: {label}]"
        addr = p.address or f"[{NEEDS_REVIEW}: адрес]"
        lines = [f"{label}: {name}", f"Адрес/место нахождения: {addr}"]
        if p.identifiers:
            lines.append(f"Реквизиты: {p.identifiers}")
        if p.representative:
            lines.append(f"Представитель: {p.representative}")
        return "\n".join(lines)

    parts = [fmt("Истец", data.plaintiff), "", fmt("Ответчик", data.defendant)]
    for i, tp in enumerate(data.third_parties, start=1):
        parts.extend(["", fmt(f"Третье лицо {i}", tp)])
    return "\n".join(parts)


def _calculation_text(data: ClaimBuildInput, built: dict[str, Any]) -> str:
    lines = []
    total = Decimal("0")
    has_money = False
    for d in data.demands:
        parsed = parse_claim_amount(d.amount)
        label = d.description or d.kind
        if parsed is not None:
            value, amount_text = parsed
            has_money = True
            total += value
            extra = []
            if d.period_from or d.period_to:
                extra.append(f"период {d.period_from or '…'} — {d.period_to or '…'}")
            if d.basis:
                extra.append(d.basis)
            tail = f" ({'; '.join(extra)})" if extra else ""
            # Сумма должна быть подтверждена документом/расчётом; без указания
            # основания/источника — пометка проверки.
            src = "" if d.basis else " [требует проверки: подтвердите сумму документом]"
            lines.append(f"- {label}: {amount_text} руб.{tail}{src}")
        else:
            lines.append(f"- {label}: [{NEEDS_REVIEW}: сумма]")
    if has_money:
        lines.append(f"Итого: {_money_str(total)} руб.")
    if not lines:
        return f"[{NEEDS_REVIEW}: расчёт не может быть составлен без сумм и исходных данных]"
    lines.append("")
    lines.append(
        "Примечание: расчёт основан на введённых данных и подлежит проверке по документам."
    )
    return "\n".join(lines)


def _request_text(data: ClaimBuildInput) -> str:
    if not data.demands:
        return f"1. [{NEEDS_REVIEW}: сформулируйте требование]"
    lines = []
    for i, d in enumerate(data.demands, start=1):
        parsed = parse_claim_amount(d.amount)
        desc = (d.description or "").strip()
        if parsed is not None and desc:
            _value, amount_text = parsed
            compact_desc = desc.replace(" ", "").replace("\xa0", "").replace(",", ".")
            req = desc if amount_text in compact_desc else f"{desc} в размере {amount_text} руб."
        elif parsed is not None:
            req = f"Взыскать с ответчика в пользу истца {parsed[1]} руб."
        else:
            req = desc or f"[{NEEDS_REVIEW}: требование]"
        # Если сумма не подкреплена основанием/источником в данных — явно
        # помечаем необходимость проверки.
        if parsed is not None and not d.basis:
            req += " [требует проверки: подтвердите сумму документом]"
        lines.append(f"{i}. {req}")
    return "\n".join(lines)


def _legal_basis_text(data: ClaimBuildInput) -> str:
    norms = [item for item in data.legal_basis if item.ref]
    if not norms:
        return (
            f"[{NEEDS_REVIEW}: правовое обоснование требует подбора "
            "подтверждённых норм по материалам дела]"
        )
    lines = ["Как указано в исковом заявлении, требования основаны на следующих нормах:"]
    for norm in norms:
        src_parts: list[str] = []
        if norm.document_id:
            src_parts.append(f"источник: {norm.document_id}")
        if norm.fragment:
            src_parts.append(f"фрагмент: «{norm.fragment}»")
        src = f" ({'; '.join(src_parts)})" if src_parts else ""
        lines.append(f"- {norm.ref}{src}")
    lines.append("Применение норм требует проверки специалистом.")
    return "\n".join(lines)


def _attachments_text(data: ClaimBuildInput) -> str:
    provided = [a for a in data.attachments if a.name]
    if provided:
        return "\n".join(
            f"{i}. {a.name}" + (f" — {a.copies} экз." if a.copies else "")
            for i, a in enumerate(provided, start=1)
        )
    # Рекомендации конструктора не доказывают, что документы приложены.
    return f"1. [{NEEDS_REVIEW}: перечень приложений]"


def _collect_forbidden(text: str) -> list[str]:
    found = []
    for label, pat in FORBIDDEN_JUDGMENT_PATTERNS:
        if pat.search(text or ""):
            found.append(label)
    return found


def _strip_forbidden(text: str) -> tuple[str, list[str]]:
    found = _collect_forbidden(text)
    cleaned = text
    for _label, pat in FORBIDDEN_JUDGMENT_PATTERNS:
        if pat.search(cleaned):
            # Replace whole sentence fragments conservatively by marker
            cleaned = pat.sub("[недопустимая формулировка судебного акта удалена]", cleaned)
    return cleaned, found


#: Лимиты материалов под жёсткий context_length=2048 у Ollama-модели.
_MATERIALS_BUDGET = 1200
_MATERIALS_DOC_LIMIT = 4
_MATERIALS_DOC_CHARS = 450
_MATERIALS_CHUNK_CHARS = 900


def _bm25_select_documents(
    documents: dict[str, str],
    name: str,
    purpose: str,
    claim_data: dict[str, Any] | None,
) -> list[str]:
    """Отобрать релевантные файлы из большого набора (сценарий «400 файлов»).

    Первые попавшиеся документы при массовой загрузке почти наверняка не
    относятся к разделу. Строим локальный BM25-индекс по кускам документов
    (кусок важен, а не начало файла-шапки) и берём файлы с лучшим совпадением
    с названием раздела, назначением и данными конструктора.
    """
    try:
        index = BM25Index()
        for fname, text in documents.items():
            body = (text or "").strip()
            if not body:
                continue
            for offset in range(0, len(body), _MATERIALS_CHUNK_CHARS):
                index.add(
                    Document(
                        chunk_id=f"{fname}#{offset}",
                        text=body[offset : offset + _MATERIALS_CHUNK_CHARS],
                        filename=fname,
                    )
                )
        query = " ".join(p for p in (name, purpose, str(claim_data or "")[:400]) if p)
        results = index.search(query, limit=_MATERIALS_DOC_LIMIT)
        picked: list[str] = []
        seen: set[str] = set()
        for r in results:
            fname = r.embedding.filename or r.embedding.chunk_id.split("#", 1)[0]
            if fname in seen or fname not in documents:
                continue
            seen.add(fname)
            picked.append(fname)
            if len(picked) >= _MATERIALS_DOC_LIMIT:
                break
        if picked:
            return picked
    except Exception:
        logger.warning(
            "claim draft: BM25-отбор материалов не удался, берём первые файлы",
            exc_info=True,
        )
    return list(documents.keys())[:_MATERIALS_DOC_LIMIT]


def _select_materials(
    pack: Any,
    name: str,
    purpose: str,
    claim_data: dict[str, Any] | None,
) -> str:
    """Вернуть материалы дела в лимит символов (детерминированно)."""
    try:
        raw = dict(getattr(pack, "documents", {}) or {})
    except Exception:
        raw = {}
    documents = {n: (t or "") for n, t in raw.items() if (t or "").strip()}
    if not documents:
        return "Материалы дела отсутствуют."

    names = list(documents.keys())
    if len(names) <= _MATERIALS_DOC_LIMIT:
        selected = names[:_MATERIALS_DOC_LIMIT]
    else:
        selected = _bm25_select_documents(documents, name, purpose, claim_data)

    blocks = [f"[{n}]\n{(documents.get(n) or '')[:_MATERIALS_DOC_CHARS]}" for n in selected]
    materials = "\n\n".join(blocks) or "Материалы дела отсутствуют."
    if len(materials) > _MATERIALS_BUDGET:
        materials = materials[:_MATERIALS_BUDGET] + " …[материал сокращён под лимит контекста]"
    return materials


#: Затравки для второй попыт («допиши текст»). Это структура, а не факт:
#: модель получает начало фразы и продолжает её по материалам.
_SECTION_ANCHORS: dict[str, str] = {
    "legal_basis": "Требования истца основаны на следующих нормах:",
    "request": "На основании изложенного истец просит:",
    "calculation": "Расчёт суммы требований:",
    "facts": "Истец указывает следующие обстоятельства:",
}

#: Признаки того, что модель пересказала саму «допиши»-инструкцию.
_RETRY_ECHO_MARKERS: tuple[str, ...] = (
    "не пересказывай",
    "продолжи его",
    "начало текста:",
    "продолжение:",
    "только для сведений",
)


def _is_retry_echo(text: str) -> bool:
    low = (text or "").lower()
    return sum(1 for m in _RETRY_ECHO_MARKERS if m in low) >= 2


async def _retry_generate_section(
    provider: LLMProvider,
    system: str,
    key: str,
    name: str,
    purpose: str,
    materials: str,
    laws: str,
    claim_data: dict[str, Any] | None,
    settings: Settings,
) -> tuple[str, bool, list[str], bool, str, int, int] | None:
    """Вторая попытка: «допиши продолжение» вместо пересказа задания.

    Возвращает уже очищенный текст и метаданные, либо None, если повтор
    тоже ушёл в эхо/не удался. Первый промпт («Раздел: … Назначение: …
    Входные данные конструктора (JSON): …») 7B-модель пересказывает
    дословно; здесь пересказывать нечего — есть только затравка и материалы.
    """
    anchor = _SECTION_ANCHORS.get(key, f"Истец указывает по разделу «{name}»:")
    retry_user = (
        f"Текст раздела «{name}» уже начат. Продолжи его следующим "
        f"предложением, не пересказывай задание и не повторяй материалы.\n\n"
        f"Начало текста: {anchor}\n\n"
        f"Материалы (только для сведений, не пересказывай):\n<<<\n{materials}\n>>>\n\n"
        f"Нормы (только для сведений, не пересказывай):\n<<<\n{laws}\n>>>\n\n"
        f"Данные конструктора: {str(claim_data or {})[:500]}\n\n"
        f"Продолжение:"
    )
    request = LLMRequest(
        messages=[
            LLMMessage(role="system", content=system),
            LLMMessage(role="user", content=retry_user),
        ],
        role=LLMRole.GENERATION,
        temperature=0.1,
        max_tokens=settings.draft_max_tokens,
    )
    try:
        response = await provider.generate(request)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "claim draft: повторная генерация '%s' не удалась: %s", key, type(exc).__name__
        )
        return None
    text = response.text or ""
    cleaned, post_review = _postprocess(text, {"name": name, "key": key})
    cleaned, forbidden = _strip_forbidden(cleaned)
    if not cleaned or _is_prompt_echo(cleaned) or _is_retry_echo(text):
        return None
    usage = getattr(response, "usage", None)
    pt = getattr(usage, "prompt_tokens", 0) if usage else 0
    ct = getattr(usage, "completion_tokens", 0) if usage else 0
    return (
        cleaned,
        post_review,
        forbidden,
        getattr(response, "is_mock", False),
        getattr(response, "model", "") or "",
        pt,
        ct,
    )


async def _generate_text_section(
    key: str,
    name: str,
    pack: Any,
    provider: LLMProvider,
    claim_data: dict[str, Any] | None,
    purpose: str,
) -> SectionDraft:
    settings = get_settings()
    # Модели стенда держат контекст 32768 токенов, в сервисе стоит
    # num_ctx=8192 (см. OLLAMA_NUM_CTX). Но промпт всё равно держим
    # компактным: чем больше материала, тем чаще 7B пересказывает источник
    # вместо цитирования, а ответ ограничен draft_max_tokens=420. Поэтому
    # бюджет материалов — около 3800 знаков: этого хватает на ключевые
    # абзацы, и модель не тонет в собственном контексте.
    materials = _select_materials(pack, name, purpose, claim_data)
    law_blocks = []
    with contextlib.suppress(Exception):
        for block in (getattr(pack, "law_context", None) or [])[:4]:
            if block and not str(block).startswith("[TRACE_LEDGER_SUMMARY]"):
                law_blocks.append(str(block)[:400])
    laws = "\n\n".join(law_blocks) if law_blocks else "Подтверждённые тексты норм не предоставлены."
    if len(laws) > 1200:
        laws = laws[:1200] + " …[правовой контекст сокращён под лимит контекста]"

    system = (
        "Ты помогаешь подготовить черновик ИСКОВОГО ЗАЯВЛЕНИЯ (сторона истца), "
        "а не судебный акт. Пиши только по материалам и входным данным. "
        "Не выдумывай факты, суммы, даты, реквизиты и нормы. Запрещено писать как суд: "
        "нельзя 'суд установил', 'суд приходит к выводу', 'суд считает', "
        "'именем Российской Федерации', нельзя ссылаться на ст. 198 ГПК РФ и оформлять "
        "резолютивную часть. Каждую сумму, дату и норму указывай только при наличии "
        "источника в материалах/контексте; иначе ставь [требует проверки]. Ссылайся на "
        "нормы права только если они подтверждены в предоставленном правовом контексте; "
        "неподтверждённые нормы не утверждай."
    )
    user = (
        f"Раздел: {name}\nНазначение: {purpose}\n"
        f"Входные данные конструктора (JSON):\n{str(claim_data or {})[:700]}\n\n"
        f"Материалы дела:\n<<<\n{materials}\n>>>\n\n"
        f"Правовой контекст (только подтверждённые источники):\n<<<\n{laws}\n>>>\n\n"
        f"Сформируй текст раздела. Если данных недостаточно — явно укажи [{NEEDS_REVIEW}]."
    )
    request = LLMRequest(
        messages=[
            LLMMessage(role="system", content=system),
            LLMMessage(role="user", content=user),
        ],
        role=LLMRole.GENERATION,
        temperature=0.1,
        max_tokens=settings.draft_max_tokens,
    )
    try:
        response = await provider.generate(request)
        text = response.text or ""
        is_mock = getattr(response, "is_mock", False)
        model = getattr(response, "model", "") or ""
        usage = getattr(response, "usage", None)
        pt = getattr(usage, "prompt_tokens", 0) if usage else 0
        ct = getattr(usage, "completion_tokens", 0) if usage else 0
    except Exception as exc:  # noqa: BLE001
        return SectionDraft(
            key=key,
            name=name,
            text=f"[{NEEDS_REVIEW}: раздел не сформирован автоматически ({type(exc).__name__})]",
            is_mock=False,
            needs_review=True,
            built_by="rules",
            gaps=[f"ошибка генерации: {str(exc)[:120]}"],
        )

    cleaned, post_review = _postprocess(text or "", {"name": name, "key": key})
    cleaned, forbidden = _strip_forbidden(cleaned)

    # Модель пересказала задание — это не текст раздела. Сначала пробуем
    # вторую попытку в формате «допиши» (там пересказывать нечего); только
    # если и она вернула эхо — детерминированный текст по введённым данным.
    if _is_prompt_echo(cleaned):
        retry = await _retry_generate_section(
            provider, system, key, name, purpose, materials, laws, claim_data, settings
        )
        if retry is not None:
            (
                cleaned,
                post_review,
                forbidden,
                is_mock,
                model,
                pt,
                ct,
            ) = retry
        else:
            return SectionDraft(
                key=key,
                name=name,
                text=_fallback_section_text(key, claim_data, law_blocks),
                is_mock=is_mock,
                needs_review=True,
                built_by="rules",
                gaps=[
                    "модель вернула пересказ задания вместо текста раздела — "
                    "раздел собран по введённым данным"
                ],
                model=model,
                prompt_tokens=pt or 0,
                completion_tokens=ct or 0,
            )

    needs_review = (
        post_review
        or (NEEDS_REVIEW in cleaned)
        or bool(forbidden)
        or ("требует проверки" in cleaned.lower())
    )
    gaps = []
    if forbidden:
        needs_review = True
        gaps.append("удалены формулировки судебного акта: " + ", ".join(forbidden))
    if key == "legal_basis":
        if not law_blocks:
            needs_review = True
            gaps.append("нет подтверждённого правового контекста — нормы требуют проверки")
            if "требует проверки" not in cleaned.lower():
                cleaned += f"\n\n[{NEEDS_REVIEW}: нормы права не подтверждены источниками]"
        else:
            # KB-only: если есть ссылки на нормы, но подтверждений в контексте
            # нет — требуем проверку.
            cites = re.findall(r"\bст(?:атьи|\.|\s)?\s*\d+(?:\.\d+)?", cleaned or "", re.IGNORECASE)
            if cites:
                ctx_text = "\n".join(law_blocks)
                unconfirmed = [
                    c
                    for c in cites
                    if re.sub(r"\s+", " ", c.lower()) not in re.sub(r"\s+", " ", ctx_text.lower())
                ]
                if unconfirmed:
                    needs_review = True
                    gaps.append(
                        "есть ссылки на нормы без явного подтверждения в правовом контексте"
                    )
                    if "требует проверки" not in cleaned.lower():
                        cleaned += (
                            f"\n\n[{NEEDS_REVIEW}: подтвердите применимость норм по источникам]"
                        )
    if key in {"facts", "request", "calculation"}:
        has_amount = bool(
            re.search(r"\d[\d\s\u00a0]*([.,]\d{1,2})?\s*(?:руб|₽)", cleaned or "", re.IGNORECASE)
        )
        if (
            has_amount
            and "требует проверки" not in cleaned.lower()
            and "источник" not in cleaned.lower()
        ):
            # Суммы без явной привязки к источнику — помечаем.
            needs_review = True
            gaps.append("суммы без явной пометки источника/проверки")
            cleaned += f"\n[{NEEDS_REVIEW}: подтвердите суммы документами/расчётом]"
    return SectionDraft(
        key=key,
        name=name,
        text=cleaned,
        is_mock=is_mock,
        needs_review=needs_review,
        built_by="model",
        gaps=gaps,
        model=model,
        prompt_tokens=pt or 0,
        completion_tokens=ct or 0,
    )


async def generate_claim_draft(
    pack: Any,
    template: dict[str, Any],
    *,
    provider: LLMProvider | None = None,
    settings: Settings | None = None,
    case: Any = None,
    claim_data: dict[str, Any] | None = None,
    passport: dict[str, Any] | None = None,
) -> DraftResult:
    """Иск собирается детерминированно. LLM не вызывается.

    Паспорт дела остаётся приоритетным источником. Если его нет, сценарий
    конструктора использует только ``claim_data`` и карточку дела; недостающие
    сведения остаются маркерами проверки, а не заполняются догадками.
    """
    from app.drafting.claim_model import ClaimModel
    from app.drafting.claim_render import render_claim

    passport = passport or _find_passport(pack)
    auto_passport_report: dict[str, Any] | None = None
    if passport is None:
        if claim_data is None:
            from app.drafting.passport_from_claim import (
                extract_passport_from_claim,
                find_claim_document,
            )

            documents = getattr(pack, "documents", None) or {}
            claim_doc = find_claim_document(documents if isinstance(documents, dict) else {})
            if claim_doc is not None:
                doc_name, doc_text = claim_doc
                extraction = extract_passport_from_claim(
                    doc_text,
                    document_id=doc_name,
                    case_number_hint=str(
                        getattr(pack, "case_number", "") or getattr(case, "case_number", "") or ""
                    ),
                    court_hint=str(
                        getattr(pack, "court_name", "") or getattr(case, "court_name", "") or ""
                    ),
                    category_hint=str(getattr(case, "category", "") or ""),
                )
                claim_data = extraction.to_claim_data(
                    case_number_hint=str(getattr(pack, "case_number", "") or ""),
                    court_hint=str(getattr(pack, "court_name", "") or ""),
                    category_hint=str(getattr(case, "category", "") or ""),
                )
                auto_passport_report = extraction.completeness_report()
            else:
                message = (
                    "Для проекта иска нужен паспорт дела (00-ПАСПОРТ-ДЕЛА.json) "
                    "или заполненная форма конструктора иска. "
                    "Заполните данные через конструктор иска (POST /api/cases/{id}/claim) "
                    "или загрузите паспорт дела (PUT /api/cases/{id}/passport)."
                )
                return DraftResult(
                    case_number=str(
                        getattr(pack, "case_number", "") or getattr(case, "case_number", "") or ""
                    ),
                    sections=[
                        SectionDraft(
                            key="claim",
                            name="Проект искового заявления",
                            text=message,
                            is_mock=False,
                            needs_review=True,
                            built_by="rules",
                            gaps=[message],
                        )
                    ],
                    provider="rules",
                    text_override=message,
                )
        section_map, built = _deterministic_sections(template, pack, claim_data, case)
        if auto_passport_report is not None:
            auto_note = (
                "Паспорт дела собран автоматически из искового заявления; "
                "данные требуют проверки специалистом."
            )
            for section in section_map.values():
                section.needs_review = True
                section.gaps = [auto_note, *list(section.gaps)]
            built["auto_passport_from_claim"] = auto_passport_report
        result = DraftResult(
            case_number=str(
                getattr(pack, "case_number", "") or getattr(case, "case_number", "") or ""
            ),
            sections=list(section_map.values()),
            provider="rules",
        )
        skeleton = str(built.get("skeleton") or "")
        # Точный маркер добавляется в в конец текста, и в разделы: иначе
        # API отображал бы большое сообщение в skeleton и терял детали марки.
        result.text_override = re.sub(
            r"ТРЕБУЕТ ПРОВЕРКИ", NEEDS_REVIEW, skeleton, flags=re.IGNORECASE
        )
        if auto_passport_report is not None:
            # Динамический атрибут: отчёт для API, контракт DraftResult не меняется.
            result.auto_passport_report = auto_passport_report  # type: ignore[attr-defined]
        return result

    try:
        model = ClaimModel.from_passport(passport)
    except Exception:
        model = None
    if model is not None:
        rendered = render_claim(model)
        sections = [
            SectionDraft(
                key=section.key,
                name=section.name,
                text=section.text,
                is_mock=False,
                built_by="rules",
                needs_review=False,
                citations=[],
                gaps=[],
            )
            for section in rendered.sections
        ]
        result = DraftResult(
            case_number=str(passport.get("case", {}).get("number", "")),
            sections=sections,
            provider="rules",
            model="",
        )
        result.text_override = rendered.text
        return result

    # Паспорт есть, но не эталонной формы (например, собран из иска).
    # Собираем детерминированный проект из данных, не выдумывая.
    effective_claim_data = claim_data
    if effective_claim_data is None:
        from app.drafting.passport_from_claim import (
            extract_passport_from_claim,
            find_claim_document,
        )

        documents = getattr(pack, "documents", None) or {}
        claim_doc = find_claim_document(documents if isinstance(documents, dict) else {})
        if claim_doc is not None:
            doc_name, doc_text = claim_doc
            extraction = extract_passport_from_claim(
                doc_text,
                document_id=doc_name,
                case_number_hint=str(
                    getattr(pack, "case_number", "") or getattr(case, "case_number", "") or ""
                ),
                court_hint=str(
                    getattr(pack, "court_name", "") or getattr(case, "court_name", "") or ""
                ),
                category_hint=str(getattr(case, "category", "") or ""),
            )
            effective_claim_data = extraction.to_claim_data(
                case_number_hint=str(getattr(pack, "case_number", "") or ""),
                court_hint=str(getattr(pack, "court_name", "") or ""),
                category_hint=str(getattr(case, "category", "") or ""),
            )
    section_map, built = _deterministic_sections(template, pack, effective_claim_data, case)
    result = DraftResult(
        case_number=str(
            getattr(pack, "case_number", "") or getattr(case, "case_number", "") or ""
        ),
        sections=list(section_map.values()),
        provider="rules",
    )
    skeleton = str(built.get("skeleton") or "")
    result.text_override = re.sub(
            r"ТРЕБУЕТ ПРОВЕРКИ", NEEDS_REVIEW, skeleton, flags=re.IGNORECASE
    )
    return result


def _find_passport(pack: Any) -> dict[str, Any] | None:
    import json

    for text in (getattr(pack, "documents", {}) or {}).values():
        body = (text or "").strip()
        if not body.startswith("{") or "case-passport" not in body[:200]:
            continue
        try:
            data: dict[str, Any] = json.loads(body)
        except ValueError:
            continue
        if str(data.get("schema", "")).startswith("case-passport/"):
            return data
    return None


_SANITIZED_MARKER = "недопустимая формулировка судебного акта удалена"

#: Признаки того, что модель пересказала задание вместо текста раздела.
#: Наблюдалось на 7B-модели: в раздел попадал сам промпт («Назначение: …,
#: Входные данные конструктора (JSON): …»). Юристу такой текст бесполезен,
#: а выглядит он как готовый раздел — поэтому это отдельный гейт.
_PROMPT_ECHO_MARKERS: tuple[str, ...] = (
    "входные данные конструктора",
    "назначение:",
    "правовой контекст",
    "сформируй текст раздела",
    "материалы дела:",
    "раздел:",
)


def _is_prompt_echo(text: str) -> bool:
    low = (text or "").lower()
    return sum(1 for marker in _PROMPT_ECHO_MARKERS if marker in low) >= 2


def _fallback_section_text(
    key: str, claim_data: dict[str, Any] | None, law_blocks: list[str]
) -> str:
    """Детерминированный текст раздела, когда модель непригодна."""
    if key == "facts":
        data = _claim_input_from_context(claim_data)
        lines: list[str] = []
        for f in data.facts:
            prefix = f"{f.date}: " if f.date else "- "
            src = (
                f" [источник: {f.source_document}]"
                if f.source_document
                else f" [{NEEDS_REVIEW}: источник]"
            )
            lines.append(prefix + (f.text or f"[{NEEDS_REVIEW}: обстоятельство]") + src)
        if lines:
            return "\n".join(lines)
        return f"[{NEEDS_REVIEW}: обстоятельства не указаны]"
    if key == "legal_basis":
        if law_blocks:
            return (
                f"[{NEEDS_REVIEW}: нормы права не подтверждены источниками — "
                "подберите и проверьте применимые нормы]"
            )
        return (
            f"[{NEEDS_REVIEW}: правовое обоснование не сформировано — "
            "нормы права не подтверждены источниками]"
        )
    return f"[{NEEDS_REVIEW}: раздел не сформирован автоматически]"


def verify_claim_draft(
    draft: DraftResult,
    pack: Any,
    claim_data: dict[str, Any] | None = None,
    *,
    passport: Any = None,
    mode: str = "draft",
) -> VerificationReport:
    """Проверка иска по модели и паспорту. Без паспорта документ блокируется."""
    from app.drafting.claim_model import ClaimModel
    from app.ingestion.passport import find_passport_in_pack
    from app.verification.claim_model_checks import merge_law_not_found, verify_claim_model

    source = passport or find_passport_in_pack(pack)
    if source is None:
        report = VerificationReport(status=VerificationStatus.BLOCKED)
        report.issues.append(
            Issue(
                type=IssueType.INCOMPLETE,
                severity=Severity.CRITICAL,
                text="",
                reason=(
                    "X13: в материалах нет 00-ПАСПОРТ-ДЕЛА.json — "
                    "детерминированный иск не из чего собрать и не с чем сверить"
                ),
                section="claim",
            )
        )
        report.claim_proof_summary = {"p0_count": 1, "document_kind": "claim"}
        return report

    try:
        model = ClaimModel.from_passport(source.as_dict())
    except Exception as exc:
        report = VerificationReport(status=VerificationStatus.BLOCKED)
        report.issues.append(
            Issue(
                type=IssueType.INCOMPLETE,
                severity=Severity.CRITICAL,
                text="",
                reason=(
                    "Паспорт есть, но его данных недостаточно для проекта иска: "
                    f"{type(exc).__name__}. Требуется проверка/заполнение паспорта."
                ),
                section="claim",
            )
        )
        report.claim_proof_summary = {"p0_count": 1, "document_kind": "claim"}
        return report
    text = draft.text_override or draft.text
    result = verify_claim_model(model, text, passport=source, mode=mode)
    claim_report = result.to_report(sections_checked=len(draft.sections) or 1)
    law_report = verify_draft(draft, pack, get_settings())
    law_issues = [issue for issue in law_report.issues if issue.type is IssueType.LAW_NOT_FOUND]
    return merge_law_not_found(claim_report, law_issues)
