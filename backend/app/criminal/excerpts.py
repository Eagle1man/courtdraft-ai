"""Готовые дословные выдержки: модель выбирает номер, а не пишет цитату.

Замер на локальной модели показал: при свободной генерации цитат даже с
инструкцией «копируй дословно» модель пересказывает, и quote-gate пропускает
лишь 27–29% пунктов. Причина не в старании модели, а в самом задании: просить
генератор текста выдать точную подстроку источника — значит надеяться, что
генерация случайно совпадёт с источником.

Здесь роли разделены. Код детерминированно нарезает материал на выдержки,
которые заведомо проходят quote-gate, и нумерует их. Модель возвращает только
номер выдержки и, по желанию, дословную часть этой выдержки. Цитату берёт код
из источника, поэтому выдумать её невозможно: остаётся единственный класс
ошибки — выбрать не ту выдержку, а это видно человеку по тексту.

Требования к выдержке продиктованы действующим гейтом, а не удобством:
`thesis` обязан быть дословной подстрокой `quote`, а даты и PII, которые
маскировка не скрыла, гейт отклоняет. Поэтому такие фрагменты отсекаются
здесь, до отправки, — иначе модель выбирала бы выдержку, которую гейт всё
равно отклонит.

Текст выдержки — точная подстрока источника, включая переводы строк. Гейт
принимает точное совпадение или совпадение после безопасной нормализации
(ё/е, кавычки, тире, многоточие, пробелы — см. `quote_match`); замену буквы,
цифры, регистра или порядка слов он по-прежнему отклоняет. Для показа модели
пробелы схлопываются, но при выборе тезиса код возвращает исходный фрагмент,
а не строку модели.
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app.criminal.policy import residual_pii

# Тот же шаблон использует quote-gate. Держим его здесь, чтобы список
# выдержек и проверка не разошлись: гейт запрещает даты в thesis, значит
# выдержка с датой не может стать тезисом.
CALENDAR_DATE = re.compile(
    r"\b\d{1,2}[.]\d{1,2}[.]\d{4}\b|\b(?:19|20)\d{2}-\d{1,2}-\d{1,2}\b"
)

# Конец предложения — точка/восклицание/вопрос и заглавная буква. Одна точка
# после строчной буквы — это «ст. 75», «т.е.», инициал; резать там нельзя,
# иначе выдержка начинается с обрывка.
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[А-ЯЁA-Z«\"(])")
_CLAUSE_BREAK = re.compile(r"[;:]\s+")
_WHITESPACE = re.compile(r"\s+")
_LETTER = re.compile(r"[А-Яа-яЁёA-Za-z]")
# Для поиска тезиса в выдержке, когда модель схлопнула пробелы или переводы
# строк: слова тезиса ищутся подряд, регистр берётся из источника.
_WORD_GAP = re.compile(r"\s+")

MAX_ITEMS = 8
MAX_RESPONSE_CHARS = 20_000

DEFAULT_PER_DOCUMENT = 6
DEFAULT_POOL_LIMIT = 24
DEFAULT_MAX_TOTAL_CHARS = 3000

EXCERPT_SCHEMA: dict[str, object] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["items"],
    "properties": {
        "items": {
            "type": "array",
            "maxItems": MAX_ITEMS,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["quote_id", "thesis"],
                "properties": {
                    # Порядок свойств важен: Ollama строит грамматику в этом
                    # порядке, и модель сначала пишет тезис, затем номер.
                    "thesis": {"type": "string", "minLength": 5},
                    "quote_id": {"type": "integer", "minimum": 1},
                },
            },
        },
    },
}

SYSTEM = (
    "Ты выбираешь готовые дословные выдержки по номеру, а не пишешь текст. "
    "Верни JSON items: в каждом пункте сначала thesis — дословная часть "
    "выдержки, затем quote_id — номер выдержки из списка. Если выделить часть "
    "не можешь, повтори выдержку целиком. Новые цитаты, номера вне списка и "
    "собственные формулировки запрещены. Не более 8 выдержек."
)


@dataclass(frozen=True)
class Excerpt:
    """Нумерованная выдержка: номер видит модель, текст — только код."""

    number: int
    document_id: str
    text: str


def _normalize(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip()


def _safe_as_thesis(text: str) -> bool:
    """Выдержка обязана пройти будущий гейт, иначе выбирать её бессмысленно."""
    flat = _normalize(text)
    return not CALENDAR_DATE.search(flat) and not residual_pii(flat)


def _pieces(text: str, *, min_chars: int, max_chars: int) -> list[str]:
    """Куски источника, каждый из которых способен стать тезисом по гейту."""
    out: list[str] = []
    for sentence in _SENTENCE_BREAK.split(text):
        sentence = sentence.strip()
        if not sentence:
            continue
        length = len(_normalize(sentence))
        in_range = min_chars <= length <= max_chars
        if in_range and _safe_as_thesis(sentence):
            out.append(sentence)
            continue
        # Длинное или «неудобное» предложение режем по «;» и «:»: так из
        # «Допрос 10.01.2026; защитник не участвовал» выживает вторая часть.
        # Обрывок короче min_chars тезисом не читается, поэтому не берём.
        out.extend(
            piece
            for piece in (part.strip() for part in _CLAUSE_BREAK.split(sentence))
            if min_chars <= len(_normalize(piece)) <= max_chars
            and _safe_as_thesis(piece)
        )
    return out


def build_excerpts(
    texts: Mapping[str, str],
    *,
    per_document: int = DEFAULT_PER_DOCUMENT,
    limit: int = DEFAULT_POOL_LIMIT,
    min_chars: int = 15,
    max_chars: int = 240,
    max_total_chars: int = DEFAULT_MAX_TOTAL_CHARS,
) -> list[Excerpt]:
    """Нарезать материал на выдержки, которые гейт примет как тезис.

    Выдержки распределяются между документами по кругу: иначе первый документ
    забирает весь бюджет, и модель видит только его. Номера сквозные — по ним
    модель и отвечает.
    """
    per_by_id: dict[str, list[str]] = {}
    for document_id, text in texts.items():
        chosen: list[str] = []
        seen: set[str] = set()
        for piece in _pieces(text, min_chars=min_chars, max_chars=max_chars):
            key = _normalize(piece)
            if key in seen or not _LETTER.search(key) or not _safe_as_thesis(piece):
                continue
            seen.add(key)
            chosen.append(piece)
            if len(chosen) >= per_document:
                break
        if chosen:
            per_by_id[document_id] = chosen

    excerpts: list[Excerpt] = []
    total_chars = 0
    depth = 0
    document_ids = list(per_by_id)
    while len(excerpts) < limit:
        added = False
        for document_id in document_ids:
            chosen = per_by_id[document_id]
            if depth >= len(chosen):
                continue
            piece = chosen[depth]
            if total_chars + len(piece) > max_total_chars:
                continue
            excerpts.append(
                Excerpt(number=len(excerpts) + 1, document_id=document_id, text=piece)
            )
            total_chars += len(piece)
            added = True
            if len(excerpts) >= limit:
                break
        if not added:
            break
        depth += 1
    return excerpts


def render(excerpts: Sequence[Excerpt]) -> str:
    """Список для модели: номер, документ, текст в одну строку."""
    return "\n".join(
        f"{item.number}. [{item.document_id}] {_normalize(item.text)}"
        for item in excerpts
    )


def _locate_thesis(candidate: str, excerpt: str) -> str | None:
    """Найти тезис в выдержке и вернуть исходное написание, а не строку модели."""
    candidate = _normalize(candidate)
    if not candidate:
        return None
    if candidate in excerpt:
        return candidate
    words = _WORD_GAP.split(candidate)
    if len(words) < 2:
        return None
    pattern = re.compile(
        r"\s+".join(re.escape(word) for word in words), re.IGNORECASE
    )
    match = pattern.search(excerpt)
    return match.group(0) if match else None


def _thesis_from(item: dict[str, object], excerpt: Excerpt) -> tuple[str, str | None]:
    """Тезис — дословная часть выдержки; иначе сама выдержка. Выдумка не проходит."""
    raw = item.get("thesis")
    if isinstance(raw, str):
        located = _locate_thesis(raw, excerpt.text)
        if located and len(_normalize(located)) >= 5 and _safe_as_thesis(located):
            return located, None
    if not _safe_as_thesis(excerpt.text):
        return "", f"выдержка {excerpt.number}: не годится как тезис (дата или PII)"
    return excerpt.text, None


@dataclass(frozen=True)
class SelectionIssue:
    """Отклонённый элемент ответа: нужен для ремонта, а не только для счёта."""

    position: int
    quote_id: int | None
    thesis: str
    reason: str


@dataclass(frozen=True)
class SelectionResult:
    """Разбор ответа модели: принятые пункты и отклонённые элементы."""

    claims: list[dict[str, str]]
    problems: list[str]
    issues: list[SelectionIssue]
    item_count: int
    #: Номера выдержек, которые модель действительно вернула (для ремонта).
    returned_ids: frozenset[int]


def resolve_selection_detailed(
    response_text: str, excerpts: Sequence[Excerpt]
) -> SelectionResult:
    """Превратить номера в пункты с цитатами из источника, сохранив отказы.

    Структурные ошибки (не JSON, нет items, больше 8 пунктов) — ValueError:
    вызывающий код отличает их от содержательного отказа гейта.
    Неизвестный номер или неподходящая выдержка — замечание, а не исключение.
    Пустой список items допустим: модель вправе не найти пригодных выдержек.
    """
    if len(response_text) > MAX_RESPONSE_CHARS:
        raise ValueError("ответ модели превышает допустимый размер")
    try:
        payload = json.loads(response_text)
    except (TypeError, ValueError) as exc:
        raise ValueError("ответ модели не является JSON") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise ValueError("ответ модели не содержит items")
    items = payload["items"]
    if len(items) > MAX_ITEMS:
        raise ValueError("ответ модели содержит слишком большой список")

    by_number = {item.number: item for item in excerpts}
    claims: list[dict[str, str]] = []
    problems: list[str] = []
    issues: list[SelectionIssue] = []
    returned_ids: set[int] = set()
    used: set[int] = set()
    for position, item in enumerate(items, 1):
        if not isinstance(item, dict):
            reason = "некорректный элемент ответа"
            problems.append(f"пункт {position}: {reason}")
            issues.append(SelectionIssue(position, None, "", reason))
            continue
        number = item.get("quote_id")
        raw_thesis = item.get("thesis")
        thesis_text = raw_thesis if isinstance(raw_thesis, str) else ""
        # bool — подкласс int: True не должен означать выдержку 1.
        if isinstance(number, bool) or not isinstance(number, int):
            reason = "номер выдержки не указан"
            problems.append(f"пункт {position}: {reason}")
            issues.append(SelectionIssue(position, None, thesis_text, reason))
            continue
        excerpt = by_number.get(number)
        if excerpt is None:
            reason = f"выдержки {number} нет в списке"
            problems.append(f"пункт {position}: {reason}")
            issues.append(SelectionIssue(position, number, thesis_text, reason))
            continue
        returned_ids.add(number)
        if number in used:
            continue
        thesis, problem = _thesis_from(item, excerpt)
        if problem:
            problems.append(f"пункт {position}: {problem}")
            issues.append(SelectionIssue(position, number, thesis_text or excerpt.text, problem))
            continue
        used.add(number)
        claims.append({
            "thesis": thesis,
            "document_id": excerpt.document_id,
            "quote": excerpt.text,
        })
    return SelectionResult(
        claims=claims,
        problems=problems,
        issues=issues,
        item_count=len(items),
        returned_ids=frozenset(returned_ids),
    )


def resolve_selection(
    response_text: str, excerpts: Sequence[Excerpt]
) -> tuple[list[dict[str, str]], list[str]]:
    """Совместимый интерфейс: принятые пункты и замечания по отклонённым."""
    result = resolve_selection_detailed(response_text, excerpts)
    return result.claims, result.problems
