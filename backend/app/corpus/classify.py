"""Отнесение документа к нормам или практике.

Ошибка классификации дороже отказа: если решение суда попадёт в реестр
норм, система начнёт цитировать его как статью кодекса. Поэтому при
неоднозначности импортёр останавливается и требует явного указания.

Приоритет сигналов:

1. явный ``kind`` в выгрузке или ключ ``--kind`` для файла;
2. поля дела (``case_number``, ``court``, ``decision_date``) — практика;
3. статья + кодекс — норма;
4. заголовки «Статья N» + кодекс — норма;
5. «Именем Российской Федерации», «ПРИГОВОР» — практика.

Практика может ссылаться на статьи УК, поэтому поле ``article`` само по
себе не делает документ нормой.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from .errors import ClassificationError
from .models import RawRecord

#: Коды, которые продукт проверяет (совпадает с verification.laws).
KNOWN_CODES = ("ГПК", "ГК", "НК", "КоАП", "АПК", "УК", "УПК", "ТК", "СК", "КАС")

#: Полные названия кодексов → короткий код.
_CODE_NAMES: dict[str, str] = {
    "уголовный кодекс": "УК",
    "уголовно-процессуальный кодекс": "УПК",
    "гражданский кодекс": "ГК",
    "гражданский процессуальный кодекс": "ГПК",
    "арбитражный процессуальный кодекс": "АПК",
    "налоговый кодекс": "НК",
    "кодекс об административных правонарушениях": "КоАП",
    "трудовой кодекс": "ТК",
    "семейный кодекс": "СК",
    "кодекс административного судопроизводства": "КАС",
}

_CODE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("УПК", re.compile(r"\bУПК\s*(?:РФ)?\b", re.IGNORECASE)),
    ("УК", re.compile(r"\bУК\s*(?:РФ)?\b", re.IGNORECASE)),
    ("ГПК", re.compile(r"\bГПК\s*(?:РФ)?\b", re.IGNORECASE)),
    ("ГК", re.compile(r"\bГК\s*(?:РФ)?\b", re.IGNORECASE)),
    ("АПК", re.compile(r"\bАПК\s*(?:РФ)?\b", re.IGNORECASE)),
    ("НК", re.compile(r"\bНК\s*(?:РФ)?\b", re.IGNORECASE)),
    ("КоАП", re.compile(r"\bКоАП\s*(?:РФ)?\b", re.IGNORECASE)),
    ("ТК", re.compile(r"\bТК\s*(?:РФ)?\b", re.IGNORECASE)),
    ("СК", re.compile(r"\bСК\s*(?:РФ)?\b", re.IGNORECASE)),
    ("КАС", re.compile(r"\bКАС\s*(?:РФ)?\b", re.IGNORECASE)),
)

_ARTICLE_HEADING = re.compile(r"(?m)^\s*Статья\s+\d+(?:\.\d+)?\s*[.)]")
_PRACTICE_MARKERS = re.compile(r"Именем\s+Российской\s+Федерации", re.IGNORECASE)
#: Заголовок акта ищется только отдельной строкой: слово «решение»
#: встречается и в тексте нормы.
_PRACTICE_HEADING = re.compile(
    r"(?mi)^\s*(?:ПРИГОВОР|ПОСТАНОВЛЕНИЕ|ОПРЕДЕЛЕНИЕ|РЕШЕНИЕ)\s*$"
)
_VERDICT_MARKERS = re.compile(r"(?m)^\s*(?:УСТАНОВИЛ|РЕШИЛ|ПРИГОВОРИЛ)\b")

Kind = Literal["law", "practice"]


@dataclass(frozen=True, slots=True)
class Classification:
    """Результат отнесения документа."""

    kind: Kind
    code: str
    reason: str


def normalize_code(raw: str) -> str:
    """Привести название кодекса к короткому коду.

    «УК РФ», «Уголовный кодекс Российской Федерации» и «УК» — один и
    тот же кодекс. Неизвестное значение возвращается как есть: решение
    о допустимости принимает вызывающий код, а не эта функция.
    """
    value = " ".join(raw.replace("ё", "е").lower().split())
    if not value:
        return ""
    for name, code in _CODE_NAMES.items():
        if value.startswith(name):
            return code
    upper = raw.strip().upper().replace("РФ", "").strip(" .")
    if upper in KNOWN_CODES:
        return upper
    if upper in {"КОАП", "КОАП РФ"}:
        return "КоАП"
    return raw.strip()


def detect_code(*texts: str) -> str:
    """Найти кодекс по названию в тексте.

    Просматривается начало документа: в статье УПК слово «УК» может
    встретиться в ссылке, но заголовок и первые строки называют свой
    кодекс. Если найдено несколько разных кодов — это неоднозначность,
    и возвращается пустая строка.
    """
    found: set[str] = set()
    for text in texts:
        head = text[:600]
        for code, pattern in _CODE_PATTERNS:
            if pattern.search(head):
                found.add(code)
    return next(iter(found)) if len(found) == 1 else ""


def classify(
    record: RawRecord,
    *,
    default_kind: Kind | None = None,
    default_code: str = "",
) -> Classification:
    """Отнести запись к нормам или практике.

    ``default_kind`` — решение человека для файла, в котором нет
    метаданных (например, TXT с текстом кодекса). Оно сильнее
    эвристик, но не отменяет проверку обязательных полей.
    """
    explicit = record.get("kind").lower()
    if explicit:
        kind = parse_kind(explicit)
        code = _record_code(record, default_code="")
        return Classification(kind, code, "явный kind в выгрузке")
    if default_kind is not None:
        code = _record_code(record, default_code=default_code)
        return Classification(default_kind, code, "явный kind для файла")

    has_case = any(record.get(field) for field in ("case_number", "court", "decision_date"))
    has_article = bool(record.get("article"))
    code = _record_code(record, default_code=default_code)
    heading_count = len(_ARTICLE_HEADING.findall(record.text))

    if has_case:
        return Classification("practice", code, "поля дела в выгрузке")

    if has_article:
        if not code:
            raise ClassificationError(
                f"{record.provenance.source_name} {record.provenance.locator}: "
                "есть номер статьи, но кодекс не определён. Укажите поле code "
                "или ключ --code."
            )
        return Classification("law", code, "номер статьи и кодекс")

    if heading_count and code:
        return Classification("law", code, f"заголовки статей ({heading_count}) и кодекс")

    if _PRACTICE_MARKERS.search(record.text) or _PRACTICE_HEADING.search(record.text):
        return Classification("practice", code, "маркер судебного акта")

    if _VERDICT_MARKERS.search(record.text) and code:
        return Classification("practice", code, "вводные части судебного акта")

    raise ClassificationError(
        f"{record.provenance.source_name} {record.provenance.locator}: "
        "не удалось отнести документ к нормам или практике. "
        "Укажите kind в выгрузке или --kind law|practice для файла."
    )


def parse_kind(raw: str) -> Kind:
    value = raw.strip().lower()
    if value in ("law", "норма", "нормы", "кодекс", "закон"):
        return "law"
    if value in ("practice", "практика", "суд", "решение", "приговор"):
        return "practice"
    raise ClassificationError(f"неизвестный kind: {raw!r} (ожидается law или practice)")


def _record_code(record: RawRecord, *, default_code: str) -> str:
    raw = record.get("code") or default_code
    if raw:
        return normalize_code(raw)
    return detect_code(record.get("title"), record.text)
