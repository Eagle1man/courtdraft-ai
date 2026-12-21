"""Политика внешней обработки уголовных материалов: default deny.

Псевдонимизация не отменяет режим персональных данных и адвокатской тайны.
Поэтому каждый вызов блокируется, пока все гейты не подтверждены для
конкретного дела, задачи и исходного текста.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from app.config import LLMProviderName, Settings
from app.masking import MaskingError, assert_external_safe

CLOUD_TASK_ALLOWLIST: frozenset[str] = frozenset(
    {
        "abstract_legal_reasoning",
        "norm_selection",
        "prose_skeleton",
        "contradiction_explanation",
    }
)
CLOUD_TASK_DENYLIST: frozenset[str] = frozenset(
    {
        "full_document",
        "verbatim_protocol",
        "billing",
        "medical",
        "minor",
        "identity_resolution",
        "vault_lookup",
    }
)

_SPECIAL_CATEGORY = re.compile(
    r"медицинск\w*|диагноз|психиатр\w*|нарколог\w*|\bВИЧ\b|интимн\w*|"
    r"лечени\w*|заболеван\w*|терапи\w*|госпитал\w*|амбулатор\w*|"
    r"несовершеннолетн\w*|малолетн\w*|\b\d{1,2}\s*[- ]?летн\w*\b|"
    r"судимост\w*|осужд[её]н\w*|приговор\w*|обвиняем\w*|подозреваем\w*|"
    r"биометр\w*|\bДНК\b|отпечатк\w*\s+пальц|генотип|"
    r"религиозн\w*|национальност\w*|этническ\w*|"
    r"полов\w*\s+преступлени|экспертиз\w*\s+психич",
    re.IGNORECASE,
)
#: Токены, которые выдаёт CaseVault. Это уже псевдонимы, а не персональные
#: данные, поэтому перед проверкой они заменяются пробелами той же длины.
_ALLOWED_TOKEN = re.compile(
    r"\[(?:ЛИЦО|ДЕЛО|ОРГ|АДРЕС|ТЕЛ|ДОК|ИДЕНТ)-\d{1,3}\]"
    r"|\[ДАТА:D[+-]\d{1,5}\]"
)
#: СНИЛС, паспорт (серия пишется парами: «45 06 123456»), ИНН-10/12.
#: Разделители — только пробел/табуляция/дефис: `\s` склеивал группы цифр
#: через перевод строки и давал ложные совпадения.
_IDENTIFIER = re.compile(
    r"\b\d{3}[- ]?\d{3}[- ]?\d{3}[- ]?\d{2}\b"
    r"|\b\d{4}[ \t]?\d{6}\b"
    r"|\b\d{2}[ \t]\d{2}[ \t]\d{6}\b"
    r"|\b\d{12}\b"
)
#: Телефон в записи +7…, 8…, 7… с любыми обычными разделителями, но без
#: перевода строки: разрыв строки не должен склеивать два разных числа.
_PHONE = re.compile(
    r"(?<![\d+])(?:\+?7|8)[ \t-]*\(?\d{3}\)?[ \t-]*\d{3}[ \t-]*\d{2}[ \t-]*\d{2}(?!\d)"
)
_CALENDAR_DATE = re.compile(
    r"\b\d{1,2}[.]\d{1,2}[.]\d{4}\b|\b(?:19|20)\d{2}-\d{1,2}-\d{1,2}\b"
)

_RESIDUAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("identifier", _IDENTIFIER),
    ("phone", _PHONE),
    ("calendar_date", _CALENDAR_DATE),
)

#: Слово имени: заглавная буква и строчные/дефис, без переноса строки.
_NAME_WORD = r"[А-ЯЁ][а-яё-]{1,24}"
#: Список должен совпадать с `vault._ROLE_WORDS`: иначе маскировка и
#: остаточная проверка по-разному оценят один и тот же текст.
_ROLE_WORDS = (
    "Допрошен|Допрошена|Обвиняется|Обвиняемый|Обвиняемая|"
    "Задержан|Задержана|Привлеч[её]н|Привлеч[её]на|"
    "Осужд[её]н|Осужд[её]на|Подозреваемый|Подозреваемая|"
    "Свидетель|Потерп[её]вший|Потерп[её]вшая|Защитник|Прокурор|Судья"
)
#: Отчество с падежным окончанием: Иванович, Ивановича, Викторовны.
_PATRONYMIC_TAIL = re.compile(
    r"(?:ович|евич|ич|овн|евн|ичн|иничн)"
    r"(?:а|я|у|ю|е|ы|и|ом|ем|ой|ей|ою|ею)?$",
    re.IGNORECASE,
)
#: Полное ФИО — три слова в одной строке. Шаблон нарочно не берёт `\s+`:
#: перенос строки между «Тест Тестович» и «Права, предусмотренные…» раньше
#: склеивал их в ложное ФИО. Осмысленность проверяет `_person_present`:
#: третье слово обязано быть отчеством, иначе это просто три заглавных слова.
_FULL_NAME = re.compile(
    rf"\b(?!(?:{_ROLE_WORDS})\b)"
    rf"({_NAME_WORD})[ \t]+({_NAME_WORD})[ \t]+({_NAME_WORD})\b"
)
#: Имя с отчеством сразу после роли: «Допрошен: Свидетель 0001 Пробный
#: Пробович». Без фамилии это всё ещё человек, но только в контексте роли.
_ROLE_NAME = re.compile(
    rf"\b(?:{_ROLE_WORDS})\b[ \t:]+(?:\d{{3,4}}[ \t]+)?"
    rf"({_NAME_WORD})[ \t]+({_NAME_WORD})\b",
    re.IGNORECASE,
)
_SURNAME_INITIALS = re.compile(rf"\b{_NAME_WORD}[ \t]+[А-ЯЁ]\.[ \t]*[А-ЯЁ]\.")
_INITIALS_SURNAME = re.compile(rf"\b[А-ЯЁ]\.[ \t]*[А-ЯЁ]\.[ \t]+{_NAME_WORD}\b")

MAX_CLOUD_CHARS = 6000
CONSENT_TTL_HOURS = 24


class DenyReason(StrEnum):
    CLOUD_DISABLED = "cloud_disabled"
    PROVIDER_NOT_CLOUD = "provider_not_cloud"
    NO_CONSENT = "no_consent"
    CONSENT_INVALID = "consent_invalid"
    CONSENT_EXPIRED = "consent_expired"
    CONSENT_CASE_MISMATCH = "consent_case_mismatch"
    TASK_NOT_ALLOWED = "task_not_allowed"
    TASK_DENIED = "task_denied"
    SPECIAL_CATEGORY = "special_category"
    RESIDUAL_PII = "residual_pii"
    EXTERNAL_GUARD_REJECTED = "external_guard_rejected"
    EMPTY_PAYLOAD = "empty_payload"
    TOO_LARGE = "too_large"
    VAULT_LEAKS = "vault_leaks"


@dataclass(frozen=True)
class Consent:
    """Разрешение доверителя, ограниченное делом, задачами и сроком."""

    case_id: str
    granted_by: str
    granted_at: datetime
    tasks: tuple[str, ...]
    client_informed: bool
    expires_at: datetime | None = None

    def valid_for(
        self,
        task: str,
        now: datetime | None = None,
        *,
        case_id: str | None = None,
    ) -> bool:
        moment = now or datetime.now(UTC)
        if not self.client_informed or not self.granted_by.strip() or not self.tasks:
            return False
        if case_id is not None and self.case_id != case_id:
            return False
        if self.granted_at.tzinfo is None or moment.tzinfo is None:
            return False
        granted = self.granted_at.astimezone(UTC)
        current = moment.astimezone(UTC)
        default_limit = granted + timedelta(hours=CONSENT_TTL_HOURS)
        if self.expires_at is not None:
            if self.expires_at.tzinfo is None:
                return False
            # Явный срок не может продлить действие согласия сверх TTL.
            limit = min(self.expires_at.astimezone(UTC), default_limit)
        else:
            limit = default_limit
        return granted <= current <= limit and task in self.tasks


@dataclass
class Decision:
    allowed: bool
    reasons: list[DenyReason] = field(default_factory=list)
    detail: str = ""

    @property
    def explain(self) -> str:
        if self.allowed:
            return "внешняя модель разрешена для этой задачи"
        return "внешняя модель запрещена: " + ", ".join(reason.value for reason in self.reasons)


def special_category_present(text: str) -> bool:
    return bool(_SPECIAL_CATEGORY.search(text or ""))


def _person_present(text: str) -> bool:
    """Найти осмысленное ФИО, а не три заглавных слова подряд.

    Проверка согласована с маскировкой `CaseVault`: полное ФИО требует
    отчества в третьем слове, пара «имя + отчество» принимается только
    после слова-роли, а фамилия — только с инициалами. Иначе «Тест
    Тестович» + «Права» или «Пробный экземпляр» блокировали бы отправку.
    """
    for match in _FULL_NAME.finditer(text):
        if _PATRONYMIC_TAIL.search(match.group(3)) is not None:
            return True
    for match in _ROLE_NAME.finditer(text):
        if _PATRONYMIC_TAIL.search(match.group(2)) is not None:
            return True
    return (
        _SURNAME_INITIALS.search(text) is not None
        or _INITIALS_SURNAME.search(text) is not None
    )


def residual_pii(text: str) -> list[str]:
    """Категории остаточных PII без сырых значений в отчёте.

    Разрешённые токены CaseVault — не персональные данные, а псевдонимы,
    поэтому перед проверкой они заменяются пробелами. Это ещё и не даёт
    токену слипнуться с соседними цифрами в ложное совпадение.
    """
    scan = _ALLOWED_TOKEN.sub(lambda match: " " * len(match.group(0)), text or "")
    found = [name for name, pattern in _RESIDUAL_PATTERNS if pattern.search(scan)]
    if _person_present(scan):
        found.append("person")
    return found


def decide(
    settings: Settings,
    *,
    case_id: str,
    task: str,
    masked_text: str,
    consent: Consent | None,
    vault_leaks: list[str],
) -> Decision:
    """Проверить все гейты; разрешение выдаётся только при пустом списке причин."""
    reasons: list[DenyReason] = []
    if not settings.allow_cloud_llm:
        reasons.append(DenyReason.CLOUD_DISABLED)
    if settings.llm_provider is not LLMProviderName.OPENAI:
        reasons.append(DenyReason.PROVIDER_NOT_CLOUD)
    if task in CLOUD_TASK_DENYLIST:
        reasons.append(DenyReason.TASK_DENIED)
    if task not in CLOUD_TASK_ALLOWLIST:
        reasons.append(DenyReason.TASK_NOT_ALLOWED)
    if consent is None:
        reasons.append(DenyReason.NO_CONSENT)
    elif consent.case_id != case_id:
        reasons.append(DenyReason.CONSENT_CASE_MISMATCH)
    elif (
        not consent.client_informed
        or not consent.granted_by.strip()
        or not consent.tasks
        or consent.granted_at.tzinfo is None
        or (consent.expires_at is not None and consent.expires_at.tzinfo is None)
    ):
        reasons.append(DenyReason.CONSENT_INVALID)
    elif not consent.valid_for(task, case_id=case_id):
        reasons.append(DenyReason.CONSENT_EXPIRED)
    if special_category_present(masked_text):
        reasons.append(DenyReason.SPECIAL_CATEGORY)
    if vault_leaks:
        reasons.append(DenyReason.VAULT_LEAKS)
    if residual_pii(masked_text):
        reasons.append(DenyReason.RESIDUAL_PII)
    try:
        assert_external_safe(masked_text)
    except MaskingError:
        reasons.append(DenyReason.EXTERNAL_GUARD_REJECTED)
    if not (masked_text or "").strip():
        reasons.append(DenyReason.EMPTY_PAYLOAD)
    if len(masked_text or "") > MAX_CLOUD_CHARS:
        reasons.append(DenyReason.TOO_LARGE)
    return Decision(
        allowed=not reasons,
        reasons=reasons,
        detail=f"задача={task}, знаков={len(masked_text or '')}",
    )
