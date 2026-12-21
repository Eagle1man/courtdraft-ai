"""Мини-агент дозаполнения: 5 вариантов формулировки + «свой вариант».

Работает по проблемным местам черновика (метки ``[требует проверки]``,
замечания проверки). Ничего не применяется автоматически: человек выбирает
вариант или пишет свой, и только после этого сохраняется новая версия.

Модель (7B) пишет текст формулировок; схему и гейты собирает детерминированный
код — 7B плохо держит строгий JSON (замер: schema_valid 0.0 на golden-eval).
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

from app.llm.base import LLMMessage, LLMProvider, LLMRequest, LLMRole

#: Метки, которые считаются проблемными местами.
_GAP_RE = re.compile(
    r"\[\s*требует проверки[^\]]*\]"
    r"|\[\s*ТРЕБУЕТ ПРОВЕРКИ[^\]]*\]"
    r"|ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ"
    r"|\[\s*недопустимая формулировка судебного акта удалена\s*\]",
    re.IGNORECASE,
)

#: Формулировки судебного акта недопустимы в иске (как и в claim_draft).
_FORBIDDEN_RE = re.compile(
    r"\bсуд(?:ом)?\s+установ|"
    r"\bсуд(?:ом)?\s+при[хш][оё]д\w*\s+к\s+вывод|"
    r"\bсуд(?:ом)?\s+счита|"
    r"\bименем\s+Российской\s+Федерации|"
    r"\bст\.?\s*198\s+ГПК",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class GapSpot:
    """Одно проблемное место в тексте проекта."""

    spot_id: str
    start: int
    end: int
    original: str
    section: str
    reason: str
    context: str


def find_gap_spots(text: str) -> list[GapSpot]:
    """Найти метки «требует проверки»/санитации и вырезать контекст вокруг."""
    result: list[GapSpot] = []
    for index, match in enumerate(_GAP_RE.finditer(text or "")):
        start = max(0, match.start() - 220)
        end = min(len(text), match.end() + 220)
        before = text[: match.start()]
        header = re.findall(r"(?m)^\s*([А-ЯЁA-Z][А-ЯЁA-Zа-яёa-z\s]{2,60})\s*$", before)
        result.append(
            GapSpot(
                spot_id=f"spot-{index}",
                start=match.start(),
                end=match.end(),
                original=match.group(0),
                section=(header[-1].strip() if header else ""),
                reason=(
                    "не подтверждён источник/норма"
                    if "проверки" in match.group(0).lower()
                    else "удалена недопустимая формулировка"
                ),
                context=text[start:end].strip(),
            )
        )
    return result


def _source_quote(sources: list[dict[str, Any]], limit: int = 3) -> str:
    """Короткая справочная строка из источников дела."""
    parts: list[str] = []
    for item in sources[:limit]:
        doc = str(item.get("document") or item.get("source") or "").strip()
        quote = str(item.get("quote") or item.get("content") or "").strip()
        if quote:
            parts.append(f"{doc}: «{quote[:180]}»" if doc else f"«{quote[:180]}»")
    return "\n".join(parts)


def _clean_variant(raw: str) -> str:
    """Убрать нумерацию/маркеры ответа модели и запретные формулировки."""
    text = re.sub(r"^\s*(?:\d+[\.\)]|[-*•])\s*", "", (raw or "").strip())
    text = re.sub(r"^\s*(?:вариант\s*\d+\s*[:—-]?\s*)", "", text, flags=re.IGNORECASE)
    text = _FORBIDDEN_RE.sub("[недопустимая формулировка удалена]", text)
    return text.strip()[:600]


def _deterministic_variants(spot: GapSpot, sources: list[dict[str, Any]]) -> list[str]:
    """Резервные варианты без модели:陈述 источника + явная проверка."""
    quote = _source_quote(sources)
    base = f"[требует проверки: подтвердите '{spot.original.strip()}' документами дела]"
    variants = [
        base,
        f"Обстоятельство подлежит подтверждению материалами дела. {base}",
    ]
    if quote:
        variants.append(f"Согласно материалам дела: {quote}. {base}")
        variants.append(f"Сведения уточняются по документам: {quote}. {base}")
    while len(variants) < 5:
        variants.append(f"Уточнить и подтвердить: {spot.original.strip()}. [требует проверки]")
    return variants[:5]


async def suggest_variants(
    spot: GapSpot,
    sources: list[dict[str, Any]],
    provider: LLMProvider | None,
    document_kind: str,
    *,
    use_llm: bool = True,
) -> list[str]:
    """Вернуть ровно 5 вариантов для одного проблемного места.

    Модель даёт свободный текст (пять строк), гейты и добор до пяти — код.
    При любом сбое/невалидном ответе — детерминированные варианты.
    """
    fallback = _deterministic_variants(spot, sources)
    if not use_llm or provider is None:
        return fallback

    system = (
        "Ты помогаешь юристу дозаполнить черновик. "
        "Предложи ровно 5 разных вариантов формулировки для указанного места. "
        "Не выдумывай суммы, даты, нормы и реквизиты. "
        "Не пиши как суд (нельзя «суд установил», «именем Российской Федерации», ст. 198 ГПК). "
        "Каждый вариант — одна строка, без нумерации и пояснений."
    )
    prompt = (
        "Вид документа: "
        f"{'исковое заявление' if document_kind == 'claim' else 'проект судебного акта'}.\n"
        f"Проблемное место: {spot.original}\n"
        f"Контекст: {spot.context[:700]}\n"
        f"Источники дела:\n{_source_quote(sources) or 'нет'}\n\n"
        "Пять вариантов (по одному на строку):"
    )
    request = LLMRequest(
        messages=[
            LLMMessage(role="system", content=system),
            LLMMessage(role="user", content=prompt),
        ],
        role=LLMRole.GENERATION,
        temperature=0.2,
        max_tokens=420,
    )
    try:
        response = await provider.generate(request)
    except Exception:  # noqa: BLE001
        return fallback
    raw = (response.text or "").splitlines()
    variants: list[str] = []
    for line in raw:
        cleaned = _clean_variant(line)
        if not cleaned or len(cleaned) < 8:
            continue
        if re.search(r"^\s*(?:system|user|assistant)\s*:", cleaned, re.IGNORECASE):
            continue
        if "Входные данные конструктора" in cleaned or "Назначение:" in cleaned:
            continue
        if "[недопустимая формулировка удалена]" in cleaned:
            continue
        variants.append(cleaned)
        if len(variants) == 5:
            break
    if len(variants) < 5:
        variants.extend(fallback[: 5 - len(variants)])
    return variants[:5]


def apply_variant(text: str, spot: GapSpot, chosen: str) -> str:
    """Заменить метку выбранной формулировкой; изменения видит человек."""
    chosen_clean = _clean_variant(chosen)
    if not chosen_clean:
        raise ValueError("Пустая формулировка")
    marker = "[требует проверки]"
    if "требует проверки" not in chosen_clean.lower():
        chosen_clean = f"{chosen_clean} {marker}"
    return text[: spot.start] + chosen_clean + text[spot.end :]


def new_spot_id() -> str:
    """Идентификатор для кастомного варианта (не используется в индексе)."""
    return f"custom-{uuid.uuid4().hex[:8]}"
