"""Verification Engine (Фаза 10, ТЗ п.28, п.29).

Проверяет сгенерированный проект на соответствие материалам дела.

Ключевая идея: проверка НЕ доверяет модели. Модель в 1.5B на CPU
выдумывает суммы и факты чаще, чем пишет хорошо, поэтому все числа
сверяются с пакетом доказательств регулярками, а не словами модели
о том, что «всё соответствует материалам».

Проверки:
- числа в тексте, которых нет в материалах (главный источник ошибок);
- ссылки на нормы права без соответствующего блока в материалах;
- разделы, помеченные моделью как требующие проверки;
- разделы, для которых в материалах нет данных вообще;
- разделы без единой ссылки на источник.
"""

from __future__ import annotations

import ntpath
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from app.agents.draft_agent import NEEDS_REVIEW, DraftResult
from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.config import Settings, get_settings
from app.drafting.operative import DEFAULT_LEGAL_BASIS
from app.drafting.requirements import confirm_claim_amounts, extract_requirements
from app.drafting.section_quality import motivating_shortcoming
from app.drafting.totals import total_from_texts
from app.guardrails import check_materials, check_output
from app.verification.calculation_graph import CalcFinding, compare_calculation_tables
from app.verification.claim_checks import (
    ClaimFinding,
    check_attachments,
    check_contributory_fault,
    check_deadline_contradiction,
    check_facts_contradiction,
    check_penalty,
    check_wrong_defendant,
)
from app.verification.claim_checks import (
    check_qualification as check_claim_qualification,
)
from app.verification.claim_totals import TotalFinding, check_totals
from app.verification.date_engine import DateFinding
from app.verification.date_engine import check_limitation as check_case_limitation
from app.verification.evidence_assessment import (
    AssessmentCriterion,
    assessment_of,
    check_evidence_assessment,
)
from app.verification.forbidden_refs import check_forbidden_refs
from app.verification.gaps import apply_answers, find_gaps
from app.verification.jurisdiction import check_jurisdiction, court_tier
from app.verification.laws import (
    LawRegistry,
    extract_claim_price,
    extract_fee,
    fee_matches,
    state_fee,
)
from app.verification.norm_date import (
    EDITION_REQUIRES_REVIEW,
    format_edition_gap,
    resolve_norm_as_of_from_trace,
)
from app.verification.numbers import money_amounts_kopecks, normalize_amount_strings, to_kopecks
from app.verification.persons import PersonFinding, RoleFinding, check_section
from app.verification.practice_check import PracticeCorpus
from app.verification.procedure_limits import (
    check_procedure_limits,
    mentions_simplified,
)
from app.verification.qualification import check_qualification, has_supply
from app.verification.resol_checks import check_resolution
from app.verification.rules import evaluate_rules
from app.verification.state_fee import arbitration_fee
from app.verification.subject_of_proof import ProofFact, subject_of_proof


class VerificationStatus(StrEnum):
    PASS = "PASS"  # noqa: S105 - статус проверки, не пароль
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    BLOCKED = "BLOCKED"


class IssueType(StrEnum):
    MATERIAL_LEAK = "MATERIAL_LEAK"
    FORBIDDEN_OUTPUT = "FORBIDDEN_OUTPUT"
    UNSUPPORTED_CLAIM = "UNSUPPORTED_CLAIM"
    MISSING_SOURCE = "MISSING_SOURCE"
    INCORRECT_QUOTE = "INCORRECT_QUOTE"
    LAW_NOT_FOUND = "LAW_NOT_FOUND"
    NORM_EDITION_UNVERIFIED = "NORM_EDITION_UNVERIFIED"
    PRACTICE_NOT_FOUND = "PRACTICE_NOT_FOUND"
    CONTRADICTION = "CONTRADICTION"
    INCOMPLETE = "INCOMPLETE"
    JURISDICTION_MISMATCH = "JURISDICTION_MISMATCH"
    PROCEDURE_ORDER = "PROCEDURE_ORDER"
    PROCEDURE_SIMPLIFIED = "PROCEDURE_SIMPLIFIED"
    FOREIGN_CODE = "FOREIGN_CODE"
    FORBIDDEN_REF = "FORBIDDEN_REF"
    CONTRACT_QUALIFICATION = "CONTRACT_QUALIFICATION"
    ARBITRATION_JURISDICTION = "ARBITRATION_JURISDICTION"
    OBJECTIONS_UNADDRESSED = "OBJECTIONS_UNADDRESSED"
    PRETRIAL_UNADDRESSED = "PRETRIAL_UNADDRESSED"
    FEE_IN_CLAIM_PRICE = "FEE_IN_CLAIM_PRICE"
    STATEMENT_LIMITATION = "STATEMENT_LIMITATION"
    STATEMENT_PENALTY_REDUCTION = "STATEMENT_PENALTY_REDUCTION"
    EVIDENCE_NOT_ASSESSED = "EVIDENCE_NOT_ASSESSED"
    PLEADING_AS_EVIDENCE = "PLEADING_AS_EVIDENCE"
    EXPERT_UNASSESSED = "EXPERT_UNASSESSED"
    CLAIM_AMOUNT_UNPARSED = "CLAIM_AMOUNT_UNPARSED"
    CITATION_DANGLING = "CITATION_DANGLING"
    PENALTY_BASIS_UNCONFIRMED = "PENALTY_BASIS_UNCONFIRMED"
    ATTACHMENT_MISSING = "ATTACHMENT_MISSING"
    LIMITATION_EXPIRED = "LIMITATION_EXPIRED"
    CANNOT_VERIFY_LIMITATION = "CANNOT_VERIFY_LIMITATION"
    CALCULATION_OVERSTATED = "CALCULATION_OVERSTATED"
    EXACT_TOTAL_MISMATCH = "EXACT_TOTAL_MISMATCH"
    DOUBLE_RECOVERY = "DOUBLE_RECOVERY"
    RULE_PACK_HIT = "RULE_PACK_HIT"
    PENALTY_EXCEEDS_LIMIT = "PENALTY_EXCEEDS_LIMIT"
    PENALTY_MISCALCULATED = "PENALTY_MISCALCULATED"
    QUALIFICATION_WRONG = "QUALIFICATION_WRONG"
    CONTRIBUTORY_FAULT_IGNORED = "CONTRIBUTORY_FAULT_IGNORED"
    WRONG_DEFENDANT = "WRONG_DEFENDANT"
    FACTS_CONTRADICTION = "FACTS_CONTRADICTION"
    # Проверки резолютивной части (app/verification/resol_checks.py):
    # имена значений совпадают с id срабатываний датасета фикстур.
    RESOL_NO_COSTS = "RESOL_NO_COSTS"
    RESOL_COSTS_MERGED = "RESOL_COSTS_MERGED"
    RESOL_TOTAL_MISMATCH = "RESOL_TOTAL_MISMATCH"
    RESOL_AWARD_EXCEEDS_CLAIM = "RESOL_AWARD_EXCEEDS_CLAIM"
    RESOL_NO_AMOUNT = "RESOL_NO_AMOUNT"
    RESOL_FULLY_PARTIALLY = "RESOL_FULLY_PARTIALLY"
    RESOL_NO_WHOM = "RESOL_NO_WHOM"
    RESOL_NO_ID = "RESOL_NO_ID"
    RESOL_NO_SHARES = "RESOL_NO_SHARES"
    RESOL_NO_APPEAL = "RESOL_NO_APPEAL"
    RESOL_NO_MOTIVATED = "RESOL_NO_MOTIVATED"
    RESOL_NO_IMMEDIATE = "RESOL_NO_IMMEDIATE"
    RESOL_NO_DEADLINE = "RESOL_NO_DEADLINE"
    RESOL_NO_PROPERTY_VALUE = "RESOL_NO_PROPERTY_VALUE"
    RESOL_ZAOCHNO_NO_OTMENA_ORDER = "RESOL_ZAOCHNO_NO_OTMENA_ORDER"
    RESOL_ALIMONY_NO_INDEXATION = "RESOL_ALIMONY_NO_INDEXATION"
    RESOL_ALIMONY_NO_PERIOD = "RESOL_ALIMONY_NO_PERIOD"
    RESOL_NO_CONSUMER_FINE = "RESOL_NO_CONSUMER_FINE"
    RESOL_PROPORTION_NON_PROPERTY = "RESOL_PROPORTION_NON_PROPERTY"
    RESOL_PROPORTION_REDUCED = "RESOL_PROPORTION_REDUCED"
    RESOL_FEE_FROM_EXEMPT = "RESOL_FEE_FROM_EXEMPT"
    RESOL_MOTIVATION_IN_OPERATIVE = "RESOL_MOTIVATION_IN_OPERATIVE"
    RESOL_WRONG_FEE_EDITION = "RESOL_WRONG_FEE_EDITION"
    RESOL_APPEAL_COURT = "RESOL_APPEAL_COURT"
    RESOL_APPEAL_TERM = "RESOL_APPEAL_TERM"
    RESOL_PARTIAL_NO_DENIAL = "RESOL_PARTIAL_NO_DENIAL"


class Severity(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


@dataclass
class Issue:
    """Замечание по проверке."""

    type: IssueType
    severity: Severity
    text: str
    reason: str
    section: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "type": self.type.value,
            "severity": self.severity.value,
            "text": self.text[:300],
            "reason": self.reason,
            "section": self.section,
        }


