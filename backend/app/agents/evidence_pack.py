"""Пакет доказательств (Фаза 8, ТЗ п.26).

Evidence Pack — то, из чего Draft Agent строит проект. Смысл в том,
чтобы модель НЕ придумывала: каждый блок пакета содержит факты со
ссылкой на источник, а система проверки потом сверяет текст проекта
с этим пакетом.

Категории соответствуют `evidence_categories` шаблона решения.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Any, cast

from app.agents.claim_phrases import looks_like_claim
from app.config import Settings, get_settings
from app.models.entities import CaseDocument, DocumentChunk

# Ключевые суммы дела: извлекаются регулярками, а не поручаются модели.
# Модель на 1.5B параметров не умеет надёжно считать и путает цифры —
# значит, числа в проект попадают только из материалов.
MONEY_RE = re.compile(
    # Сумма с необязательными копейками: «120 000», «120 000,00», «150000».
    # Копейки не часть суммы: «120 000,00 руб.» — это 120000, а не 00.
    #
    # Между числом и валютой в договорах стоит сумма прописью в скобках:
    # «500 000 (пятьсот тысяч) рублей». Без этой ветки сумма займа не
    # извлекалась вовсе, хотя в тексте она есть.
    r"(\d{1,3}(?:[\d  \u00a0]\d{3})+|\d+)(?:,\d{1,2})?"
    r"(?:\s*\([^)]{0,120}\))?"
    r"\s*(?P<unit>руб(?:\.|лей|ля)?|тыс|тысяч)",
    re.IGNORECASE,
)

# Аббревиатура кодекса используется в проверке проекта: «статья 310 ГК»
# должно находиться так же надёжно, как «статья 310 ГК РФ».
ABBREVIATIONS = (
    "ГПК",
    "ГК",
    "УК",
    "АПК",
    "ТК",
    "СК",
    "КАС",
    "КоАП",
)
MONTHS = (
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)
DATE_RE = re.compile(r"(\d{1,2})\s+(" + "|".join(MONTHS) + r")\s+(\d{4})\s*года")
# «21.01.2013» — частая запись; без неё дата не попадала в pack.dates,
# и расчёт пошлины по редакции на дату дела оставался без даты.
DATE_DOT_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b")


def _clean_number(raw: str) -> str:
    """«120 000» -> «120000», с защитой от мусора вида «2026-11-04»."""
    digits = re.sub(r"[^\d]", "", raw)
    if not digits or len(digits) > 12:
        return ""
    return digits


@dataclass
class EvidenceItem:
    """Факт с источником."""

    category: str
    text: str
    source_document: str
    source_type: str
    page: int | None = None
    chunk_anchor: str = ""
    # Числа, извлечённые из источника: модель не должна их придумывать.
    amounts: list[str] = field(default_factory=list)
    #: Порядок предложения внутри документа.
    #:
    #: Пакет группируется по категориям, поэтому по индексу в списке
    #: порядок восстановить нельзя: фраза из середины требования
    #: оказывалась рядом с чужой. Без этого номера склейка требования
    #: собирала «взыскать с ответчика расходы по госпошлине» в один
    #: пункт с задолженностью, и сумма терялась. Ноль означает
    #: «порядок неизвестен» — для фактов, созданных вне пакета.
    order: int = 0

    @property
    def citation(self) -> str:
        """Человекочитаемая ссылка для интерфейса (п.36)."""
        parts = [self.source_document]
        if self.page is not None:
            parts.append(f"с. {self.page}")
        return ", ".join(parts)

    def to_dict(self) -> dict[str, object]:
        return {
            "category": self.category,
            "text": self.text,
            "source": self.source_document,
            "document_type": self.source_type,
            "page": self.page,
            "chunk": self.chunk_anchor,
            "citation": self.citation,
            "amounts": self.amounts,
        }


@dataclass
class EvidencePack:
    """Пакет доказательств для генерации проекта."""

    case_number: str = ""
    court_name: str = ""
    category: str = ""
    # Дата подачи иска из карточки дела. Отдельный факт: по тексту документов
    # её нельзя определить надёжно, а для давности она необходима.
    filing_date: date | None = None
    items: list[EvidenceItem] = field(default_factory=list)
    participants: list[str] = field(default_factory=list)
    amounts: list[str] = field(default_factory=list)
    dates: list[str] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    #: Полные тексты документов дела: имя файла -> текст.
    #:
    #: items хранит только размеченные фразы — по делу real-06 это
    #: 1 241 символ из 4 255. Для исхода требований нужны сплошные
    #: предложения установительной части («исков подлежит удовлетворению
    #: частично», «взыскивает моральный вред в сумме 2000 рублей»), и в
    #: размеченных фразах их может не быть вовсе: классификатор оставляет
    #: по одному признаку на фразу. Читать исход с диска в черновике
    #: нельзя — там только то, что вошло в пакет.
    documents: dict[str, str] = field(default_factory=dict)

    #: Реквизиты, найденные в самих документах дела, а не взятые из
    #: карточки. Пусто, если в материалах их нет.
    #:
    #: Карточку заводит тот, кто создаёт дело в интерфейсе, и она
    #: может не совпадать с документами (на живом деле карточка
    #: содержала «суд советского района» и «1w121», а в иске —
    #: «мировой судья судебного участка № 123» и «2-456/2025»).
    #: Акт пишется по документам, а расхождение показывается проверкой.
    court_from_docs: str = ""
    case_number_from_docs: str = ""

    #: Вид судопроизводства дела: ``civil``, ``arbitration`` или пусто.
    #:
    #: Нужен генератору (выбор шаблона и норм в промпте) и верификатору
    #: (расхождение кодекса в проекте с видом дела). Раньше тип дела в
    #: пакет не попадал вовсе, и проект по арбитражному делу применял
    #: ГПК РФ — 21 случай из 26 на живом тесте.
    jurisdiction: str = ""

    #: Тексты норм из базы знаний (ГК/ГПК/АПК). Пусто, если база
    #: выключена или индекс не построен: генерация не должна зависеть от
    #: наличия RAG.
    law_context: list[str] = field(default_factory=list)

    #: Нормативные ссылки, фактически найденные в текстах материалов.
    #: Заполняется детерминированным парсером (``extract_material_laws``), без
    #: не генерацией модели; список используется в промпте и верификации.
    #: Пустой список означает, что детерминированный парсер не нашёл норм;
    #: в этом случае фиксируется gap, а не подставляется «общая» норма.
    material_laws: list[str] = field(default_factory=list)
    #: Есть ли в материалах дела хотя бы одна найденная материальная норма.
    has_material_laws: bool = False

    #: Лимит символов общего контекста на промпт секции. Значение берётся
    #: из настройки (DRAFT_CONTEXT_CHARS): для 7B с малым num_ctx это
    #: жёсткое ограничение, для 1.5B с малым окном ещё строже.
    context_budget: int = 4000

    #: Трассируемые spans/facts/ledger, загруженные для конкретного дела.
    trace_context: dict[str, Any] | None = None

    def by_category(self, category: str) -> list[EvidenceItem]:
        return [item for item in self.items if item.category == category]

    def categories_present(self) -> list[str]:
        return sorted({item.category for item in self.items})

    def text_for(self, category: str, limit: int = 8) -> str:
        """Собрать текстовый блок категории для подсказки модели."""
        found = self.by_category(category)[:limit]
        if not found:
            return ""
        return "\n".join(f"- {item.text} (источник: {item.citation})" for item in found)

    def to_dict(self) -> dict[str, object]:
        return {
            "case_number": self.case_number,
            "court_name": self.court_name,
            "category": self.category,
            "participants": self.participants,
            "amounts": self.amounts,
            "dates": self.dates,
            "gaps": self.gaps,
            "has_material_laws": self.has_material_laws,
            "material_laws": list(self.material_laws),
            "items": [item.to_dict() for item in self.items],
        }

    def summary(self) -> str:
        lines = [
            f"Дело № {self.case_number}",
            f"Суд: {self.court_name}",
            f"Категория: {self.category}",
        ]
        if self.participants:
            lines.append("Участники: " + "; ".join(self.participants))
        if self.amounts:
            lines.append("Суммы: " + ", ".join(self.amounts[:8]) + " руб.")
        if self.dates:
            lines.append("Даты: " + "; ".join(self.dates[:8]))
        lines.append("")
        lines.append("Категории с данными: " + ", ".join(self.categories_present()))
        return "\n".join(lines)


class DraftTemplateUnsupportedError(ValueError):
    """Для этого вида судопроизводства шаблон проекта акта не предусмотрен.

    Отдельный тип, а не общий ValueError: API обязан ответить 4xx с
    объяснением, а не 500. Уголовное дело не может молча получить
    гражданский шаблон — это был бы акт не того вида производства.
    """


#: Виды судопроизводства, для которых проекта акта в продукте нет.
#:
#: Уголовное дело ведётся отдельным контуром (`/api/criminal`), который
#: готовит аналитическую записку защиты, а не приговор. Шаблона приговора
#: в репозитории нет, и подставлять гражданский нельзя.
#:
#: Русские написания тоже перечислены: `case_type` — свободная строка
#: формы, и «уголовное» в ней означает то же самое, что каноническое
#: `criminal` из `app.ingestion.jurisdiction`.
_CRIMINAL_TEMPLATE_MESSAGE = (
    "Для уголовного дела шаблон проекта судебного акта не предусмотрен: "
    "формирование приговора не поддерживается. Уголовное дело "
    "анализируется в отдельном контуре /api/criminal."
)
UNSUPPORTED_CASE_TYPES: dict[str, str] = {
    "criminal": _CRIMINAL_TEMPLATE_MESSAGE,
    "уголовное": _CRIMINAL_TEMPLATE_MESSAGE,
    "уголовный": _CRIMINAL_TEMPLATE_MESSAGE,
}

#: Какой шаблон соответствует виду судопроизводства.
#:
#: `world_judgment` намеренно не выбирается автоматически: по ч. 3–4
#: ст. 199 ГПК РФ он содержит только вводную и резолютивную части, а на
#: тесте нужен полный проект. Мировой судья остаётся гражданским делом,
#: суд берётся из материалов.
TEMPLATE_BY_CASE_TYPE: dict[str, str] = {
    "arbitration": "arbitration_judgment",
    "civil": "civil_judgment",
}

DEFAULT_TEMPLATE = "civil_judgment"


def template_name_for_case(case_type: str) -> str:
    """Шаблон по виду судопроизводства дела.

    Неизвестный или пустой тип — гражданский шаблон: это прежнее
    поведение, и оно не может ухудшить уже существующие дела.

    Уголовный тип — исключение: ``DraftTemplateUnsupportedError``. Молчаливый
    переход к гражданскому шаблону давал проект решения по ГПК РФ по
    материалам уголовного дела.
    """
    normalized = (case_type or "").strip().lower()
    unsupported = UNSUPPORTED_CASE_TYPES.get(normalized)
    if unsupported is not None:
        raise DraftTemplateUnsupportedError(unsupported)
    return TEMPLATE_BY_CASE_TYPE.get(normalized, DEFAULT_TEMPLATE)


def load_template(
    settings: Settings | None = None, *, name: str = DEFAULT_TEMPLATE
) -> dict[str, Any]:
    """Загрузить шаблон судебного акта по имени.

    ``world_judgment`` — вариант для мирового судьи (ч. 3–4 ст. 199
    ГПК РФ): стороны получают резолютивную часть, мотивированное
    решение составляется по заявлению.
    """
    if not name.replace("_", "").isalnum():
        raise ValueError(f"Недопустимое имя шаблона: {name}")
    cfg = settings or get_settings()
    path = cfg.templates_dir / f"{name}.json"
    if not path.exists():
        raise FileNotFoundError(f"Шаблон не найден: {path}")
    parsed: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return parsed


def _page_for_offset(document: CaseDocument, position: int) -> int | None:
    """Страница по смещению в тексте документа.

    Провенанс берётся из чанков: у каждого есть page и границы символов.
    Если чанков нет (документ собран в тесте) — страница неизвестна, и
    возвращается None. Подставлять page_count нельзя: это номер последней
    страницы, а не страницы цитаты.
    """
    chunks = getattr(document, "chunks", None)
    if not isinstance(chunks, list):
        return None
    for chunk in cast("list[DocumentChunk]", chunks):
        start = chunk.character_start
        end = chunk.character_end
        if start is None or end is None:
            continue
        if start <= position < end:
            return chunk.page
    return None


def _sentences(text: str) -> list[str]:
    """Разбить на осмысленные фразы — они и станут фактами.

    Короткие фразы отбрасываются, но не все: в исковом заявлении
    требование разбито на строки, и строка с суммой бывает очень
    короткой:

        Взыскать с Фирма «...» в пользу Образцов Пётр Петрович
        задолженность по договору поставки № Д-2026/001
        в размере 150000 руб.

    «в размере 150000 руб.» — 22 символа, и при пороге 25 эта строка
    молча выпадала из пакета вместе с суммой. Резолютивная часть
    оказывалась без суммы при полном пакете доказательств.

    Границы фраз не должны резать высказывание посередине. Наивный
    split резал после «ст.» и после номера пункта, цитата в проекте
    решения начиналась с «56 ГПК РФ каждая сторона…», а начало
    «Согласно ст.» уходило в другой фрагмент — владелец дел увидел
    это как «ерунду в тексте». Плюс одиночный перевод строки в файлах
    — это перенос строки, а не конец фразы.
    """
    # Перенос строки внутри абзаца склеиваем; двойной перевод
    # (граница абзаца) остаётся границей фразы.
    text = re.sub(r"(?<![.!?…:])\n(?!\n)", " ", text)

    parts = re.split(r"(?<=[.;!?…])\s+|\n+", text)
    merged: list[str] = []
    for part in parts:
        candidate = part.strip()
        if not candidate:
            continue
        if merged and (_continues_after(merged[-1]) or _kopecks_follows(merged[-1], candidate)):
            merged[-1] = f"{merged[-1]} {candidate}"
        else:
            merged.append(candidate)

    kept: list[str] = []
    for candidate in merged:
        if len(candidate) > 25:
            kept.append(candidate)
        elif _carries_critical_data(candidate):
            # Короткая, но несёт сумму, дату или требование — её
            # нельзя терять.
            kept.append(candidate)
    return kept


# Сокращения, после которых точка не заканчивает фразу. Разбор без
# этого правила обрезал цитаты посередине (см. _sentences).
_NOT_A_BREAK = re.compile(
    r"(?:^|[\s(«])"
    r"(?:ст|ч|пп|п|абз|подп|гр|ул|пер|им|тт|рис|стр|лит|обр|др|напр|"
    r"т\.к|т\.е|т\.д|т\.п|и\.о|г|гг|пр)"
    r"\.$",
    re.IGNORECASE,
)
# Номер пункта списка: «1.» — не предложение.
_LIST_MARKER = re.compile(r"^\d{1,3}[.)]$")


def _continues_after(previous: str) -> bool:
    """Правда ли, что предыдущий фрагмент кончился не на границе фразы."""
    return bool(_NOT_A_BREAK.search(previous) or _LIST_MARKER.match(previous))


# «9 122 руб. 19 коп.» — ОДНА сумма, и точка после «руб.» здесь не
# конец фразы, а граница между рублями и копейками.
#
# Без этого правила split резал сумму посередине: «…в размере 9 122
# руб.» и «19 коп.» становились двумя фактами, крошечный второй
# отсекался лимитом фактов на документ (PER_DOCUMENT_LIMIT), и в
# проект уходило 9 122 вместо 9 122,19 — потеря 19 копеек, которую
# ловила только сверка итога.
_RUB_END = re.compile(r"(?:^|[\s(«])руб\.$", re.IGNORECASE)
_KOPECKS_START = re.compile(r"^\d{1,2}\s*коп", re.IGNORECASE)


def _kopecks_follows(previous: str, candidate: str) -> bool:
    """Соединяет «…руб.» с последующими копейками «19 коп.».

    Соединение только в эту сторону: «руб.» + копейки даёт одну сумму,
    а «коп.» + следующее предложение слило бы два требования в одно.
    """
    return bool(_RUB_END.search(previous) and _KOPECKS_START.match(candidate))


# Признаки того, что короткая фраза не может быть отброшена.
_CRITICAL = re.compile(
    r"\d[\d\s\u00a0]*(?:\s*\([^)]{0,120}\))?\s*(?:руб|коп|₽)"  # сумма
    r"|\d{1,2}\s+(?:январ|феврал|март|апрел|ма|июн|июл|август|сентябр|октяб|нояб|декаб)"
    r"|\bвзыск\w+|\bудовлетвори\w+|\bтреб\w+|\bобяза\w+",
    re.I,
)


def _carries_critical_data(text: str) -> bool:
    """Несёт ли короткая фраза сумму, дату или само требование."""
    return bool(_CRITICAL.search(text))


def extract_money(text: str) -> list[str]:
    """Достать денежные суммы. Числа не доверяем модели.

    Копейки отбрасываются: в «120 000,00 руб.» сумма — это 120000,
    а «00» само по себе суммой не является и, попав в пакет, дало бы
    ложное срабатывание при проверке проекта.
    """
    found: list[str] = []
    for match in MONEY_RE.finditer(text):
        raw = match.group(1)
        digits = _clean_number(raw)
        if not digits:
            continue
        # «120 тыс» = 120000. Смотрим именно на единицу сразу за числом:
        # «500 000 (пятьсот тысяч) рублей» — это 500000, а не 500 млн;
        # слово «тысяч» внутри пояснения в скобках суммой не является.
        if match.group("unit").lower().startswith("тыс"):
            digits = str(int(digits) * 1000)
        # Сумма короче трёх цифр рядом со словом «руб» — это копейки,
        # а не сумма требования.
        if len(digits) < 3:
            continue
        if digits not in found:
            found.append(digits)
    return found


def extract_dates(text: str) -> list[str]:
    found: list[str] = []
    for day, month, year in DATE_RE.findall(text):
        value = f"{int(day)} {month} {year}"
        if value not in found:
            found.append(value)
    for day, month, year in DATE_DOT_RE.findall(text):
        month_number = int(month)
        if not 1 <= month_number <= 12:
            continue
        value = f"{int(day)} {MONTHS[month_number - 1]} {year}"
        if value not in found:
            found.append(value)
    return found


# ── Реквизиты дела, названные в самих документах ──────────────────
#
# Карточка дела — то, что ввёл человек; документы — то, что есть в
# деле. Для проекта судебного акта второе главнее: реквизиты суда и
# номера должны совпадать с тем, что лежит в производстве.

# Формы одного и того же суда в документах: дательный (в шапке),
# родительный (во вводной) и именительный.
_COURT_FORMS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"((?:мировому|федеральному|районному|городскому|верховному)"
            r"\s+судье\s+судебного\s+участка\s+№?\s*\d+(?:-\d+)?"
            r"[^\n,;]{0,70})",
            re.IGNORECASE,
        ),
        "мировой судья",
    ),
    (
        re.compile(
            r"((?:мирового|федерального|районного|городского)"
            r"\s+судьи\s+судебного\s+участка\s+№?\s*\d+(?:-\d+)?"
            r"[^\n,;]{0,70})",
            re.IGNORECASE,
        ),
        "мировой судья",
    ),
    (
        re.compile(
            r"((?:мировой|федеральный)\s+судья\s+судебного\s+участка"
            r"\s+№?\s*\d+(?:-\d+)?[^\n,;]{0,70})",
            re.IGNORECASE,
        ),
        "",
    ),
    # «В Савеловский районный суд г. Москвы».
    (
        re.compile(
            r"\bв\s+([А-ЯЁ][А-ЯЁа-яё\s-]{3,60}\s+суд\b[^\n,.;]{0,60})",
        ),
        "",
    ),
)

_CASE_NUMBER = re.compile(r"дело\s+№\s*(\d+(?:-\d+)?/\d{4})", re.IGNORECASE)


def court_from_materials(text: str) -> str:
    """Суд, названный в документах дела (или пустая строка)."""
    # Переносы строк схлопываются: в шапке адрес суда часто разбит на
    # две строки («… участка № 123\nрайона Хамовники г. Москвы»), и
    # без этого совпадения не было.
    flat = re.sub(r"\s+", " ", text)
    for pattern, rewrite in _COURT_FORMS:
        found = pattern.search(flat)
        if not found:
            continue
        value = " ".join(found.group(1).split())
        if rewrite:
            head = value.split(" ", 2)
            # «мировому судье судебного…» → «мировой судья судебного…»
            value = f"{rewrite} {' '.join(head[2:])}"
        return value[0].upper() + value[1:]
    return ""


def case_number_from_materials(text: str) -> str:
    """Номер гражданского дела из документов (или пустая строка)."""
    found = _CASE_NUMBER.search(text)
    return found.group(1) if found else ""


#: Сколько фрагментов берётся из одного документа в одну категорию.
#:
#: Раньше лимит стоял на категорию целиком, и документы в конце списка
#: не давали ничего: договор, платёжка и заключение эксперта оказывались
#: вне пакета, хотя их тип распознавался верно.
PER_DOCUMENT_LIMIT = 6

# Служебные строки документа, которые не являются фактом дела:
# заголовок «Документ 5. …», адрес, телефон, опись приложений
# («Расчёт процентов … — 1 л., 2 экз.»), подпись.
#
#: Их не было в пакете раньше: они попадали в категорию требований и
#: в цитаты сторон — в резолютивной части появлялся пункт «Расчёт
#: процентов по ст. 395 ГК РФ», которого в иске нет.
_SERVILE = re.compile(
    r"^документ\s+\d+\."
    r"|^приложени\w*\s*[№#]"
    r"|^/\s*стр"
    r"|\bтел(?:\.|:)\s*\+?"
    r"|e-mail"
    r"|@\w+\.\w+"
    r"|—\s*\d+\s*л\.,\s*\d+\s*экз"
    r"|^\d+\s*л\.\s*,?\s*\d+\s*экз"
    # Паспортные и адресные реквизиты из шапки: в акт и в цитаты они
    # не идут, а «Ответчик: …, паспорт 45 15 112233, выдан …» целиком
    # подхватывалось как довод ответчика.
    r"|паспорт\s+\d{2}\s+\d{2}"
    r"|код\s+подразделени"
    r"|\bвыдан\s+(?:ОУФМС|ГУ\s+МВД|УМВД|МВД|ФМС)"
    r"|г\.\s*р\."
    r"|^\s*адрес\s*:"
    r"|^(?:подпись|расшифровка\s+подписи)\b",
    re.IGNORECASE,
)

#: Адрес — реквизит шапки, пока строка короткая (см. _servile).
_SERVILE_ADDRESS = re.compile(r"^\d{6},\s*г\.|ул\.\s+\w+,\s+д\.", re.IGNORECASE)


def _servile(sentence: str) -> bool:
    """Строка служебная, а не факт дела (см. _SERVILE)."""
    stripped = sentence.strip()
    if len(stripped) < 12:
        return True
    if _SERVILE_ADDRESS.search(stripped) and len(stripped) < 140:
        # Короткая адресная строка — реквизит шапки. Длинная с тем же
        # упоминанием («место нахождения ответчика: …») остаётся
        # фактом дела и в пакете остаётся.
        return True
    return bool(_SERVILE.search(stripped))


def _classify(sentence: str, doc_type: str) -> str:
    """Определить категорию факта по содержанию и типу документа.

    Тип документа сильнее содержимого фразы. По одному содержанию
    стороны путались: «Возражений против рассмотрения дела … не имею»
    писал истец, а читалось как довод ответчика, и в цитатах ответчика
    оказывались слова истца (живое дело 1w121: 4 из 7 цитат в разделе
    «Доводы ответчика» были чужими).
    """
    s = sentence.lower()

    # Возражения ответчика — его позиция целиком. Формально в них
    # бывают и ссылки на нормы, но раздел «Доводы ответчика» должен
    # получить доводы, а не пустоту, поэтому нормы остаются
    # legal_position, а остальное — objections.
    if doc_type == "RESPONSE":
        if any(w in s for w in ("статья", "статьи", "ст.", "гк рф", "гпк рф")):
            return "legal_position"
        return "objections"

    # Требования истца распознаются раньше остальных правил (см. историю
    # в git: из 46 фактов в «claims» попадал один).
    if looks_like_claim(sentence):
        return "claims"
    # Настоящая ссылка на возражения в документе, тип которого не
    # опознался («Возражения на исковое заявление», «возражений против
    # иска не имею»). Формулировка о порядке рассмотрения («возражений
    # против рассмотрения дела … не имею») сюда НЕ попадает: это не
    # довод против иска, а согласие с порядком разбирательства.
    if "просит отказать" in s or re.search(
        r"возражени\w+\s+(?:на\s+исковое\s+заявлени"
        r"|против\s+(?:иска|исковых\s+требований|требований))",
        s,
    ):
        return "objections"
    if any(w in s for w in ("обязал", "обязуется", "договор", "постав")):
        return "evidence"
    if any(w in s for w in ("оплат", "перечислен", "руб", "платеж")):
        return "evidence"
    if any(w in s for w in ("суд установил", "установлено", "выводы")):
        return "established_facts"
    if "эксперт" in s or "заключение" in s:
        return "evidence"
    if any(w in s for w in ("статья", "статьи", "ст.", "гк рф", "гпк рф")):
        return "legal_position"
    if doc_type == "PROTOCOL":
        return "protocol_findings"
    return "evidence"


#: Заголовок документа — строка не длиннее этой: короткое название
#: в начале файла, а не содержание документа (см. build_evidence_pack).
TITLE_MAX = 120

#: Нумерованный пункт договора: «1.», «2)», «1.1.», «а)».
#:
#: Такая строка — условие договора, а не название документа. Без этого
#: пункт 1 договора займа («1. Займодавец передает … 500 000 … рублей»)
#: попадал в «заголовки» первых строк и целиком отбрасывался, хотя несёт
#: сумму займа. Сумма уходила из пакета, и расчёт опирался на текст иска.
_NUMBERED_CLAUSE = re.compile(r"^(?:\d+(?:\.\d+)*[.)]|[а-яА-Я]\))\s+")


_SUBSTANTIVE = re.compile(
    r"\d[\d\s\u00a0]*(?:\s*\([^)]{0,120}\))?\s*(?:руб|коп|₽)"
    r"|\bпроцент\w*"
    r"|\bсрок\w*"
    r"|\bвозврат\w*|\bвозвраща\w*|\bвозврати\w*|\bпогас\w*",
    re.IGNORECASE,
)


def _substantive_clause(sentence: str) -> bool:
    """Несёт ли пункт существенное условие договора.

    Существенные условия — сумма, срок, проценты, порядок возврата.
    При лимите фрагментов они занимают места первыми: иначе длинный
    договор вытеснял из пакета пункт с суммой займа, и подтверждение
    расчёта оставалось без источника.
    """
    return bool(_SUBSTANTIVE.search(sentence))


def _strip_heading(sentence: str, titles: set[str]) -> str:
    """Снять название документа с начала фразы.

    Название в файле часто стоит без точки и приклеивается к первому
    предложению («Возражение на исковое заявление\\nОтветчик не
    согласен…» — перенос строки внутри абзаца склеивается), поэтому
    сравнение по полному тексту не работает: фраза уходила в доводы
    ответчика вместе с названием документа. Название снимается, остаток
    остаётся фактом дела.
    """
    stripped = sentence.strip()
    lowered = stripped.lower()
    for title in sorted(titles, key=len, reverse=True):
        if lowered.startswith(title):
            return stripped[len(title) :].strip(" ,.;:—-")
    return stripped


def build_evidence_pack(
    case_number: str,
    court_name: str,
    category: str,
    documents: list[CaseDocument],
    *,
    case_type: str = "",
    filing_date: date | None = None,
    settings: Settings | None = None,
) -> EvidencePack:
    """Собрать пакет доказательств из документов дела.

    Правило: факт попадает в пакет только вместе с источником.
    Факта без источника не бывает — иначе модель получит «факты из
    воздуха» и подтвердит их как обстоятельства дела.
    """
    pack = EvidencePack(
        case_number=case_number,
        court_name=court_name,
        category=category,
        filing_date=filing_date,
        jurisdiction=(case_type or "").strip().lower(),
        context_budget=(settings or get_settings()).draft_context_chars,
    )

    grouped: dict[str, list[tuple[CaseDocument, str, int | None]]] = defaultdict(list)
    all_amounts: list[str] = []
    all_dates: list[str] = []
    # Номер предложения в документе — по id(), потому что одинаковых
    # строк в документе может быть несколько. Нумерация с единицы:
    # ноль означает «порядок неизвестен» для фактов, созданных вне
    # пакета, и не должен совпадать с номером первого предложения.
    sentence_order: dict[int, int] = {}
    sentence_counter = [1]

    for document in documents:
        text = document.text or ""
        if not text.strip():
            continue

        # Сплошной текст документа — для проверок, которым нужны
        # предложения целиком (исход требований: resolve_outcomes).
        pack.documents[document.filename] = text

        for amount in extract_money(text):
            if amount not in all_amounts:
                all_amounts.append(amount)
        for date_value in extract_dates(text):
            if date_value not in all_dates:
                all_dates.append(date_value)

        # Имя истца/ответчика берём из реквизитов первых абзацев документов.
        head = text[:600]
        # Один и тот же человек встречается под разными ролями в разных
        # документах («Ответчик:» в иске и «Поставщик:» в договоре), поэтому
        # собираем имя -> роль, иначе участник дублируется в пакете.
        found_roles: dict[str, str] = {}
        for pattern, role in (
            (r"Истец:\s*([^\n,]+)", "истец"),
            (r"Ответчик:\s*([^\n,]+)", "ответчик"),
            (r"Покупатель:\s*([^\n]+)", "истец"),
            (r"Поставщик:\s*([^\n]+)", "ответчик"),
        ):
            for name in re.findall(pattern, head):
                clean = name.strip().rstrip(".")
                if clean and clean not in found_roles:
                    found_roles[clean] = role

        for clean, role in found_roles.items():
            if not any(p.startswith(clean + " (") for p in pack.participants):
                pack.participants.append(f"{clean} ({role})")

        # Заголовок документа в начале файла («Возражение на исковое
        # заявление», «ПРЕТЕНЗИЯ», «Опись приложений») — не факт дела.
        # Он попадал в доводы ответчика и в требования: раздел «Доводы
        # ответчика» начинался с названия самого документа.
        #
        # Заголовок — короткая отдельная строка. Брать за заголовки
        # предложения первых строк без ограничения по длине строки
        # нельзя: в документе, набранном в одну строку, такими
        # «заголовками» становились все фразы до первого числа, и
        # документ переставал давать в пакет вообще хоть один факт —
        # четыре документа из четырёх давали пустоту. Разбирается той же
        # функцией, что и весь текст, иначе заголовок, расколотый точкой
        # («Документ 5. Возражение…»), не совпадёт.
        titles: set[str] = set()
        for line in text.split("\n")[:6]:
            stripped_line = line.strip()
            if not stripped_line or len(stripped_line) > TITLE_MAX:
                continue
            if _NUMBERED_CLAUSE.match(stripped_line):
                # Нумерованный пункт — условие договора, а не название.
                # Раньше пункт 1 с суммой займа попадал в «заголовки» и
                # целиком отбрасывался вместе с существенным условием.
                continue
            if _carries_critical_data(stripped_line):
                # Короткая строка со суммой, датой или самим требованием
                # — факт дела, а не название документа.
                continue
            for fragment in _sentences(stripped_line):
                titles.add(fragment.strip().lower())

        search_from = 0
        for sentence in _sentences(text):
            # Страница считается по смещению предложения в тексте документа
            # и провенансу чанков. Раньше сюда попадал page_count — то есть
            # номер ПОСЛЕДНЕЙ страницы у каждой цитаты, включая первую.
            position = text.find(sentence, search_from)
            if position != -1:
                search_from = position + len(sentence)
            page = _page_for_offset(document, position) if position != -1 else None
            if sentence.strip().lower() in titles:
                continue
            # Название без точки приклеивается к первому предложению —
            # оно снимается с начала фразы, а сама фраза остаётся фактом.
            sentence = _strip_heading(sentence, titles)
            if not sentence:
                continue
            # Служебные строки (шапка, адрес, опись приложений) — не
            # факты дела: они попадали в требования и в цитаты сторон.
            if _servile(sentence):
                continue
            # Порядок предложения в документе. Пакет потом группируется
            # по категориям, и без этой метки восстановить порядок
            # невозможно — а он нужен, чтобы склеить требование из
            # нескольких строк.
            sentence_order[id(sentence)] = sentence_counter[0]
            sentence_counter[0] += 1
            category_name = _classify(sentence, document.document_type)
            grouped[category_name].append((document, sentence, page))

    # Порядок разделов пакета фиксирован: от известного к спорному.
    order = [
        "claims",
        "objections",
        "evidence",
        "protocol_findings",
        "established_facts",
        "legal_position",
        "disputed_facts",
    ]

    # Лимит раньше стоял на категорию, и документы, оказавшиеся в конце
    # списка, не давали ни одного факта: договор, платёжка и заключение
    # эксперта в споре о долге оказывались не учтены, хотя тип их
    # распознавался верно. В деле из демонстрации из шести документов
    # факты шли только из иска, протокола и отзыва.
    #
    # Лимит перенесён на документ: сколько фрагментов берётся из
    # одного файла. Договор в таком деле — доказательство, и молчать о
    # нём хуже, чем процитировать лишнее.
    for category_name in order:
        entries = grouped.get(category_name, [])
        if not entries:
            continue
        # Места в лимите занимают сначала существенные условия, затем
        # остальные фразы в исходном порядке. Одного лимита по порядку
        # мало: в договоре из 10+ пунктов сумма займа может стоять
        # позже шестого и вытеснялась бы протокольными фразами.
        by_document: dict[str, list[int]] = defaultdict(list)
        for index, (document, _sentence, _page) in enumerate(entries):
            by_document[document.filename].append(index)
        selected: set[int] = set()
        for indices in by_document.values():
            ranked = sorted(
                indices,
                key=lambda i: (0 if _substantive_clause(entries[i][1]) else 1, i),
            )
            selected.update(ranked[:PER_DOCUMENT_LIMIT])
        for index, (document, sentence, page) in enumerate(entries):
            if index not in selected:
                continue
            pack.items.append(
                EvidenceItem(
                    category=category_name,
                    text=sentence[:500],
                    source_document=document.filename,
                    source_type=document.document_type,
                    page=page,
                    chunk_anchor=f"{document.id}",
                    amounts=extract_money(sentence),
                    order=sentence_order[id(sentence)],
                )
            )

    pack.amounts = all_amounts[:20]
    pack.dates = all_dates[:20]

    # Реквизиты суда и номера дела — из документов, а не из карточки:
    # карточку заводят руками и она расходится с материалами.
    flat = "\n".join(pack.documents.values())
    pack.court_from_docs = court_from_materials(flat)
    pack.case_number_from_docs = case_number_from_materials(flat)

    # Нормативные ссылки, фактически упомянутые в материалах. Это признак
    # наличия правовой опоры в деле (без выдумывания): ссылка может быть в
    # иске/приложении/протоколе, даже если классификатор не выделил отдельную
    # категорию legal_position.
    from app.rag.laws import extract_material_laws

    material_laws = extract_material_laws(flat)
    pack.material_laws = material_laws
    pack.has_material_laws = bool(material_laws)

    # Пробелы: явные сигналы, если в материалах действительно нет данных.
    # legal_position: только при отсутствии нормативных ссылок в материалах.
    if not material_laws:
        pack.gaps.append("Нет данных: правовая позиция / подтверждённые нормы права")

    # established_facts: не ставим, если обстоятельства реально извлечены
    # (например, из исковых требований, возражений, протокола, доказательств),
    # даже когда отдельной категории established_facts нет.
    fact_categories = (
        "established_facts",
        "claims",
        "objections",
        "evidence",
        "protocol_findings",
        "disputed_facts",
    )
    if not any(pack.by_category(name) for name in fact_categories):
        pack.gaps.append("Нет данных: установленные обстоятельства")

    if not pack.amounts:
        pack.gaps.append("Нет данных: суммы требования")

    return pack
