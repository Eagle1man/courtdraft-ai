"""Сборка резолютивной части определения по правилам.

Определение — не решение: преамбула «ОПРЕДЕЛИЛ:», а не «РЕШИЛ:».
Формулировки берутся из материалов дела консервативно: система не
подставляет сумму иска как сумму мирового соглашения и не придумывает
условия. Если факт не подтверждён материалами — остаётся пробел/пометка.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.drafting.operative import _amount


@dataclass
class DeterminationPart:
    """Собранное определение и пробелы для проверки."""

    items: list[str] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)

    def render(self) -> str:
        if not self.items:
            return "ОПРЕДЕЛИЛ:\n\nОпределение по существу требует проверки специалистом."
        body = "\n".join(f"{i}. {item}" for i, item in enumerate(self.items, start=1))
        text = "ОПРЕДЕЛИЛ:\n" + body
        return text


def _materials_text(pack: Any) -> str:
    docs = getattr(pack, "documents", None) or {}
    if isinstance(docs, dict):
        return "\n".join(str(v) for v in docs.values())
    return ""


def _has(text: str, pattern: str) -> bool:
    return bool(re.search(pattern, text, re.IGNORECASE))


def _settlement_clause(text: str) -> str | None:
    """Предложение/фрагмент с условиями мирового соглашения и суммой."""
    # Ищем фрагменты, где стороны договариваются о выплате конкретной суммы.
    # Берём цитату из материалов, а не извлекаем сумму отдельно.
    patterns = [
        r"[^.\n]{0,120}(?:обязуется\s+выплатить|выплачивает|выплатить)[^.\n]{0,240}\d[\d\s]*[.,]?\d*\s*(?:руб|₽)[^.\n]{0,80}",
        r"[^.\n]{0,120}миров\w*\s+соглашени\w*[^.\n]{0,240}\d[\d\s]*[.,]?\d*\s*(?:руб|₽)[^.\n]{0,80}",
    ]
    for pattern in patterns:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            frag = re.sub(r"\s+", " ", m.group(0)).strip(" .;:\n\t")
            if len(frag) >= 20:
                return frag
    return None


def _fee_amount(pack: Any) -> tuple[int, int] | None:
    """Сумма госпошлины из пакета (рубли, копейки) или None."""
    try:
        from app.drafting.requirements import extract_fee_and_costs

        fee, _costs = extract_fee_and_costs(pack)
    except Exception:  # noqa: BLE001
        return None
    if fee is None:
        return None
    try:
        value = float(fee)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    whole = int(value)
    kopecks = round((value - whole) * 100)
    return whole, kopecks


def build_determination(pack: Any) -> DeterminationPart:
    """Собрать определение по материалам дела."""
    text = _materials_text(pack)
    part = DeterminationPart()

    settlement = _has(text, r"миров\w*\s+соглашени")
    terminate = _has(text, r"прекратить\s+производство|прекращени\w*\s+производства")
    leave = _has(text, r"оставить\s+(?:заявление\s+)?без\s+рассмотрения|без\s+рассмотрения")
    refuse = _has(text, r"отказ\w*\s+(?:истца\s+)?от\s+иска")
    settlement_approval = settlement and (
        terminate
        or _has(text, r"утвердить\s+мировое|утверждени\w*\s+миров")
        or _has(text, r"ходатайств\w*\s+об\s+утверждени")
    )

    if settlement_approval:
        part.items.append("Утвердить мировое соглашение, заключённое между сторонами.")
        if terminate or settlement:
            part.items.append("Производство по делу прекратить.")
            if not terminate:
                part.gaps.append(
                    "прекращение производства прямо не указано в видимых материалах — проверьте"
                )
        clause = _settlement_clause(text)
        if clause:
            part.items.append(f"Условия мирового соглашения (из материалов дела): «{clause}».")
            part.gaps.append(
                "условия мирового соглашения приведены цитатой — проверьте формулировку"
            )
        else:
            part.gaps.append(
                "текст условий мирового соглашения в материалах не найден — "
                "изложите условия по документу"
            )
        part.items.append(
            "Определение основано на положениях ст. 39, 173, 220, 221 Гражданского "
            "процессуального кодекса Российской Федерации."
        )
        part.items.append(
            "Определение может быть обжаловано в суд апелляционной инстанции в порядке и сроки, "
            "предусмотренные процессуальным законом (частная жалоба)."
        )
        part.gaps.append(
            "проверьте срок, порядок подачи частной жалобы и распределение судебных расходов"
        )
    elif leave:
        part.items.append("Оставить заявление без рассмотрения.")
        part.items.append(
            "Разъяснить последствия, предусмотренные ст. 223 Гражданского "
            "процессуального кодекса Российской Федерации."
        )
        part.items.append(
            "Определение основано на положениях ст. 222, 223, 225 Гражданского "
            "процессуального кодекса Российской Федерации."
        )
        part.items.append(
            "Определение может быть обжаловано в суд апелляционной инстанции в порядке и сроки, "
            "предусмотренные процессуальным законом (частная жалоба)."
        )
        part.gaps.append(
            "проверьте срок, порядок подачи частной жалобы и вопрос о судебных расходах"
        )
    elif refuse and terminate:
        part.items.append("Принять отказ истца от иска.")
        part.items.append("Производство по делу прекратить.")
        part.items.append(
            "Определение основано на положениях ст. 39, 173, 220, 221 Гражданского "
            "процессуального кодекса Российской Федерации."
        )
        part.items.append(
            "Определение может быть обжаловано в суд апелляционной инстанции в порядке и сроки, "
            "предусмотренные процессуальным законом (частная жалоба)."
        )
        part.gaps.append(
            "проверьте срок, порядок подачи частной жалобы и распределение судебных расходов"
        )
    elif terminate:
        part.items.append("Производство по делу прекратить.")
        part.items.append(
            "Определение основано на положениях ст. 220, 221 Гражданского "
            "процессуального кодекса Российской Федерации."
        )
        part.items.append(
            "Определение может быть обжаловано в суд апелляционной инстанции в порядке и сроки, "
            "предусмотренные процессуальным законом (частная жалоба)."
        )
        part.gaps.append(
            "проверьте срок, порядок подачи частной жалобы и распределение судебных расходов"
        )
    else:
        part.items.append("Определение по существу требует проверки специалистом.")
        part.gaps.append("тип определения не установлен по материалам — проверьте основание")

    # Возврат пошлины — только при явной ссылке на 333.40 НК РФ и найденной сумме.
    if _has(text, r"333\.40"):
        fee = _fee_amount(pack)
        if fee is not None:
            whole, kop = fee
            part.items.append(
                f"Возвратить истцу государственную пошлину в размере {_amount(whole, kop)} "
                "(п. 3 ст. 333.40 Налогового кодекса Российской Федерации)."
            )
            part.gaps.append(
                "сумма государственной пошлины взята из материалов — проверьте реквизиты возврата"
            )
        else:
            part.gaps.append(
                "в материалах упомянут возврат пошлины (ст. 333.40 НК РФ), но сумма не установлена"
            )

    if not part.items:
        part.gaps.append("не удалось сформировать пункты определения")
    return part