@dataclass
class VerificationReport:
    """Результат проверки проекта."""

    status: VerificationStatus = VerificationStatus.PASS
    issues: list[Issue] = field(default_factory=list)
    sections_checked: int = 0
    claims_checked: int = 0
    unsupported_claims: int = 0
    # Таблица «обстоятельство — доказательства» по предмету доказывания.
    # Это не замечание, а карта: судье виднее, что поставками считать,
    # поэтому в статус проверки не входит.
    facts: list[ProofFact] = field(default_factory=list)
    # Критерии оценки доказательств (ст. 67 ГПК РФ), найденные в
    # проекте. Тоже карта, а не замечание: оценку выносит суд.
    assessment: list[AssessmentCriterion] = field(default_factory=list)
    # Сводка proof-проверок иска добавляется отдельным проходом.
    claim_proof_summary: dict[str, object] = field(default_factory=dict)
    #: Проверялись ли ссылки на практику по локальному корпусу. False —
    #: корпус не найден/пуст/недоступен или проверка выключена; причина
    #: лежит в practice_skip_reason. Это не «практика верна», а «не проверено».
    practice_checked: bool = False
    practice_skip_reason: str = ""
    practice_references_checked: int = 0

    @property
    def needs_review(self) -> bool:
        return self.status is not VerificationStatus.PASS

    def by_severity(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for issue in self.issues:
            counts[issue.severity.value] = counts.get(issue.severity.value, 0) + 1
        return counts

    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status.value,
            "issues": [issue.to_dict() for issue in self.issues],
            "sections_checked": self.sections_checked,
            "claims_checked": self.claims_checked,
            "unsupported_claims": self.unsupported_claims,
            "by_severity": self.by_severity(),
            "subject_of_proof": [f.to_dict() for f in self.facts],
            "evidence_assessment": [c.to_dict() for c in self.assessment],
            "claim_proof_summary": self.claim_proof_summary,
            "practice_checked": self.practice_checked,
            "practice_skip_reason": self.practice_skip_reason,
            "practice_references_checked": self.practice_references_checked,
        }

    def human_summary(self) -> str:
        # Неподтверждённые обстоятельства показываются и без замечаний:
        # таблица предмета доказывания — самостоятельная ценность, и
        # «Замечаний нет» на пустой таблице прятало бы пробел дела.
        uncovered = [f for f in self.facts if not f.covered]
        if not self.issues and not uncovered:
            summary = "Замечаний нет: все разделы опираются на материалы дела."
            if not self.practice_checked:
                summary += (
                    " Ссылки на практику не проверялись: "
                    f"{self.practice_skip_reason}."
                )
            return summary

        lines = (
            [f"Статус проверки: {self.status.value}", ""]
            if self.issues
            else ["Замечаний по разделам нет.", ""]
        )
        for issue in self.issues:
            lines.append(
                f"[{issue.severity.value}] {issue.section or 'проект целиком'}\n"
                f"  {issue.type.value}: {issue.reason}\n"
                f"  фрагмент: {issue.text[:140]}"
            )
        if self.issues:
            counts = self.by_severity()
            lines.append("")
            lines.append("Итого: " + ", ".join(f"{k} — {v}" for k, v in sorted(counts.items())))
        uncovered = [f for f in self.facts if not f.covered]
        if uncovered:
            lines.append("")
            lines.append("Ни одним документом не подтверждено (предмет доказывания):")
            for fact in uncovered:
                lines.append(f"  — {fact.circumstance}")
        if not self.practice_checked:
            lines.append("")
            lines.append(
                "Ссылки на практику не проверялись: "
                f"{self.practice_skip_reason}."
            )
        return "\n".join(lines)


# Числа, которые встречаются в тексте проекта.
_NUM_RE = re.compile(r"\b(\d[\d\s ]{1,12})\b")

#: Даты и годы в датах — не суммы и не факты дела.
#:
#: Модель законно цитирует «постановление Пленума ВС РФ от 24.03.2016
#: № 7». Проверка чисел видела в этом «2016» отдельное число, которого
#: нет в материалах, и выдавала CRITICAL «возможна выдумка модели».
#: На 50 делах это дало 27 из 31 ложных UNSUPPORTED_CLAIM. Даты
#: вырезаются до разбора чисел; сами даты дела отдельно добавляются в
#: material_numbers через pack.dates.
_DATE_RE = re.compile(
    r"\d{1,2}\s*[./-]\s*\d{1,2}\s*[./-]\s*\d{2,4}"
    r"|\d{4}-\d{2}-\d{2}"
    r"|\d{1,2}\s+"
    r"(?:января|февраля|марта|апреля|мая|июня|июля|августа|сентября|"
    r"октября|ноября|декабря)"
    r"\s+\d{4}(?:\s*(?:года|г\.))?"
    r"|\b(?:19|20)\d{2}\s*(?:год(?:а|у|ом)?|г\.)",
    re.IGNORECASE,
)

#: Номера в правовых ссылках (статьи, пункты, части, акты) — не суммы.
#: «ст. 56, 60 ГПК РФ», «п. 4 ст. 23 ФЗ № 173-ФЗ» — 56,60,4,23,173
#: не должны помечаться как выдуманные числа.
_ARTICLE_HEAD_RE = re.compile(
    r"(?:ст\.|стат(?:ьёй|ьей|ья|ей|ье|ьи|ью|ьями|ьях|ьям|ьё|и)\.?)\s*"
    r"\d+(?:\.\d+)*(?:\s*(?:,|и|–|—|-)\s*\d+(?:\.\d+)*)*",
    re.IGNORECASE,
)
_REF_MARKER_RE = re.compile(
    r"\b(?:пп?|ч|част|абз)\.\s*\d+(?:\.\d+)*"
    r"|\b№\s*\d+[\w./-]*"
    r"|\b\d+-ФЗ\b",
    re.IGNORECASE,
)
_CODE_TAIL_RE = re.compile(
    r"\s+(?:ГПК|ГК|ЖК|НК|СК|ТК|УПК|УК|КАС|АПК|КоАП|БК|ЗК)\s*РФ\b"
    r"|\s+[А-ЯЁа-яё]{2,}(?:\s+[А-ЯЁа-яё]{2,}){0,3}\s+кодекс\w*"
    r"(?:\s+РФ|\s+Российской\s+Федерации)?",
    re.IGNORECASE,
)
# Ссылки на нормы. Учитываются падежные формы: «статья 310», «статей 310»,
# «статьи 310», «статье 310», «статью 310», «ст. 310», «п. 1 ст. 486».
# Без падежной формы ссылка не распознавалась вовсе, и выдуманная норма
# проходила проверку.
_LAW_RE = re.compile(
    # «ст.» и «статья N» имеют приоритет над «п. N»: иначе «п. 1 ст. 486»
    # распознаётся как «пункт 1 статьи СТ», то есть как выдуманная норма.
    #
    # Падежные формы перечислены полностью, включая «статьей»: без неё
    # ссылка не распознавалась, а её номер статьи тут же попадал в
    # проверку чисел и помечался как выдуманная сумма — то есть
    # корректная ссылка на норму давала ложную тревогу CRITICAL.
    #
    # Диапазон «194–199» стоит наравне с перечислением: вводная формула
    # резолютивной части — «ст. 194–199 ГПК РФ», и без поддержки тире
    # парсер видел только 194, а 199 и 233 объявлял выдумкой модели,
    # то есть самая обычная ссылка давала CRITICAL.
    r"(?:ст\.|стат(?:ьёй|ьей|ья|ей|ье|ьи|ью|ьями|ьях|ьям|ьё|и)\.?)\s*"
    r"(\d+(?:\.\d+)*(?:\s*(?:,|и|–|—|-)\s*\d+(?:\.\d+)*)*)"
    r"\s*(?:([А-ЯЁ][А-ЯЁ ]{0,12}?)(?:РФ|кодекс))?",
    re.IGNORECASE,
)

#: Госпошлина в цене иска: «150 000 руб., включая госпошлину».
#: Ч. 1 ст. 91 ГПК РФ относит госпошлину к судебным расходам, а не
#: к цене иска: цена определяется по требованию без пошлины, и
#: «включая» завышает цену и расчёт пошлины (ст. 333.19 НК РФ).
#: Между префиксом и «пошлин» допускается до 25 символов: «госпошлину»,
#: «государственную пошлину», «государственную пошлину (НК РФ)».
_FEE_IN_PRICE_RE = re.compile(
    r"включ\w*\s+[^.]{0,25}пошлин"
    r"|в\s+том\s+числе\s+[^.]{0,25}пошлин"
    r"|с\s+уч[её]том\s+[^.]{0,25}пошлин",
    re.IGNORECASE,
)


def _reference_spans(text: str) -> list[tuple[int, int]]:
    """Участки дат и правовых ссылок, где числа — не суммы дела."""
    spans = [match.span() for match in _DATE_RE.finditer(text)]
    for match in _ARTICLE_HEAD_RE.finditer(text):
        end = match.end()
        tail = _CODE_TAIL_RE.match(text, end)
        if tail:
            end = tail.end()
        spans.append((match.start(), end))
    for match in _REF_MARKER_RE.finditer(text):
        spans.append(match.span())
    for match in _LAW_RE.finditer(text):
        spans.append(match.span())
    return spans


def is_date_only_number(text: str, number: str) -> bool:
    """True, если все вхождения числа — части дат или ссылок, а не суммы.

    Нужно для разбора уже сохранённых отчётов: пересчитать проверку без
    повторного вызова модели. В новом коде такие числа вырезаются в
    :func:`_numbers_in`, а здесь проверяется, что число не встречается
    ещё где-то как самостоятельный факт.
    """
    pattern = rf"(?<!\d){re.escape(number)}(?!\d)"
    occurrences = [match.start() for match in re.finditer(pattern, text)]
    if not occurrences:
        return False
    spans = _reference_spans(text)
    return all(any(start <= position < end for start, end in spans) for position in occurrences)


def _numbers_in(text: str) -> set[str]:
    """Денежные суммы текста в каноне «копейки».

    Реквизиты (ИНН, ОГРН), даты и номера статей не являются суммами и в
    проверку «выдуманное число» не попадают. Единая нормализация лежит в
    app.verification.numbers — eval_draft и eval_harness используют её же.
    """
    return {str(value) for value in money_amounts_kopecks(text)}




