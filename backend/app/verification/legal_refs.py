"""Нормативные ссылки: существование и применимость — разные проверки.

Этап 5 ТЗ. Главное правило: существование статьи не доказывает её
применимость, а наличие цитаты — правильность квалификации. Поэтому
здесь два независимых шага:

1. `check_existence` — есть ли такая статья в базе законодательства и
   действует ли она на дату.
2. `check_applicability` — применима ли норма к обстоятельствам дела
   (делегируется `forbidden_refs`, где правила по виду договора).

Проверка не решает за судью: она показывает, что именно не подтверждено.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from app.verification.forbidden_refs import check_forbidden_refs
from app.verification.laws import LawRegistry

#: «п. 4 ч. 1 ст. 23 ГПК РФ», «ст. 309 ГК РФ», «ст. 333 ГК РФ».
_REF_RE = re.compile(
    r"(?:п(?:\.|ункт)\s*(?P<point>\d+(?:\.\d+)?)\s*)?"
    r"(?:ч(?:\.|асти)\s*(?P<part>\d+)\s*)?"
    r"ст(?:\.|атьи)\s*(?P<article>\d+(?:\.\d+)?)\s*"
    r"(?:(?P<code>ГПК|АПК|УПК|КАС|ГК|СК|ТК|НК|ЖК|ЗК|БК|УК|КОАП)"
    r"(?:\s*РФ|\s*кодекс\w*)?)?",
    re.IGNORECASE,
)

_CODES = {
    "ГК": "ГК", "ГПК": "ГПК", "НК": "НК", "КАС": "КАС",
    "АПК": "АПК", "ТК": "ТК", "СК": "СК", "УК": "УК",
    "УПК": "УПК", "ЖК": "ЖК", "ЗК": "ЗК", "БК": "БК", "КОАП": "КОАП",
}

_CODE_NAME_ALIASES: tuple[tuple[str, str], ...] = (
    ("ГРАЖДАНСКОГО ПРОЦЕССУАЛЬНОГО", "ГПК"),
    ("АРБИТРАЖНОГО ПРОЦЕССУАЛЬНОГО", "АПК"),
    ("УГОЛОВНО-ПРОЦЕССУАЛЬНОГО", "УПК"),
    ("ГРАЖДАНСКОГО", "ГК"),
    ("СЕМЕЙНОГО", "СК"),
    ("ТРУДОВОГО", "ТК"),
    ("НАЛОГОВОГО", "НК"),
    ("ЖИЛИЩНОГО", "ЖК"),
    ("ЗЕМЕЛЬНОГО", "ЗК"),
    ("БЮДЖЕТНОГО", "БК"),
    ("УГОЛОВНОГО", "УК"),
    ("УГОЛОВНО-ИСПОЛНИТЕЛЬНОГО", "УИК"),
    ("АДМИНИСТРАТИВНОГО", "КОАП"),
    ("ГПК", "ГПК"),
    ("АПК", "АПК"),
    ("УПК", "УПК"),
    ("ГК", "ГК"),
    ("СК", "СК"),
    ("ТК", "ТК"),
    ("НК", "НК"),
    ("ЖК", "ЖК"),
    ("ЗК", "ЗК"),
    ("БК", "БК"),
    ("УК", "УК"),
    ("КАС", "КАС"),
    ("КОАП", "КОАП"),
)
_SENTENCE_BREAK_RE = re.compile(r"[.!?](?:\s+|$)|\n")
_ABBREV_TAILS = (
    "ст", "п", "ч", "пп", "абз", "подп", "г", "руб", "коп",
    "тыс", "млн", "ул", "кв", "стр", "д", "т", "см", "№",
)


def _same_sentence_preceding_segment(text: str, pos: int) -> str:
    start = text.rfind("\n\n", 0, pos)
    start = 0 if start == -1 else start + 2
    segment = text[start:pos]
    cut = 0
    for m in _SENTENCE_BREAK_RE.finditer(segment):
        end = m.end()
        tail_before = segment[: m.start()].rstrip().lower()
        if tail_before.endswith(_ABBREV_TAILS):
            continue
        if m.group(0).startswith(".") and tail_before:
            last = tail_before[-1]
            prev = tail_before[-2] if len(tail_before) > 1 else ""
            if last.isalpha() and not prev.isalpha():
                continue
        cut = end
    return segment[cut:]


def _nearest_preceding_code_name(text: str, pos: int) -> str:
    segment = _same_sentence_preceding_segment(text, pos)
    upper = segment.upper()
    best_pos = -1
    best_len = -1
    best_code = ""
    for name, code in _CODE_NAME_ALIASES:
        start = 0
        while True:
            idx = upper.find(name, start)
            if idx == -1:
                break
            start = idx + 1
            before = upper[idx - 1] if idx > 0 else ""
            after_idx = idx + len(name)
            after = upper[after_idx] if after_idx < len(upper) else ""
            if before and (before.isalpha() or before == "-"):
                continue
            if after and (after.isalpha() or after == "-"):
                continue
            if idx > best_pos or (idx == best_pos and len(name) > best_len):
                best_pos = idx
                best_len = len(name)
                best_code = code
    return best_code


@dataclass(frozen=True)
class LegalRef:
    """Разобранная ссылка на норму."""

    code: str
    article: str
    part: str = ""
    point: str = ""

    def label(self) -> str:
        pieces: list[str] = []
        if self.point:
            pieces.append(f"п. {self.point}")
        if self.part:
            pieces.append(f"ч. {self.part}")
        pieces.append(f"ст. {self.article}")
        pieces.append(f"{self.code} РФ")
        return " ".join(pieces)


@dataclass(frozen=True)
class LegalFinding:
    """Результат проверки нормативной ссылки."""

    check_id: str  # LAW_NOT_FOUND | LAW_NOT_IN_EFFECT | LAW_NOT_APPLICABLE
    severity: str
    reason: str
    fragment: str = ""


def parse_refs(text: str) -> list[LegalRef]:
    """Выделить нормативные ссылки из текста."""
    refs: list[LegalRef] = []
    for match in _REF_RE.finditer(text or ""):
        raw_code = match.group("code")
        code = _CODES.get(raw_code.upper()) if raw_code else None
        if code is None and not raw_code:
            inferred = _nearest_preceding_code_name(text or "", match.start())
            code = _CODES.get(inferred) if inferred else None
        if code is None:
            continue
        refs.append(
            LegalRef(
                code=code,
                article=match.group("article"),
                part=match.group("part") or "",
                point=match.group("point") or "",
            )
        )
    return refs


def check_existence(
    text: str,
    laws_dir: Path,
    *,
    on_date: date | None = None,
) -> list[LegalFinding]:
    """Существует ли норма и действует ли она на дату."""
    registry = LawRegistry.load(laws_dir)
    findings: list[LegalFinding] = []
    seen: set[tuple[str, str]] = set()

    for ref in parse_refs(text):
        key = (ref.code, ref.article)
        if key in seen:
            continue
        seen.add(key)

        if not registry.contains(ref.code, ref.article):
            findings.append(
                LegalFinding(
                    check_id="LAW_NOT_FOUND",
                    severity="HIGH",
                    reason=f"{ref.label()}: такой статьи нет в базе законодательства",
                    fragment=ref.label(),
                )
            )
            continue

        if not registry.in_force(ref.code, ref.article, on_date):
            findings.append(
                LegalFinding(
                    check_id="LAW_NOT_IN_EFFECT",
                    severity="HIGH",
                    reason=registry.missing(ref.code, ref.article, on_date),
                    fragment=ref.label(),
                )
            )
    return findings


def check_applicability(
    text: str, *, supply: bool = False
) -> list[LegalFinding]:
    """Применима ли норма к обстоятельствам дела.

    Существование проверено отдельно: здесь только несоответствие
    нормы виду спора.
    """
    findings: list[LegalFinding] = []
    for item in check_forbidden_refs(text, supply=supply):
        findings.append(
            LegalFinding(
                check_id="LAW_NOT_APPLICABLE",
                severity="HIGH",
                reason=getattr(item, "reason", str(item)),
                fragment=getattr(item, "fragment", ""),
            )
        )
    return findings
