"""Каркас решения по акту судьи (расширение раздела 15).

Модуль отдаёт **структуру**, а не текст: какие разделы есть в решении этого
судьи, в каком порядке и где они начинаются. Контур А подставляет свои факты и
нормы; никакой генерации и никакого «пересказа за судью» здесь нет.

Зачем это нужно: у судей устойчивая манера — порядок разделов, место
«Руководствуясь», формулировка резолютивной части. Проект, собранный по каркасу
акта этого же судьи, читается привычнее. Решение всё равно принимает человек.
"""

from __future__ import annotations

import re
from typing import Literal

from models import DecisionTemplate, DocCandidate, SectionName, TemplateSection

# Маркеры проверяются по порядку, но смещения потом сортируются: документ
# может содержать «УСТАНОВИЛ» раньше «Именем…» в цитате.
_MARKERS: tuple[tuple[SectionName, re.Pattern[str]], ...] = (
    ("header", re.compile(r"Именем\s+Российской\s+Федерации", re.IGNORECASE)),
    ("facts", re.compile(r"\bУСТАНОВИЛ\b")),
    ("motivation", re.compile(r"\bРуководствуясь\b", re.IGNORECASE)),
    ("operative", re.compile(r"\b(?:РЕШИЛ|ПРИГОВОРИЛ)\b")),
)

_CRIMINAL = re.compile(r"\bПРИГОВОРИЛ\b")
_CIVIL = re.compile(r"\bРЕШИЛ\b")


def build_template(
    document: DocCandidate,
    doc_ref: str,
    *,
    judge_key: str | None = None,
) -> DecisionTemplate:
    """Собрать каркас по тексту акта. Отсутствующие разделы — в ``missing``."""
    text = document.text
    found: list[tuple[SectionName, int]] = []
    missing: list[str] = []

    for name, pattern in _MARKERS:
        match = pattern.search(text)
        if match is None:
            missing.append(name)
            continue
        found.append((name, match.start()))

    found.sort(key=lambda pair: pair[1])

    sections: list[TemplateSection] = []
    for index, (name, start) in enumerate(found):
        end = found[index + 1][1] if index + 1 < len(found) else len(text)
        if end > start:
            sections.append(TemplateSection(name=name, start=start, end=end))

    kind: Literal["civil", "criminal", "unknown"]
    if _CRIMINAL.search(text):
        kind = "criminal"
    elif _CIVIL.search(text):
        kind = "civil"
    else:
        kind = "unknown"

    return DecisionTemplate(
        doc_ref=doc_ref,
        judge_key=judge_key,
        kind=kind,
        sections=sections,
        missing=tuple(missing),
    )