_CODE_NAME_ALIASES: tuple[tuple[str, str], ...] = (
    # Полные/падежные названия до коротких маркеров: ГПК до ГК, УПК до УК.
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


def _resolve_code_name(text: str) -> str:
    upper = text.upper()
    for name, code in _CODE_NAME_ALIASES:
        if name in upper:
            return code
    return ""


_ARTICLE_REF_START_RE = re.compile(
    r"(?:ст\.|стат(?:ьёй|ьей|ья|ей|ье|ьи|ью|ьями|ьях|ьям|ьё|и)\.?)\s*\d",
    re.IGNORECASE,
)
_SENTENCE_BREAK_RE = re.compile(r"[.!?](?:\s+|$)|\n")
_ABBREV_TAILS = (
    "ст", "п", "ч", "пп", "абз", "подп", "г", "руб", "коп",
    "тыс", "млн", "ул", "кв", "стр", "д", "т", "см", "№",
)


def _same_sentence_preceding_segment(text: str, pos: int) -> str:
    """Текст перед pos в пределах того же предложения/абзаца."""
    start = text.rfind("\n\n", 0, pos)
    start = 0 if start == -1 else start + 2
    segment = text[start:pos]
    # Отрезаем предыдущие предложения, но не режем по сокращениям ст./п./ч./пп./абз.
    cut = 0
    for m in _SENTENCE_BREAK_RE.finditer(segment):
        end = m.end()
        tail_before = segment[: m.start()].rstrip().lower()
        if tail_before.endswith(_ABBREV_TAILS):
            continue
        # Одиночная буква перед точкой (инициал) — не граница предложения.
        if m.group(0).startswith(".") and tail_before:
            last = tail_before[-1]
            prev = tail_before[-2] if len(tail_before) > 1 else ""
            if last.isalpha() and not prev.isalpha():
                continue
        cut = end
    return segment[cut:]


def _nearest_preceding_code_name(text: str, pos: int) -> str:
    """Ближайший предшествующий кодекс в том же предложении/абзаце."""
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


def _tail_code_name(text: str, match_end: int) -> str:
    """Кодекс сразу после ссылки, если он относится к этой же ссылке."""
    tail = text[match_end : match_end + 80]
    # Не заходим на начало следующей ссылки на статью — это уже чужой кодекс.
    next_ref = _ARTICLE_REF_START_RE.search(tail)
    if next_ref:
        tail = tail[: next_ref.start()]
    # Не пересекаем границу предложения.
    sent = _SENTENCE_BREAK_RE.search(tail)
    if sent and sent.start() > 0:
        tail = tail[: sent.start()]
    code = _resolve_code_name(tail)
    if code:
        return code
    short_tail = tail[:40].upper()
    for name in ("ГПК", "ГК", "УПК", "АПК", "ТК", "СК", "КАС", "КОАП"):
        if name in short_tail:
            return "КОАП" if name == "КОАП" else name
    return ""


def _laws_in(text: str) -> set[tuple[str, str]]:
    """Найти ссылки на нормы в виде (статья, кодекс).

    Кодекс берётся из самой ссылки; если его нет рядом, используется
    ближайший предшествующий кодекс в том же предложении/абзаце. Глобальный
    дефолт не применяется: без кода ссылка остаётся неопределённой.
    """
    found: set[tuple[str, str]] = set()

    for m in _LAW_RE.finditer(text):
        # «статьями 309, 310, 314 ГК РФ» — это три ссылки, а не одна.
        # «статьями 309, 310 и 314 ГК РФ» — это три ссылки, а не одна.
        # Диапазон «ст. 194–199 ГПК РФ» — это две ссылки, 194 и 199.
        # Список разделяется и запятой, и союзом «и»: модель пишет и так,
        # и так, а приведённая форма без разбора давала «310 и 314» одним
        # номером статьи, и обе ссылки уходили в проверку чисел.
        articles = [a.strip() for a in re.split(r"\s*(?:,|и|–|—|-)\s*", m.group(1)) if a.strip()]
        raw_code = (m.group(2) or "").strip()
        code = raw_code.upper()

        # Нормализуем захваченное имя (например «ГРАЖДАНСКОГО» -> «ГК»).
        if code:
            normalized = _resolve_code_name(raw_code)
            if normalized:
                code = normalized

        if not code:
            # Кодекс назван раньше в этом же предложении/абзаце (ближайший).
            code = _nearest_preceding_code_name(text, m.start())
        if not code:
            # Явное имя кодекса сразу после ссылки («ст. 310 Гражданского кодекса»).
            code = _tail_code_name(text, m.end())

        for article in articles:
            # Без кодекса ссылку невозможно подтвердить: она всегда будет
            # отмечена как неподтверждённая. Это правильное поведение —
            # безопаснее перестраховаться, чем пропустить выдуманную норму.
            found.add((article, code or ""))

    return found


def _is_sum_of(digits: str, backed: set[int]) -> bool:
    """Сумма ли это из двух-трёх чисел, уже подтверждённых материалами.

    Проверяется только сумма двух и трёх слагаемых: этого хватает для
    строки «а всего» и для процентов по ключевой ставке, а перебор всех
    подмножеств при большом числе сумм дал бы неверные совпадения.

    Числа в тексте собраны без ведущих нулей, поэтому и сравнение идёт
    по целым значениям, а не по строкам.
    """
    try:
        target = int(digits)
    except ValueError:
        return False

    values = sorted(backed)
    for index, first in enumerate(values):
        if first == target:
            # Сумма из одного слагаемого — это не сумма: такое число
            # должно быть подтверждено материалами напрямую.
            return False
        for second in values[index + 1 :]:
            if first + second == target:
                return True
            for third in values[index + 2 :]:
                if first + second + third == target:
                    return True
    return False


#: Нормы, которые система приводит сама по закону.
#:
#: Смысл в том, что подтверждать их материалами дела бессмысленно:
#: в исковом заявлении судья ст. 198 ГПК не упоминает, она появляется
#: в самом акте суда. До появления этого списка проверка объявляла
#: нормативную часть собственной резолюции неподтверждённой — три
#: замечания HIGH на проекте, собранном по правилам.
SYSTEM_LAWS: frozenset[tuple[str, str]] = frozenset(
    {
        ("198", "ГПК"),  # основание принятия решения
        ("98", "ГПК"),  # распределение судебных расходов, пошлина в бюджет
        ("100", "ГПК"),  # расходы на представителя
        ("233", "ГПК"),  # заочное решение
        ("237", "ГПК"),  # обжалование заочного: отмена (ч. 1) и апелляция (ч. 2)
        ("321", "ГПК"),  # срок подачи апелляционной жалобы
    }
)


#: Дата вида 15.04.2025 — так в материалах дела записаны почти все даты.
_RU_DATE = re.compile(r"\b\d{2}\.\d{2}\.\d{4}\b")
#: Дата рядом с претензией: «Претензия от 01.09.2025» и тому подобное.
_PRETRIAL_CLAIM_DATE = re.compile(r"претензи\w*\D{0,60}?(\d{2}\.\d{2}\.\d{4})", re.I)
#: Дата рядом со словом об исполнении: «оплатил 05.09.2025», «возврат от 10.09.2025».
_SATISFACTION_DATE = re.compile(
    r"(?:оплат|возврат|возвращ|перечисл|удовлетвор|исполн)\D{0,60}?(\d{2}\.\d{2}\.\d{4})",
    re.I,
)
#: ЗоЗПП, ст. 22: требование потребителя удовлетворяется в десятидневный срок,
#: по его истечении отказ добровольно не удовлетворять считается подтверждённым.
_PENALTY_WINDOW_DAYS = 10


def _parse_ru_date(raw: str) -> date | None:
    """Дата из материалов дела, если записана в форме 15.04.2025."""
    try:
        day, month, year = (int(part) for part in raw.split("."))
        return date(year, month, day)
    except ValueError:
        return None


#: Требования, которые в цену иска не входят (ч. 1 ст. 91 ГПК РФ):
#: моральный вред и штраф потребителя — неимущественные суммы, а
#: пошлина и судебные издержки — расходы, а не предмет иска. Суммы с
#: такими основаниями не складываются в цену иска.
_NON_PRICE_CLAIM = re.compile(
    r"моральн|штраф|пошлин|судебн\w*\s+расход|издержк", re.IGNORECASE
)

#: Штраф в просительной части извлекается с основанием «неустойка и
#: санкции» — тем же, что неустойка и пени. Основание их не различает,
#: поэтому штраф ищется по собственному слову рядом с суммой.
_FINE_AMOUNT = re.compile(
    r"штраф\w*[^\d]{0,25}(\d[\d\s\u00a0]*(?:[.,]\d{1,2})?)\s*(?:руб|₽)",
    re.IGNORECASE,
)


def _fine_amounts(pack: EvidencePack) -> set[float]:
    """Суммы, заявленные как штраф, а не как неустойка или проценты."""
    texts = list((pack.documents or {}).values())
    texts.extend(item.text for item in pack.items if item.category == "claims")
    found: set[float] = set()
    for text in texts:
        for match in _FINE_AMOUNT.finditer(text or ""):
            digits = re.sub(r"[^\d,]", "", match.group(1))
            whole, _, frac = digits.partition(",")
            try:
                found.add(round(float(whole or 0) + float(frac or 0) / 100, 2))
            except ValueError:
                continue
    return found


def _resol_meta(
    pack: EvidencePack,
    stated: float | None,
    claim_price: float | None,
    *,
    filing_date: date | None = None,
) -> dict[str, Any]:
    """Метаданные для проверки резолютива - только то, что известно из материалов.

    Детерминизм здесь: правило или доказывает фактом, а не угадывает.
    Льготу по пошлине (claimant_exempt) из материалов блока не читается - здесь False,
    и проверка FEE_FROM_EXEMPT молчит до тех пор, пока льгота не станет явно.
    """
    category = (pack.category or "").lower()
    court_text = f"{pack.court_from_docs} {pack.court_name}"
    # Дата для редакции пошлины: только явная дата подачи/рассмотрения.
    # Даты из текста документов (pack.dates) не подходят: там есть даты рождения,
    # договоров и событий, и "самая ранняя" может быть датой рождения ответчика.
    resolved_filing_date = filing_date or getattr(pack, "filing_date", None)
    return {
        "claim_date": resolved_filing_date.isoformat() if resolved_filing_date else None,
        "filing_date": resolved_filing_date.isoformat() if resolved_filing_date else None,
        "claim_price": claim_price,
        "paid_fee": stated,
        "consumer_case": "потребител" in category,
        "claimant_exempt": False,
        "default_judgment": "заоч" in category,
        # R22: порядок обжалования зависит от типа суда, а не рода
        # производства. Мировой судья - второй и районный суд
        # (ст. 320.1 ГПК РФ), упрощённый порядок - 15 дней
        # (ст. 232.4 ГПК РФ) вместо месяца.
        "world_court": court_tier(court_text) == "мировой судья",
        "simplified": mentions_simplified([item.text for item in pack.items]),
    }


def _check_penalty_basis(
    text: str, pack: EvidencePack, report: VerificationReport, section_name: str
) -> None:
    """Штраф в резолютивной против материалов дела.

    Штраф (п. 6 ст. 13 ЗоЗПП) взыскивается, только если ответчик
    добровольно не удовлетворил требование. Но «не найдено» не равно
    «не было»: дефект разметки неотличим от отсутствия документа,
    поэтому отсутствие претензии — это MEDIUM, а не HIGH.
    """
    if not re.search(r"\bштраф", text, re.I):
        return
    claimed = [
        name
        for name, doc in pack.documents.items()
        if re.search(r"претензи", name, re.I) or re.search(r"претензи", doc, re.I)
    ]
    if not claimed:
        report.issues.append(
            Issue(
                type=IssueType.PENALTY_BASIS_UNCONFIRMED,
                severity=Severity.MEDIUM,
                text=text[:200],
                reason=(
                    "штраф начислен; по материалам претензия не найдена — "
                    "проверьте, заявлялось ли требование до суда"
                ),
                section=section_name,
            )
        )
        return
    claim_on = None
    for name in claimed:
        near = _PRETRIAL_CLAIM_DATE.search(pack.documents[name])
        first = _RU_DATE.search(pack.documents[name])
        raw = near.group(1) if near else (first.group(0) if first else "")
        claim_on = _parse_ru_date(raw) if raw else None
        if claim_on:
            break
    if claim_on is None:
        return
    for name, doc in pack.documents.items():
        if name in claimed:
            continue
        done = _SATISFACTION_DATE.search(doc)
        if not done:
            continue
        satisfied = _parse_ru_date(done.group(1))
        if satisfied is None or not 0 <= (satisfied - claim_on).days <= _PENALTY_WINDOW_DAYS:
            continue
        report.issues.append(
            Issue(
                type=IssueType.PENALTY_BASIS_UNCONFIRMED,
                severity=Severity.HIGH,
                text=text[:200],
                reason=(
                    "штраф начислен при отсутствии подтверждённого отказа: "
                    f"претензия от {claim_on:%d.%m.%Y} исполнена {satisfied:%d.%m.%Y} "
                    "— в десятидневный срок (ЗоЗПП, ст. 22)"
                ),
                section=section_name,
            )
        )
        return


_NEGATED_CODE = re.compile(
    r"не\s+(?:примен|подлеж|распростран|действу)|нормы\s+\w+\s+не\s+примен",
    re.IGNORECASE,
)

_CODE_PATTERNS = {
    "ГПК РФ": re.compile(
        r"\bГПК(?:\s*РФ)?\b|гражданск\w+\s+процессуальн\w+\s+кодекс", re.IGNORECASE
    ),
    "АПК РФ": re.compile(
        r"\bАПК(?:\s*РФ)?\b|арбитражн\w+\s+процессуальн\w+\s+кодекс", re.IGNORECASE
    ),
}

#: Какой кодекс чужд виду судопроизводства.
_FOREIGN_CODE = {"arbitration": "ГПК РФ", "civil": "АПК РФ"}


def _foreign_codec_mentions(text: str, jurisdiction: str) -> list[str]:
    """Упоминания чужого кодекса без отрицания.

    Отрицание важно: правильная фраза «нормы ГПК РФ к арбитражному
    делу не применяются» не должна считаться ошибкой — иначе проверка
    ругалась бы на собственный шаблон.
    """
    foreign = _FOREIGN_CODE.get(jurisdiction)
    pattern = _CODE_PATTERNS.get(foreign or "")
    if not pattern:
        return []
    found: list[str] = []
    for match in pattern.finditer(text or ""):
        # Отрицание может стоять и до упоминания («не применяя ГПК»), и
        # после него («нормы ГПК РФ ... не применяются»), поэтому окно
        # берётся с двух сторон.
        window = text[max(0, match.start() - 80) : match.end() + 80] or ""
        if _NEGATED_CODE.search(window):
            continue
        found.append(match.group(0))
    return found


_AWARD_MONEY_RE = re.compile(r"(\d[\d\s]*[.,]\d{2})\s*руб", re.IGNORECASE)


def _duplicate_awards(text: str) -> list[str]:
    """Суммы, которые в резолютивной части взысканы дважды."""
    seen: dict[str, int] = {}
    for sentence in re.split(r"(?<=[.;])\s+", text or ""):
        if "взыскать" not in sentence.lower():
            continue
        for match in _AWARD_MONEY_RE.finditer(sentence):
            raw = match.group(1).replace("\u00a0", " ").strip()
            key = re.sub(r"\s+", " ", raw)
            seen[key] = seen.get(key, 0) + 1
    return sorted(amount for amount, count in seen.items() if count > 1)


def verify_draft(
    draft: DraftResult,
    pack: EvidencePack,
    settings: Settings | None = None,
    trace_context: dict[str, Any] | None = None,
    calc_expected: dict[str, Any] | None = None,
    as_of: date | None = None,
) -> VerificationReport:
    """Проверить проект на соответствие материалам дела."""
    report = VerificationReport(sections_checked=len(draft.sections))
    # Сверка ссылок на практику с локальным корпусом. Корпус читается
    # лениво: если в проекте нет ссылок на практику, файл не разбирается.
    practice_settings = settings or get_settings()
    practice = PracticeCorpus.load(
        practice_settings.practice_corpus_path,
        enabled=practice_settings.practice_check_enabled,
    )
    gap_answers = dict((trace_context or {}).get("gap_answers") or {})
    judge_filing_date = None
    if gap_answers.get("filing_date"):
        raw = str(gap_answers["filing_date"]).strip()
        for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
            try:
                judge_filing_date = datetime.strptime(raw[:10], fmt).date()
                break
            except ValueError:
                continue

    # Числа и нормы, реально присутствующие в материалах. Все суммы —
    # в едином каноне «копейки», иначе «13/13 совпало» несравнимо между
    # прогонами (движок резал копейки, eval_harness считал рубли).
    material_numbers: set[str] = normalize_amount_strings(pack.amounts)
    material_laws: set[tuple[str, str]] = set()
    for item in pack.items:
        material_numbers |= normalize_amount_strings(item.amounts)
        material_laws |= _laws_in(item.text)

    # Допускаем номера статей и даты из дат дела: они не суммы, но
    # встречаются в материалах и их отсутствие в пакете — ложное срабатывание.
    # Сырые документы, а не только обрезанные pack.amounts (первые 20):
    # копейки и числа из длинных материалов иначе выглядели выдумкой.
    for text in pack.documents.values():
        material_numbers |= _numbers_in(text)
    # Канон «копейки»: 1–49 руб. — это 100–4900 копеек.
    small_numbers = {str(i * 100) for i in range(1, 50)}

    # Вид договора нужен проверке запрещённых ссылок: ст. 779 и 781 ГК
    # РФ законны в споре об оказании услуг и безосновательны, когда
    # спор идёт по договору поставки.
    supply = has_supply([item.text for item in pack.items])

    # Нормы, которые система цитирует сама, по закону, а не берёт из
    # материалов дела. Разбор 1 425 гражданских решений: ст. 198 ГПК —
    # основание принятия решения, 521 документ; «в доход бюджета» — 98
    # документов (6,9 %), ст. 233 — 87 (заочное решение), ст. 321 — 87
    # (срок обжалования). Ни одну из них сторона в иске не пишет, поэтому
    # требовать подтверждения материалами нельзя: система ругалась сама
    # на собственную резолютивную часть.
    system_laws = SYSTEM_LAWS | _laws_in(DEFAULT_LEGAL_BASIS)

    # База законодательства. Норма подтверждается ею, а не материалами
    # дела: суд ссылается на ст. 309 ГК, которой в иске нет, и требовать
    # её подтверждения материалами нельзя — так каждая верная ссылка
    # помечалась неподтверждённой.
    cfg = settings or get_settings()
    registry = LawRegistry.load(
        cfg.laws_dir,
        corpus_path=cfg.laws_corpus_path,
        editions_registry_path=getattr(cfg, "law_editions_registry_path", None),
    )

    # Цена иска — сумма денежных требований. Нужна для расчёта
    # госпошлины: по НК РФ пошлина считается от неё, а не берётся из
    # текста иска как есть.
    #
    # Источники по приоритету:
    #   1. явная строка «цена иска: …» в исковом заявлении;
    #   2. сумма заявленных требований из просительной части;
    #   3. ничего — тогда claim_price остаётся None, и проверки,
    #      которым цена иска нужна, молчат: отсутствие данных не равно
    #      отсутствию требования.
    #
    # Взысканные в резолютивной части суммы ценой иска не являются.
    # Пока цена собиралась из всех сумм материалов, присуждённые
    # 500 000 вместе с процентами давали 512 500 вместо 312 500 — и
    # проверка «взыскано больше заявленного» не срабатывала.
    money_claims, _others, _unrecognised = extract_requirements(pack)

    def _explicit_claim_price() -> float | None:
        # Приоритет 1: строка «цена иска» в требованиях и в документах
        # иска. В прочих материалах (решение, расчёт) такая строка может
        # описывать чужую или уже присуждённую сумму.
        candidates: list[str] = []
        for item in pack.items:
            if item.category == "claims":
                candidates.append(item.text)
        for name, doc_text in (pack.documents or {}).items():
            lowered = (name or "").lower()
            if "иск" in lowered or "claim" in lowered or "заявлен" in lowered:
                candidates.append(doc_text)
        for source in candidates:
            price = extract_claim_price(source)
            if price is not None and price > 0:
                return price
        return None

    def _requirements_claim_price() -> float | None:
        # Приоритет 2: сумма требований просительной части. Пошлину и
        # судебные издержки вырезает extract_requirements, моральный
        # вред отсекает _NON_PRICE_CLAIM, штраф — _fine_amounts: их
        # взыскивают сверх цены иска (ч. 1 ст. 91 ГПК РФ).
        #
        # confirm_claim_amounts отбрасывает первоначальную сумму займа,
        # когда в деле есть подтверждение частичного возврата: 500 000
        # займа при возврате 200 000 и остатке 300 000 — не требование,
        # и в цену иска попадать не должно.
        total = 0.0
        fines = _fine_amounts(pack)
        for claim in confirm_claim_amounts(pack, money_claims):
            if claim.amount is None:
                continue
            amount = float(claim.amount) + float(getattr(claim, "kopecks", 0) or 0) / 100
            if _NON_PRICE_CLAIM.search(claim.basis) or round(amount, 2) in fines:
                continue
            total += amount
        return total if total > 0 else None

    claim_price = _explicit_claim_price()
    if claim_price is None:
        claim_price = _requirements_claim_price()

    # claim_total — оценка для расчётов пошлины и подсудности. Она может
    # опираться и на итог расчётного документа, но ценой иска из этого
    # не становится: проверки, сравнивающие взыскание с заявленным,
    # получают только claim_price выше.
    claim_total = claim_price if claim_price is not None else 0.0

    # В материалах может лежать не иск, а расчёт: «Итого требования:
    # 360 000». Окно «взыскать» там не открывается, claim_total остаётся
    # нулевой — и проверки пошлины и подсудности молчат. Итог расчёта
    # даёт им написанную в документе сумму; ценой иска он не становится.
    if claim_total <= 0:
        calc_items = sorted(
            pack.items,
            key=lambda item: (
                0 if "расч" in (getattr(item, "source_document", "") or "").lower() else 1
            ),
        )
        doc_texts = sorted(
            (pack.documents or {}).values(),
            key=lambda text: 0 if "расч" in (text or "").lower()[:200] else 1,
        )
        calc_total = total_from_texts(doc_texts) or total_from_texts(
            [item.text for item in calc_items]
        )
        if calc_total is not None:
            claim_total = calc_total.amount

    # F1: молчание хуже вопроса. Если в иске есть суммы, но ни одно
    # требование не извлечено — или извлечены только базы без сумм —
    # судья должен увидеть пробел, а не пустую резолютивную часть.
    if claim_total <= 0 and not any(claim.amount for claim in money_claims):
        claim_sums = {
            amount
            for item in pack.items
            if item.category == "claims" and item.amounts
            for amount in item.amounts
        }
        if claim_sums:
            report.issues.append(
                Issue(
                    type=IssueType.CLAIM_AMOUNT_UNPARSED,
                    severity=Severity.HIGH,
                    text="",
                    reason=(
                        "в материалах есть суммы требований, но ни одно "
                        "требование не извлечено в проект — проверить "
                        "вручную, какая сумма подлежит взысканию"
                    ),
                )
            )

    # D2: ссылка резолютивной части на документ, которого нет в материалах.
    known_documents = {item.source_document for item in pack.items if item.source_document}
    for section in draft.sections:
        if section.key != "operative":
            continue
        for citation in section.citations:
            base = citation.split(",")[0].strip()
            if base and base not in known_documents:
                report.issues.append(
                    Issue(
                        type=IssueType.CITATION_DANGLING,
                        severity=Severity.LOW,
                        text=citation,
                        reason=(
                            "ссылка на документ, которого нет в материалах "
                            "дела: возможно, опечатка в имени файла"
                        ),
                    )
                )

    # Родовая подсудность сверяется с судом из материалов: расхождение
    # между ценой иска и инстанцией — то, что судья должен увидеть до
    # чтения проекта, а не после.
    jur_texts = [item.text for item in pack.items]
    jur_texts.extend((pack.documents or {}).values())
    if pack.court_name:
        jur_texts.append(pack.court_name)
    if (pack.category or "").strip().lower() in {"consumer", "zpp", "zppp"}:
        jur_texts.append("защита прав потребителей")
    for jur_finding in check_jurisdiction(jur_texts, claim_total):
        report.issues.append(
            Issue(
                type=IssueType.JURISDICTION_MISMATCH,
                severity=Severity.HIGH,
                text="",
                reason=jur_finding.reason,
            )
        )

    # Пороги приказного и упрощённого производства — напоминание, а не
    # блокировка: система не выбирает вид производства за судью, она
    # только показывает, что по цене иска путь мог быть другим.
    for proc_finding in check_procedure_limits([item.text for item in pack.items], claim_total):
        order = proc_finding.kind.startswith("order")
        report.issues.append(
            Issue(
                type=(IssueType.PROCEDURE_ORDER if order else IssueType.PROCEDURE_SIMPLIFIED),
                severity=(Severity.MEDIUM if proc_finding.kind == "order_over" else Severity.LOW),
                text="",
                reason=proc_finding.reason,
            )
        )

    # Вопросы о квалификации договора и подведомственности (п. 3–4).
    # Система не решает, принадлежит ли спор арбитражу, но и не молчит:
    # признаки поставки, ИП и организации есть в материалах — вопрос
    # выносится судье наружу, а не остаётся внутри пакета.
    def _side_by_role(role: str) -> str:
        marker = f" ({role})"
        for entry in pack.participants:
            if entry.endswith(marker):
                return entry[: -len(marker)]
        return ""

    for qual_finding in check_qualification(
        [item.text for item in pack.items],
        plaintiff=_side_by_role("истец"),
        defendant=_side_by_role("ответчик"),
    ):
        report.issues.append(
            Issue(
                type=(
                    IssueType.ARBITRATION_JURISDICTION
                    if qual_finding.kind == "arbitration"
                    else IssueType.CONTRACT_QUALIFICATION
                ),
                severity=Severity.MEDIUM,
                text="",
                reason=qual_finding.reason,
            )
        )

    # Вид судопроизводства и кодекс в проекте должны совпадать.
    # Генератор теперь выбирает шаблон по материалам, но текст модели
    # всё равно может сослаться на чужой процессуальный кодекс. На живом
    # тесте 21 из 26 проектов применял ГПК РФ к арбитражным делам — это
    # ошибка, которую судья обязан увидеть до чтения проекта.
    if pack.jurisdiction in _FOREIGN_CODE:
        draft_text = "\n".join(section.text for section in draft.sections)
        foreign = _foreign_codec_mentions(draft_text, pack.jurisdiction)
        if foreign:
            owner = "арбитражного" if pack.jurisdiction == "arbitration" else "гражданского"
            report.issues.append(
                Issue(
                    type=IssueType.JURISDICTION_MISMATCH,
                    severity=Severity.HIGH,
                    text=foreign[0],
                    reason=(
                        f"дело {owner} судопроизводства, а в проекте "
                        f"применён {_FOREIGN_CODE[pack.jurisdiction]}: "
                        "проверьте вид производства и нормы; для этого "
                        "дела шаблон проекта другой"
                    ),
                )
            )

    # ── 4d. Реквизиты карточки против материалов дела ─────────────
    # Карточку заводят руками, документы — то, что лежит в деле. На
    # живом деле карточка содержала «суд советского района» и «1w121»,
    # а в иске — «мировой судья судебного участка № 123 района
    # Хамовники» и «2-456/2025». В проект акта идут документы (см.
    # _build_intro_section), а расхождение показывается здесь, чтобы
    # судья поправил карточку, а не промолчал.
    def _norm(value: str) -> str:
        return " ".join(value.split()).casefold()

    requisites: list[tuple[str, str, str]] = []
    if pack.court_from_docs and pack.court_name:
        requisites.append(("суд", pack.court_from_docs, pack.court_name))
    if pack.case_number_from_docs and pack.case_number:
        requisites.append(("номер дела", pack.case_number_from_docs, pack.case_number))
    for label, from_docs, from_card in requisites:
        if _norm(from_docs) == _norm(from_card):
            continue
        report.issues.append(
            Issue(
                type=IssueType.CONTRADICTION,
                severity=Severity.MEDIUM,
                text="",
                reason=(
                    f"{label} в материалах и в карточке не совпадают: "
                    f"в документах — «{from_docs}», в карточке — "
                    f"«{from_card}». В проект подставлено то, что указано "
                    "в документах дела."
                ),
                section="Вводная часть",
            )
        )

    for section in draft.sections:
        text = section.text

        # ── Раздел-заглушка ──────────────────────────────────────
        #
        # Заглушка не содержит утверждений: в ней нет ни сумм, ни норм,
        # ни персон — только пометка о том, что модель не вызывалась.
        # Проверять её так же, как настоящий текст, бессмысленно и
        # вредно: номер в служебной пометке заглушки объявлялся
        # выдумкой модели с пометкой CRITICAL.
        #
        # Это выглядело как «система не работает», хотя честная причина
        # одна: раздел не сформирован. На демонстрации заказчику такая
        # проверка врёт дважды — выдумки не было и опасности нет.
        if section.is_mock:
            report.issues.append(
                Issue(
                    type=IssueType.UNSUPPORTED_CLAIM,
                    severity=Severity.MEDIUM,
                    text=text[:200],
                    reason=(
                        "раздел не сформирован: реальная модель не "
                        "вызвана, вместо текста — служебная заглушка"
                    ),
                    section=section.name,
                )
            )
            if section.error:
                report.issues.append(
                    Issue(
                        type=IssueType.INCOMPLETE,
                        severity=Severity.HIGH,
                        text=text[:200],
                        reason=f"ошибка генерации: {section.error}",
                        section=section.name,
                    )
                )
            continue

        report.claims_checked += 1

        # ── Пустой раздел ────────────────────────────────────────
        # Не заглушка, а молчаливо пустой текст: проверки ниже по
        # пустой строке ничего не находят, счётчики остаются нулевыми,
        # а судья видит в проекте «утверждений без источника: 0» рядом
        # с пустой вводной частью (п. 9.5 разбора). Пустота — это
        # результат тоже: о нём нужно сказать, иначе счётчики врут.
        if not text.strip():
            report.unsupported_claims += 1
            report.issues.append(
                Issue(
                    type=IssueType.INCOMPLETE,
                    # Раздел, который не удалось сформировать, — дыра в
                    # акте: без него документ не подписать. Раньше это
                    # было HIGH, и такая дыра выглядела как предупреждение.
                    severity=(Severity.CRITICAL if section.error else Severity.HIGH),
                    text="",
                    reason=(
                        f"раздел «{section.name}» не сформирован: {section.error}"
                        if section.error
                        else (
                            f"раздел «{section.name}» пуст: проверять нечего, "
                            "данные из материалов в него не попали"
                        )
                    ),
                    section=section.name,
                )
            )
            continue

        # ── Мотивировочная часть без правового обоснования ────────
        # На живом тесте 9 из 26 проектов пришли с одной-двумя общими
        # фразами вместо оценки доводов. По счётчикам это выглядело
        # нормально: раздел есть, ошибок в нём нет. Отдавать такой проект
        # как готовый нельзя — это отсутствие обоснования решения.
        if section.key == "motivating":
            problem = motivating_shortcoming(text)
            if problem:
                report.issues.append(
                    Issue(
                        type=IssueType.INCOMPLETE,
                        severity=Severity.HIGH,
                        text=text[:200],
                        reason=problem,
                        section=section.name,
                    )
                )

        # Номера статей из ссылок на нормы — не суммы. Без этого любая
        # корректная ссылка «статья 310 ГК РФ» помечалась бы как
        # «выдуманное число».
        law_numbers = {article for article, _ in _laws_in(text)}

        # ── Разделы, собранные правилами, а не моделью ────────────
        #
        # Проверки 1, 3 и 6 написаны для текста модели: выдуманное
        # число, выдуманная персона и отсутствие источника — это
        # признаки именно модели. В разделах, собранных правилами,
        # итог «а всего», копейки и госпошлина — арифметика проекта,
        # которой в материалах в готовом виде быть не может, а
        # «Именем Российской Федерации» — установленная форма, а не
        # персона. На живом прогоне это давало 8 CRITICAL на проекте
        # без единой выдумки, и настоящие тревоги тонули в ложных.
        by_rules = section.built_by == "rules"

        # ── 1. Раздел без единой ссылки на источник ────────────────
        if not by_rules and not section.citations and not pack.by_category(section.key):
            report.issues.append(
                Issue(
                    type=IssueType.MISSING_SOURCE,
                    severity=Severity.HIGH,
                    text=text[:200],
                    reason=(f"в материалах дела нет данных для раздела «{section.name}»"),
                    section=section.name,
                )
            )

        # ── 2. Раздел, помеченный моделью как требующий проверки ───
        if section.needs_review or NEEDS_REVIEW in text:
            report.issues.append(
                Issue(
                    type=IssueType.INCOMPLETE,
                    severity=Severity.MEDIUM,
                    text=text[:200],
                    reason=(
                        "раздел помечен как требующий проверки специалистом "
                        "(флаг needs_review или маркер ТРЕБУЕТ ПРОВЕРКИ)"
                    ),
                    section=section.name,
                )
            )

        # ── 3. Числа, которых нет в материалах (главная проверка) ──
        if by_rules:
            # Числа раздела собраны из материалов правилами: сверка
            # их арифметики — работа scripts/e2e_audit.py, а не
            # проверки «на выдумку модели».
            pass
        else:
            found_numbers = _numbers_in(text)
            # Числа, которые опираются на материалы дела. Сумма из них —
            # не выдумка, а арифметика проекта: «а всего» в резолюции
            # считается системой из уже подтверждённых сумм, и её не может
            # быть в материалах в готовом виде.
            backed = {int(number) for number in found_numbers if number in material_numbers}
            invented = {
                number
                for number in found_numbers
                if number not in material_numbers
                and number not in small_numbers
                and number not in law_numbers
                and not _is_sum_of(number, backed)
            }
            for number in sorted(invented):
                report.unsupported_claims += 1
                report.issues.append(
                    Issue(
                        type=IssueType.UNSUPPORTED_CLAIM,
                        severity=Severity.CRITICAL,
                        text=text[:200],
                        reason=(
                            f"число {number} отсутствует в материалах дела — "
                            "возможна выдумка модели"
                        ),
                        section=section.name,
                    )
                )

        # ── 4. Ссылки на нормы без подтверждения ───────────────────
        for article, code in _laws_in(text):
            if (article, code) in system_laws:
                # Норма, которую цитирует сама система по закону, а не
                # берёт из материалов дела. Подтверждать её материалами
                # бессмысленно: в иске судью ст. 198 ГПК не пишут.
                continue
            norm_ref = f"ст. {article} {code}".strip()
            as_of_decision = resolve_norm_as_of_from_trace(
                norm_ref, trace_context, as_of_override=as_of
            )
            if code and registry.contains(code, article):
                norm = registry.norms.get(code, {}).get(article)
                # Норма есть в локальной выгрузке, но её редакция не
                # подтверждена официальным постатейным источником. Это не
                # LAW_NOT_FOUND: статья существует. И не «проверено»:
                # склеивать два дефекта нельзя. Fail-closed — HIGH.
                if norm is not None and not norm.edition_verified:
                    report.issues.append(
                        Issue(
                            type=IssueType.NORM_EDITION_UNVERIFIED,
                            severity=Severity.HIGH,
                            text=text[:200],
                            reason=(
                                f"{EDITION_REQUIRES_REVIEW} для {norm_ref}: "
                                "норма найдена в локальной выгрузке, но редакция "
                                "официальным источником не подтверждена"
                                + (f" ({norm.edition})" if norm.edition else "")
                            ),
                            section=section.name,
                        )
                    )
                    continue
                # Проверку редакции по дате события выполняем, когда есть контекст
                # дела (trace_context) или явный as_of. Без них оставляем прежнюю
                # проверку существования нормы (legacy-вызовы без trace_context).
                if trace_context is None and as_of is None:
                    continue
                # Дата/редакция не разрешена однозначно — fail-closed:
                # нельзя подтверждать норму "на дату дела", не зная дату.
                if as_of_decision.as_of is None:
                    report.issues.append(
                        Issue(
                            type=IssueType.NORM_EDITION_UNVERIFIED,
                            severity=Severity.HIGH,
                            text=text[:200],
                            reason=format_edition_gap(as_of_decision, norm_ref),
                            section=section.name,
                        )
                    )
                    continue
                # Дата разрешена — проверяем, действовала ли норма на эту дату.
                if norm is not None and not norm.is_in_force(as_of_decision.as_of):
                    report.issues.append(
                        Issue(
                            type=IssueType.LAW_NOT_FOUND,
                            severity=Severity.HIGH,
                            text=text[:200],
                            reason=(
                                f"{norm_ref} не действует на дату события "
                                f"{as_of_decision.as_of.isoformat()} (редакция не подтверждена)"
                            ),
                            section=section.name,
                        )
                    )
                # Норма существует и действует на подтверждённую дату события.
                continue
            if (article, code) in material_laws:
                continue
            report.issues.append(
                Issue(
                    type=IssueType.LAW_NOT_FOUND,
                    severity=Severity.HIGH,
                    text=text[:200],
                    reason=(
                        f"ссылка на {norm_ref} не подтверждена: "
                        f"{registry.missing(code, article) or 'нет в материалах дела'}"
                    ),
                    section=section.name,
                )
            )

        # ── 4a. Ссылки, которых в гражданском акте быть не должно ──
        # Проверка выше отвечает «есть ли статья», эта — «о том ли
        # это». Ст. 131 и 132 ГПК, ст. 310 ГК, ст. 779 и 781 ГК,
        # нормы УК, УПК и КоАП существуют и проходят любую проверку
        # наличия, но в решении по гражданскому делу быть не могут.
        for forbidden in check_forbidden_refs(text, supply=supply):
            report.issues.append(
                Issue(
                    type=(
                        IssueType.FOREIGN_CODE
                        if forbidden.kind == "foreign_code"
                        else IssueType.FORBIDDEN_REF
                    ),
                    severity=Severity[forbidden.severity],
                    text=text[:200],
                    reason=forbidden.reason,
                    section=section.name,
                )
            )

        # ── 4b. Госпошлина против расчётной ──────────────────────
        # Пошлину система берёт из материалов дела, а она там может быть
        # указана неверно. По НК РФ (ст. 333.19) размер пошлины считается
        # от цены иска по редакции, действовавшей на дату обращения,
        # и расхождение — повод показать судье оба числа.
        # Гейт — по ключу раздела, а не по названию: в шаблоне раздел
        # называется «РЕШИЛ» и слова «резолютив» в названии нет, поэтому
        # все 22 проверки резолютивной части не выполнялись вовсе. Тесты
        # гонялись с name="Резолютивная часть" и оставались зелёными —
        # они проверяли сами проверки, а не гейт.
        if section.key == "operative":
            stated = extract_fee(text)
            # Дата редакции пошлины: только явная дата подачи/рассмотрения.
            # Самая ранняя дата из документов может быть датой рождения стороны.
            fee_date = judge_filing_date or getattr(pack, "filing_date", None)
            if (
                stated is not None
                and fee_date is not None
                and claim_total > 0
                and not fee_matches(claim_total, stated, on=fee_date)
            ):
                edition = f"по редакции, действовавшей на {fee_date:%d.%m.%Y}"
                report.issues.append(
                    Issue(
                        type=IssueType.UNSUPPORTED_CLAIM,
                        severity=Severity.MEDIUM,
                        text=text[:200],
                        reason=(
                            f"Госпошлина {stated:.2f} руб. не совпадает с "
                            f"расчётной по цене иска {claim_total:.2f} руб. "
                            f"{edition}: {state_fee(claim_total, fee_date):.2f} "
                            "руб. (НК РФ, ст. 333.19)"
                        ),
                        section=section.name,
                    )
                )

            _check_penalty_basis(text, pack, report, section.name)

            # Проверки резолютивной части: 22 текстовых правила, каждое
            # покрыто фикстурами (tests/data/resol_fixtures.json).
            for defect in check_resolution(
                text,
                _resol_meta(
                    pack,
                    stated,
                    claim_price,
                    filing_date=judge_filing_date or getattr(pack, "filing_date", None),
                ),
            ):
                report.issues.append(
                    Issue(
                        type=IssueType[defect.id],
                        severity=Severity(defect.severity),
                        text=defect.fragment or text[:200],
                        reason=defect.reason,
                        section=section.name,
                    )
                )

        # ── 5. Раздел не удалось сгенерировать ─────────────────────
        if section.error:
            report.issues.append(
                Issue(
                    type=IssueType.INCOMPLETE,
                    severity=Severity.HIGH,
                    text=text[:200],
                    reason=f"ошибка генерации: {section.error}",
                    section=section.name,
                )
            )

        # ── 6. Персоны, которых нет в материалах дела ─────────────
        # В правилах-разделах формульные слова («Именем Российской
        # Федерации») за персону не считаются — см. пояснение к by_rules.
        if by_rules:
            persons: list[PersonFinding] = []
            roles: list[RoleFinding] = []
        else:
            persons, roles = check_section(text, section.name, pack)

        for finding in persons:
            report.unsupported_claims += 1
            report.issues.append(
                Issue(
                    type=IssueType.UNSUPPORTED_CLAIM,
                    severity=Severity.HIGH,
                    text=text[:200],
                    reason=finding.reason,
                    section=finding.section,
                )
            )

        for role_finding in roles:
            report.unsupported_claims += 1
            report.issues.append(
                Issue(
                    type=IssueType.CONTRADICTION,
                    severity=Severity.CRITICAL,
                    text=text[:200],
                    reason=role_finding.detail,
                    section=role_finding.section,
                )
            )

    # ── Ссылки на практику против локального корпуса ───────────────
    # Проверка не решает, верна ли практика: она показывает только, что
    # упомянутого акта нет в локальном корпусе. Номер собственного дела не
    # считается ссылкой на практику. Пустой/недоступный корпус не даёт
    # замечаний, но отчёт явно говорит, что практика не проверялась.
    # getattr, а не прямое обращение: verify_draft вызывают и с лёгкими
    # заглушками в тестах, у которых этих полей может не быть.
    own_case_numbers = {
        value
        for value in (
            getattr(draft, "case_number", ""),
            getattr(pack, "case_number", ""),
            getattr(pack, "case_number_from_docs", ""),
        )
        if value
    }
    for section in draft.sections:
        if section.is_mock:
            continue
        for practice_finding in practice.check(
            section.text, own_case_numbers=own_case_numbers
        ):
            report.issues.append(
                Issue(
                    type=IssueType.PRACTICE_NOT_FOUND,
                    severity=Severity.MEDIUM,
                    text=practice_finding.fragment,
                    reason=practice_finding.reason,
                    section=section.name,
                )
            )
    report.practice_checked = practice.available
    report.practice_skip_reason = practice.skip_reason
    report.practice_references_checked = practice.references_checked

    # ── Позиция ответчика (ст. 12, ч. 3–4 ст. 198 ГПК РФ) ──────────
    # Возражения в деле есть, а в проекте нет ни одного довода — это
    # нарушение состязательности, по которому в реальном процессе
    # решение отменяют. Замечание ставится один раз на весь проект,
    # а не на раздел: обсуждать возражения можно в любом разделе.
    draft_text = "\n".join(s.text for s in draft.sections).lower()
    objection_texts = [i.text for i in pack.items if i.category == "objections"]
    if objection_texts:
        markers = (
            "довод",
            "возраж",
            "отклон",
            "не согласн",
            "оспор",
            "приняты во внимание",
            "подтверждаются материалами",
        )
        if not any(marker in draft_text for marker in markers):
            report.issues.append(
                Issue(
                    type=IssueType.OBJECTIONS_UNADDRESSED,
                    severity=Severity.HIGH,
                    text=objection_texts[0][:200],
                    reason=(
                        "в материалах дела есть возражения ответчика, "
                        "но проект не отвечает ни на один довод "
                        "(ст. 12, ч. 3–4 ст. 198 ГПК РФ)"
                    ),
                )
            )

    # ── Досудебный порядок (ст. 132, 135, 222 ГПК РФ) ──────────────
    # Договор или закон могут требовать претензионный порядок до суда,
    # и это условие рассмотрения иска. Если условие в материалах есть,
    # а проект молчит о соблюдении — судья не видит вопроса, который
    # надо разрешить до существа спора. Материалы без условия молчат
    # тоже: претензии нет ни в договоре, ни в иске — нечего проверять.
    pretrial_items = [
        item
        for item in pack.items
        if "досудебн" in item.text.lower() or "претензи" in item.text.lower()
    ]
    if pretrial_items and "досудебн" not in draft_text and "претензи" not in draft_text:
        report.issues.append(
            Issue(
                type=IssueType.PRETRIAL_UNADDRESSED,
                severity=Severity.HIGH,
                text=pretrial_items[0].text[:200],
                reason=(
                    "в материалах дела условие о досудебном "
                    "(претензионном) порядке урегулирования, проект не "
                    "отражает, соблюдён ли он (ст. 132, 135, 222 ГПК РФ)"
                ),
            )
        )

    # ── Госпошлина в цене иска (ч. 1 ст. 91 ГПК РФ) ────────────────
    # «Цена иска 150 000 руб., включая госпошлину»: пошлина — судебный
    # расход (ст. 98 ГПК РФ), а не часть цены иска. Завышенная цена
    # иска искажает расчёт самой пошлины по ст. 333.19 НК РФ, поэтому
    # ошибка касается и резолютивной части.
    fee_in_price = _FEE_IN_PRICE_RE.search(draft_text)
    if fee_in_price is None:
        for item in pack.by_category("claims"):
            fee_in_price = _FEE_IN_PRICE_RE.search(item.text)
            if fee_in_price:
                break
    if fee_in_price:
        matched = fee_in_price.string
        report.issues.append(
            Issue(
                type=IssueType.FEE_IN_CLAIM_PRICE,
                severity=Severity.MEDIUM,
                text=matched[max(0, fee_in_price.start() - 60) : fee_in_price.start() + 80],
                reason=(
                    "госпошлина указана включённой в цену иска: по ч. 1 "
                    "ст. 91 ГПК РФ цена иска определяется без госпошлины, "
                    "госпошлина — судебный расход (ст. 98 ГПК РФ)"
                ),
            )
        )

    # ── Пошлина и цена иска в исковом заявлении ────────────────────
    # В судебном акте пошлина проверяется в резолютивной части. В иске
    # она стоит в шапке, а ошибка там — оставление без движения, поэтому
    # проверка отдельная и не зависит от ключа «operative». Цена иска
    # сверяется с расчётом материалов: завышенная цена завышает и
    # пошлину, и подсудность.
    claim_text = "\n".join(s.text for s in draft.sections)
    claim_like = (
        "исковое заявление" in claim_text.lower()
        or "прошу" in claim_text.lower()
        or "госпошлина" in claim_text.lower()
    )
    is_claim_draft = claim_like and not any(s.key == "operative" for s in draft.sections)
    # ── Пошлина и цена иска в исковом заявлении ────────────────────
    # В судебном акте пошлина проверяется в резолютивной части. В иске
    # она стоит в шапке, а ошибка там — оставление иска без движения,
    # поэтому проверка отдельная и не зависит от ключа «operative».
    # Рукописная правка судьи приходит разделом с ключом «edited», а не
    # «header» — поэтому смотрим и на него.
    if is_claim_draft and claim_total > 0:
        # Дата для редакции пошлины: только явная дата подачи/рассмотрения.
        fee_date = judge_filing_date or getattr(pack, "filing_date", None)
        for section in draft.sections:
            if section.key not in {"header", "price", "edited"}:
                continue
            stated_fee = extract_fee(section.text)
            # Льготы по ЗПП и трудовым спорам: пошлина 0 ₽ lawful, и её
            # нельзя помечать как ошибку только потому, что цена иска > 0.
            fee_exempt = bool(
                re.search(
                    r"0\s*(?:₽|руб)[^\n]{0,30}\((?:ЗПП|трудовой спор)\)", claim_text, re.IGNORECASE
                )
            )
            is_arbitration = (pack.jurisdiction or "").strip().lower() == "arbitration"
            if is_arbitration:
                expected_fee = float(arbitration_fee(claim_total).amount)
            elif fee_date is None:
                # Без даты подачи редакцию не угадываем.
                continue
            else:
                expected_fee = state_fee(claim_total, fee_date)
            fee_ok = abs(expected_fee - stated_fee) <= 1 if stated_fee is not None else True
            if stated_fee is not None and not fee_exempt and not fee_ok:
                report.issues.append(
                    Issue(
                        type=IssueType.UNSUPPORTED_CLAIM,
                        severity=Severity.HIGH,
                        text=section.text[:200],
                        reason=(
                            f"госпошлина {stated_fee:.0f} руб. не совпадает с "
                            f"расчётной по цене иска {claim_total:.0f} руб.: "
                            f"{expected_fee:.0f} руб. "
                            "(ст. 333.19 НК РФ) — риск оставления иска без движения"
                        ),
                        section=section.name,
                    )
                )
            stated_price = extract_claim_price(section.text)
            if stated_price is not None and abs(stated_price - claim_total) > max(
                1.0, claim_total * 0.01
            ):
                report.issues.append(
                    Issue(
                        type=IssueType.CONTRADICTION,
                        severity=Severity.HIGH,
                        text=section.text[:200],
                        reason=(
                            f"цена иска в проекте {stated_price:.0f} руб. не "
                            f"совпадает с расчётом материалов {claim_total:.0f} руб."
                        ),
                        section=section.name,
                    )
                )

    # ── Проверки самого иска: давность, приложения, неустойка, сроки ──
    # Это не проверки судебного акта: они смотрят на иск как на документ,
    # который судья примет или оставит без движения. Материалы читаются
    # как единый текст — цитаты для них не нужны, нужен вопрос.
    if is_claim_draft:
        materials_text = "\n".join((pack.documents or {}).values()) or "\n".join(
            item.text for item in pack.items
        )
        request_text = "\n".join(s.text for s in draft.sections if s.key == "request") or claim_text
        # Рукописный иск — один раздел «edited», поэтому перечень
        # приложений вырезается из текста, а не берётся из секции.
        attach_match = re.search(r"Приложени[ея][^\n]{0,600}", claim_text, re.IGNORECASE)
        attachments_text = "\n".join(s.text for s in draft.sections if s.key == "attachments") or (
            attach_match.group(0) if attach_match else ""
        )
        body_text = claim_text.replace(attach_match.group(0), "") if attach_match else claim_text
        claim_findings: list[DateFinding | ClaimFinding | CalcFinding | TotalFinding] = []
        claim_findings.extend(
            check_case_limitation(
                judge_filing_date or getattr(pack, "filing_date", None),
                claim_text,
                materials_text,
                pack.category or "",
            )
        )
        claim_findings.extend(check_deadline_contradiction(claim_text, materials_text))
        claim_findings.extend(check_attachments(body_text, attachments_text))
        claim_findings.extend(check_penalty(claim_text, request_text, materials_text))
        claim_findings.extend(check_claim_qualification(claim_text, materials_text))
        claim_findings.extend(check_contributory_fault(claim_text, materials_text))
        claim_findings.extend(check_wrong_defendant(claim_text, materials_text))
        claim_findings.extend(check_facts_contradiction(claim_text, materials_text))
        claim_findings.extend(compare_calculation_tables(materials_text))
        stated_price = extract_claim_price(claim_text)
        price_kopecks = to_kopecks(f"{stated_price:.2f}") if stated_price is not None else None
        claim_findings.extend(check_totals(claim_text, price_kopecks))
        for rule_finding in evaluate_rules(materials_text, claim_text, calc_expected):
            claim_findings.append(
                DateFinding(
                    kind="RULE_PACK_HIT",
                    severity=rule_finding.severity,
                    reason=rule_finding.reason,
                    quote=rule_finding.quote,
                )
            )
        for claim_finding in claim_findings:
            try:
                issue_type = IssueType[claim_finding.kind]
                severity = Severity[claim_finding.severity]
            except KeyError:  # неизвестный вид — не теряем находку
                issue_type = IssueType.INCOMPLETE
                severity = Severity.MEDIUM
            report.issues.append(
                Issue(
                    type=issue_type,
                    severity=severity,
                    text=(claim_finding.quote or "")[:200],
                    reason=claim_finding.reason,
                )
            )

    # ── Заявления, меняющие исход (п. 76) ───────────────────────────
    # Пропуск срока исковой давности (ст. 199 ГК РФ) и снижение
    # неустойки (ст. 333 ГК РФ) суд разрешает только по заявлению
    # стороны — по своей инициативе они не применяются. Если такое
    # заявление есть в отзывах или протоколе, а проект о нём молчит,
    # судья не видит вопроса, который надо разрешить отдельно.
    # Молчание проекта проверяется по тем же маркерам, что и наличие
    # в материалах: лишнего не выдумываем.
    party_statements = [
        item
        for item in pack.items
        if item.category in ("objections", "protocol_findings", "disputed_facts")
    ]
    statement_text = " ".join(i.text.lower() for i in party_statements)

    def _find_statement(*needles: str) -> EvidenceItem | None:
        """Фрагмент-заявление, в котором нашлось хоть одно слово-маркер.

        Ищется по тому же признаку, по которому сработало условие, чтобы
        случай не StopIteration, когда маркер собран из разных фрагментов.
        """
        for item in party_statements:
            low = item.text.lower()
            if any(needle in low for needle in needles):
                return item
        # Ни один фрагмент не содержит маркер целиком (он собран из
        # разных фрагментов) — источником считаем «неизвестно», а не
        # первый фрагмент: цитата обязана указывать на заявление, иначе
        # судья увидит неверную ссылку (дефект D3).
        return None

    # Корень «давност» ловит все падежи («о пропуске срока исковой
    # давности», «давност»); точные фразы падежами разъезжались.
    if "давност" in statement_text and "давност" not in draft_text:
        source = _find_statement("давност")
        report.issues.append(
            Issue(
                type=IssueType.STATEMENT_LIMITATION,
                severity=Severity.HIGH,
                text=(source.text[:200] if source else ""),
                reason=(
                    "в материалах заявление о пропуске срока исковой "
                    "давности, а проект его не разрешает — суд применяет "
                    "давность только по заявлению стороны (ст. 199 ГК РФ, "
                    "ч. 2 ст. 196, п. 3 ст. 199 ГПК РФ)"
                ),
            )
        )

    # Снижение неустойки: корни «сниж»/«уменьш» плюс прямая ссылка на
    # ст. 333 ГК. Самого слова «неустойка» мало — ответчик может жаловаться
    # на размер долга, не прося снижения. «333» ищется как статья
    # («ст. 333»), а не как число: иначе сумма «333 рубля» давала ложное
    # замечание (дефект D4).
    reduction_requested = "неустойк" in statement_text and (
        "сниж" in statement_text
        or "уменьш" in statement_text
        or re.search(r"ст\.?\s*333", statement_text)
    )
    if reduction_requested and "неустойк" not in draft_text and "333" not in draft_text:
        source = _find_statement("сниж", "уменьш", "333")
        report.issues.append(
            Issue(
                type=IssueType.STATEMENT_PENALTY_REDUCTION,
                severity=Severity.HIGH,
                text=(source.text[:200] if source else ""),
                reason=(
                    "в материалах заявление о снижении неустойки, а проект "
                    "о нём не упоминает — суд снижает неустойку только по "
                    "заявлению стороны (ст. 333 ГК РФ)"
                ),
            )
        )

    # ── Таблица «обстоятельство — доказательства» ──────────────────
    # Считается по материалам, а не по проекту: она отвечает на вопрос,
    # откуда взято каждое обстоятельство, и её нельзя подделать текстом
    # модели.
    report.facts = subject_of_proof(pack.items)

    # ── Оценка доказательств (п. 5, ст. 67 ГПК РФ) ─────────────────
    # Суд оценивает каждое доказательство по относимости, допустимости
    # и достоверности, а все в совокупности — по достаточности. Система
    # оценку не выносит: она показывает, какие критерии нашлись в
    # проекте, а какие нет, и выносит вопросы наружу — позицию стороны,
    # выданную за доказательство, и заключение эксперта, принятое без
    # оценки наравне с другими (ч. 3 ст. 86 ГПК РФ).
    report.assessment = assessment_of(draft_text)

    assessment_issues = {
        "pleading_as_evidence": (IssueType.PLEADING_AS_EVIDENCE, Severity.HIGH),
        "expert_unassessed": (IssueType.EXPERT_UNASSESSED, Severity.MEDIUM),
        "not_assessed": (IssueType.EVIDENCE_NOT_ASSESSED, Severity.MEDIUM),
    }
    for assessment_finding in check_evidence_assessment(
        draft_text, [item.text for item in pack.items]
    ):
        issue_type, severity = assessment_issues[assessment_finding.kind]
        report.issues.append(
            Issue(
                type=issue_type,
                severity=severity,
                text=assessment_finding.evidence,
                reason=assessment_finding.reason,
            )
        )

    # Двойное взыскание одной суммы — критическая арифметическая ошибка,
    # даже если итог формально сходится.
    operative_text = "\n".join(
        section.text for section in draft.sections if section.key == "operative"
    )
    for amount in _duplicate_awards(operative_text):
        report.issues.append(
            Issue(
                type=IssueType.RESOL_TOTAL_MISMATCH,
                severity=Severity.CRITICAL,
                text=amount,
                reason=(
                    "сумма взыскана дважды в резолютивной части — "
                    "проверьте итог и состав требований"
                ),
            )
        )

    # Проверка цитат разделов: документ из citations должен существовать в pack.documents.
    # Не помечаем QUOTE_NOT_FOUND; если цитата — просто имя файла/ссылка на документ,
    # проверяем только наличие документа (basename, регистронезависимо).
    doc_by_base: dict[str, str] = {}
    for doc_name in (pack.documents or {}):
        base = ntpath.basename(str(doc_name).replace("/", "\\")).strip().casefold()
        if base and base not in doc_by_base:
            doc_by_base[base] = str(doc_name)
    # Совместимость: citations часто ссылаются на source_document из evidence items.
    for item in pack.items:
        src = str(getattr(item, "source_document", "") or "").strip()
        if not src:
            continue
        base = ntpath.basename(src.replace("/", "\\")).strip().casefold()
        if base and base not in doc_by_base:
            doc_by_base[base] = src
    source_texts_norm: list[str] | None = None
    existing_missing = {
        str(issue.text).strip().casefold()
        for issue in report.issues
        if issue.type in {IssueType.MISSING_SOURCE, IssueType.CITATION_DANGLING}
    }
    has_doc_index = bool(pack.documents)
    for section in draft.sections:
        seen_missing: set[str] = set()
        for citation in section.citations:
            raw = str(citation).strip()
            if not raw:
                continue
            candidate = raw.split(",", 1)[0].strip()
            base = ntpath.basename(candidate.replace("/", "\\")).strip().casefold()
            if not base:
                continue
            if base in doc_by_base:
                continue
            # Если строка цитаты реально встречается в тексте источника, это цитата, а не имя файла.
            if source_texts_norm is None:
                source_texts_norm = [
                    " ".join(str(text).casefold().split())
                    for text in (pack.documents or {}).values()
                ]
            raw_norm = " ".join(raw.casefold().split())
            if raw_norm and any(raw_norm in src for src in source_texts_norm):
                continue
            looks_like_name = (
                "/" in candidate
                or "\\" in candidate
                or re.search(r"\.[A-Za-z0-9]{2,5}$", candidate) is not None
                or (
                    len(candidate) <= 120
                    and "\n" not in candidate
                    and len(candidate.split()) <= 8
                )
            )
            if not looks_like_name:
                continue
            # Без индекса документов не делаем ложных HIGH-срабатываний.
            if not has_doc_index:
                continue
            dedupe_key = base
            if dedupe_key in seen_missing:
                continue
            # D2 и другие проверки уже могли добавить issue по этой же цитате.
            if raw.casefold() in existing_missing:
                continue
            seen_missing.add(dedupe_key)
            report.issues.append(
                Issue(
                    type=IssueType.MISSING_SOURCE,
                    severity=Severity.HIGH,
                    text=raw[:200],
                    reason=(
                        f"Документ из citations не найден в материалах дела: {candidate}. "
                        "Проверьте имя файла или источник цитаты."
                    ),
                    section=section.name,
                )
            )

    # ── Guardrails: утечка акта в материалы и служебный текст модели ──
    for guardrail in check_materials(pack.documents.values()):
        report.issues.append(
            Issue(
                type=IssueType.MATERIAL_LEAK,
                severity=Severity.HIGH,
                text=guardrail.fragment,
                reason=guardrail.message,
            )
        )
    for guardrail in check_output("\n".join(section.text for section in draft.sections)):
        report.issues.append(
            Issue(
                type=IssueType.FORBIDDEN_OUTPUT,
                severity=Severity.HIGH,
                text=guardrail.fragment,
                reason=guardrail.message,
            )
        )

    # ── Итоговый статус ────────────────────────────────────────────
    critical = [i for i in report.issues if i.severity is Severity.CRITICAL]
    issue_dicts = [issue.to_dict() for issue in report.issues]
    open_gaps, _judge_facts = apply_answers(find_gaps(issue_dicts), gap_answers)
    if any(gap.blocking for gap in open_gaps):
        report.status = VerificationStatus.BLOCKED
    elif critical or any(item.severity is not Severity.LOW for item in report.issues):
        # LOW — информационная заметка для человека, она не блокирует PASS.
        report.status = VerificationStatus.REVIEW_REQUIRED

    return report


def compare_versions(text_a: str, text_b: str) -> dict[str, int]:
    """Сравнить две версии проекта (п.31).

    Простой подсчёт различий по предложениям: полноценный diff нужен
    только для отображения правок, а не для хранения — хранятся полные
    тексты версий.
    """
    sentences_a = [s.strip() for s in re.split(r"(?<=[.;])\s+", text_a) if s.strip()]
    sentences_b = [s.strip() for s in re.split(r"(?<=[.;])\s+", text_b) if s.strip()]
    set_a, set_b = set(sentences_a), set(sentences_b)
    return {
        "sentences_before": len(sentences_a),
        "sentences_after": len(sentences_b),
        "removed": len(set_a - set_b),
        "added": len(set_b - set_a),
        "unchanged": len(set_a & set_b),
    }
