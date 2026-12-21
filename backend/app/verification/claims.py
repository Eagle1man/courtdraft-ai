"""Разбиение проекта на проверяемые утверждения (Этап 4 ТЗ).

Зачем: проверка, которая смотрит на раздел целиком, пропускает
отдельное неверное утверждение внутри верного абзаца. Здесь текст
делится на фразы, и каждая проверяется отдельно:

* есть ли её числа и даты в материалах;
* каким документом она подтверждается;
* есть ли требование, которое в проект не попало (полнота).

Модуль ничего не сохраняет и не меняет статус документа: он готовит
`Claim` для отчёта (Этап 9) и для правил допуска (Этап 5).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal

from app.verification.contracts import (
    Claim,
    ClaimStatus,
    ClaimType,
    EvidenceReference,
)
from app.verification.deterministic import amounts_by_purpose

#: Минимальная длина фразы, которая считается утверждением. Короткие
#: обрывки («1.», «Итого») ничего не утверждают.
_MIN_CLAIM_CHARS = 40

#: Числовая дата в формах 12.07.2025, 12/07/2025, 12-07-2025.
_NUMERIC_DATE_RE = re.compile(
    r"(?<!\d)(\d{1,2})[./-](\d{1,2})[./-](\d{4})(?!\d)"
)

#: Дата словами: «12 июля 2025», «12 июля 2025 года», «12 июл. 2025».
_WORD_DATE_RE = re.compile(
    r"(?<!\d)(\d{1,2})\s+"
    r"(январ\w*|феврал\w*|март\w*|апрел\w*|ма[йя]|июн\w*|июл\w*|"
    r"август\w*|сентябр\w*|октябр\w*|ноябр\w*|декабр\w*)"
    r"\.?\s+(\d{4})(?:\s*(?:г\.|года))?",
    re.IGNORECASE,
)

_MONTH_STEMS: tuple[tuple[str, int], ...] = (
    ("январ", 1),
    ("феврал", 2),
    ("март", 3),
    ("апрел", 4),
    ("ма", 5),
    ("июн", 6),
    ("июл", 7),
    ("август", 8),
    ("сентябр", 9),
    ("октябр", 10),
    ("ноябр", 11),
    ("декабр", 12),
)

#: Признак нормативного акта непосредственно перед датой («... от 24.03.2016»).
#: Такая дата проверяется по корпусу норм, а не по материалам дела.
_NORMATIVE_DATE_PREFIX = re.compile(
    r"(?i)(?:постановлени\w*|пленум\w*|"
    r"определени\w*\s+(?:вс\b|верховн\w*)|"
    r"федеральн\w*\s+закон\w*|\bфз\b|закон\w*|ред\.?|редакци\w*)"
    r"[^.;:]{0,160}?\bот\s*$"
)


@dataclass(frozen=True, slots=True)
class _DateMention:
    """Дата в тексте: как написана, нормализованное значение и позиция."""

    raw: str
    value: tuple[int, int, int]
    start: int
    end: int


def _month_number(word: str) -> int:
    lowered = word.lower().replace("ё", "е")
    # «март» начинается с «ма», поэтому проверяется до мая.
    if lowered.startswith("мар"):
        return 3
    for stem, number in _MONTH_STEMS:
        if lowered.startswith(stem):
            return number
    return 0


def _valid_date(day: int, month: int, year: int) -> bool:
    return 1 <= day <= 31 and 1 <= month <= 12 and year > 0


def _date_mentions(text: str) -> list[_DateMention]:
    """Все даты текста в поддерживаемых формах.

    Сравнивать даты строками нельзя: «12.07.2025» и «12 июля 2025 года» —
    одна дата. Поэтому здесь сразу считается нормализованное значение.
    """
    source = text or ""
    mentions: list[_DateMention] = []

    for match in _NUMERIC_DATE_RE.finditer(source):
        day, month, year = (int(group) for group in match.groups())
        if _valid_date(day, month, year):
            mentions.append(
                _DateMention(match.group(0), (day, month, year), *match.span())
            )

    for match in _WORD_DATE_RE.finditer(source):
        day = int(match.group(1))
        month = _month_number(match.group(2))
        year = int(match.group(3))
        if month and _valid_date(day, month, year):
            mentions.append(
                _DateMention(match.group(0), (day, month, year), *match.span())
            )

    return mentions


def _is_normative_date(mention: _DateMention, text: str) -> bool:
    """Дата относится к нормативному акту, а не к материалам дела."""
    prefix = (text or "")[max(0, mention.start - 200) : mention.start]
    return _NORMATIVE_DATE_PREFIX.search(prefix) is not None


@dataclass(frozen=True, slots=True)
class ChunkProvenance:
    """Фрагмент документа с известным номером абзаца.

    `paragraph` проставляет ingestion, поэтому это точный номер, а не
    догадка по тексту. `text` — текст фрагмента, по нему проверяется
    попадание цитаты.
    """

    text: str
    paragraph: int | None = None
    char_start: int | None = None
    char_end: int | None = None


@dataclass(frozen=True, slots=True)
class DocumentSource:
    """Документ с провенансом для цитат.

    `pages` — пары (номер страницы, текст страницы). Пустой кортеж значит,
    что у документа нет разбивки на страницы (например, txt): номер
    страницы тогда неизвестен и не выдумывается.

    `chunks` — фрагменты ingestion: они знают абзац, к которому относится
    цитата. Без них абзац считается по переводам строки, только если
    вхождение цитаты однозначно.
    """

    filename: str
    text: str
    document_id: str | None = None
    pages: tuple[tuple[int, str], ...] = ()
    chunks: tuple[ChunkProvenance, ...] = ()


#: Обратная совместимость: можно передать и просто имя → текст, но тогда
#: провенанса нет, и цитата не может подтвердить утверждение.
DocumentInput = Mapping[str, str | DocumentSource]

_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")

#: Слова, по которым видно, что фраза что-то утверждает о факте.
_FACT_MARKERS = (
    "заключ", "переда", "получ", "возврат", "уплат", "оплат", "взыск",
    "являет", "состав", "призна", "отказ", "наруш", "начисл", "составл",
)


def split_claims(text: str) -> list[str]:
    """Разбить текст на фразы-утверждения.

    Фраза попадает в разбор, если в ней есть число, признак факта или
    хотя бы шесть слов. Оценочные фразы без чисел тоже нужны: их надо
    показать как «правилами не проверено», а не терять — иначе полнота
    декомпозиции неизмерима (ТЗ §9.2).
    """
    claims: list[str] = []
    for raw in _SENTENCE_RE.split((text or "").replace("\n", " ")):
        fragment = raw.strip()
        if len(fragment) < _MIN_CLAIM_CHARS:
            continue
        low = fragment.lower()
        has_number = bool(re.search(r"\d", fragment))
        words = re.findall(r"[А-Яа-яЁёA-Za-z]{2,}", fragment)
        if has_number or any(marker in low for marker in _FACT_MARKERS) or len(words) >= 6:
            claims.append(fragment)
    return claims


def _as_sources(documents: DocumentInput) -> dict[str, DocumentSource]:
    """Привести вход к документам с провенансом."""
    sources: dict[str, DocumentSource] = {}
    for name, value in (documents or {}).items():
        if isinstance(value, DocumentSource):
            sources[name] = value
        else:
            sources[name] = DocumentSource(filename=name, text=str(value or ""))
    return sources


def _page_for_quote(source: DocumentSource, needle: str) -> int | None:
    """Страница, где встречается цитата.

    Возвращается номер только если все найденные страницы совпадают:
    иначе номер неизвестен, и подставлять первый попавшийся нельзя.
    """
    if not needle:
        return None
    pages = {
        number
        for number, page_text in source.pages
        if needle in (page_text or "")
    }
    if len(pages) == 1:
        return next(iter(pages))
    return None


def _page_text(source: DocumentSource, page_number: int | None) -> str | None:
    """Текст известной страницы; None, если страница не определена."""
    if page_number is None:
        return None
    for number, page_text in source.pages:
        if number == page_number:
            return page_text or ""
    return None


def _paragraph_at_text(text: str, needle: str) -> int | None:
    """Абзац по смещению цитаты: число переводов строки + 1.

    Номер возвращается только для однозначного вхождения. Если цитата
    встречается несколько раз или пересекает границу абзаца, место
    неизвестно — подставлять первый попавшийся номер нельзя.
    """
    if not needle or "\n" in needle:
        return None
    index = text.find(needle)
    if index < 0 or text.find(needle, index + 1) >= 0:
        return None
    return text.count("\n", 0, index) + 1


def _paragraph_for_quote(
    source: DocumentSource, needle: str, page_text: str | None
) -> int | None:
    """Номер абзаца, где находится цитата.

    Приоритет — метаданные ingestion: чанк знает абзац точно. Если
    чанков нет, абзац считается по переводам строки внутри страницы (или
    всего текста). При неоднозначности возвращается None: лучше пусто,
    чем выдуманный номер.
    """
    if not needle:
        return None
    paragraphs = {
        chunk.paragraph
        for chunk in source.chunks
        if chunk.paragraph is not None and needle in (chunk.text or "")
    }
    if paragraphs:
        return next(iter(paragraphs)) if len(paragraphs) == 1 else None
    text = page_text if page_text is not None else source.text
    return _paragraph_at_text(text or "", needle)


def _documents_with(
    needle: str, documents: Mapping[str, DocumentSource]
) -> list[tuple[str, EvidenceReference]]:
    """Документы, где встречается число или дата, вместе с провенансом."""
    refs: list[tuple[str, EvidenceReference]] = []
    for name, source in documents.items():
        if not needle or needle not in (source.text or ""):
            continue
        page_number = _page_for_quote(source, needle)
        page_text = _page_text(source, page_number)
        refs.append(
            (
                name,
                EvidenceReference(
                    document=source.filename,
                    quote=needle,
                    exact=True,
                    source="document_page" if page_number is not None else "document_text",
                    document_id=source.document_id,
                    page_number=page_number,
                    paragraph=_paragraph_for_quote(source, needle, page_text),
                    match_method="exact_text",
                    # Без document_id цитату нельзя проверить по источнику:
                    # она не должна засчитываться как подтверждение.
                    provenance_complete=source.document_id is not None,
                ),
            )
        )
    return refs


def _documents_with_date_value(
    value: tuple[int, int, int], documents: Mapping[str, DocumentSource]
) -> list[tuple[str, EvidenceReference]]:
    """Документы, где есть дата с тем же значением, но записанная иначе."""
    refs: list[tuple[str, EvidenceReference]] = []
    for name, source in documents.items():
        for mention in _date_mentions(source.text):
            if mention.value != value:
                continue
            page_number = _page_for_quote(source, mention.raw)
            page_text = _page_text(source, page_number)
            refs.append(
                (
                    name,
                    EvidenceReference(
                        document=source.filename,
                        quote=mention.raw,
                        exact=True,
                        source=(
                            "document_page"
                            if page_number is not None
                            else "document_text"
                        ),
                        document_id=source.document_id,
                        page_number=page_number,
                        paragraph=_paragraph_for_quote(source, mention.raw, page_text),
                        match_method="normalized_date",
                        provenance_complete=source.document_id is not None,
                    ),
                )
            )
            # Как и при точном поиске, один документ даёт одну ссылку.
            break
    return refs


def _quote_around(text: str, needle: str, width: int = 120) -> str:
    index = (text or "").find(needle)
    if index < 0:
        return ""
    return text[max(0, index - width): index + len(needle) + width].strip()


def build_claims(
    text: str,
    documents: DocumentInput,
    *,
    section: str = "",
) -> list[Claim]:
    """Проверить каждое утверждение по материалам дела.

    Правило: утверждение считается подтверждённым, только если его
    число или дата встречается в конкретном документе, и этот документ
    сохраняется как свидетельство. Дополнительно цитата должна нести
    `document_id`: без него проверить источник невозможно, и такое
    утверждение получает `INSUFFICIENT_EVIDENCE`, а не «подтверждено».
    """
    sources = _as_sources(documents)
    claims: list[Claim] = []

    for index, fragment in enumerate(split_claims(text), start=1):
        amounts = amounts_by_purpose(fragment)
        date_mentions = _date_mentions(fragment)
        dates = [mention.value for mention in date_mentions]

        evidence: list[EvidenceReference] = []
        missing: list[str] = []

        for _, value, raw in amounts:
            if value == value.to_integral():
                needle = str(value).rstrip("0").rstrip(".")
            else:
                needle = str(value)
            # Число в документе может быть записано с разрядами —
            # ищем и «80000», и «80 000».
            spaced = f"{int(value):,}".replace(",", " ")
            refs = _documents_with(spaced, sources) or _documents_with(
                str(int(value)), sources
            ) or _documents_with(needle, sources)
            if refs:
                evidence.extend(
                    ref.model_copy(
                        update={"quote": _quote_around(sources[name].text, ref.quote)}
                    )
                    for name, ref in refs
                )
            else:
                missing.append(raw)

        for mention in date_mentions:
            day, month, year = mention.value
            if _is_normative_date(mention, fragment):
                # Дата акта (Постановление Пленума, ФЗ, ред. от) к материалам
                # дела не относится: её проверяет корпус норм.
                continue
            as_dot = f"{day:02d}.{month:02d}.{year}"
            # Сначала точное совпадение — оно даёт страницу и исходную цитату.
            refs = _documents_with(as_dot, sources)
            if not refs:
                # Затем дата в другой записи: «12 июля 2025 года» и т.п.
                refs = _documents_with_date_value((day, month, year), sources)
            if refs:
                evidence.extend(ref for _, ref in refs)
            else:
                missing.append(as_dot)

        provenanced = [ref for ref in evidence if ref.provenance_complete]
        unprovenanced = [ref for ref in evidence if not ref.provenance_complete]

        review_reasons: list[str] = []
        if missing:
            review_reasons.append("нет в материалах: " + ", ".join(sorted(set(missing))))
        if unprovenanced:
            review_reasons.append(
                "цитата без document_id: "
                + ", ".join(sorted({ref.document for ref in unprovenanced}))
            )

        if missing or (evidence and not provenanced):
            # Цитата без document_id источником не является: её нельзя
            # проверить, значит утверждение не подтверждено.
            status = ClaimStatus.INSUFFICIENT_EVIDENCE
        elif provenanced:
            status = ClaimStatus.SUPPORTED
        else:
            # Утверждение без чисел и дат правилами не проверяется:
            # это не «подтверждено», а «не проверялось этим валидатором».
            status = ClaimStatus.NOT_APPLICABLE

        claim_type = ClaimType.FACT
        if amounts:
            claim_type = ClaimType.AMOUNT
        elif dates:
            claim_type = ClaimType.DATE

        claims.append(
            Claim(
                claim_id=f"{section or 'draft'}-{index}",
                text=fragment,
                claim_type=claim_type,
                section=section,
                materiality="HIGH" if missing else "MEDIUM",
                evidence=evidence,
                support_status=status,
                review_required=bool(review_reasons),
                review_reason="; ".join(review_reasons),
            )
        )
    return claims


def summarize_claims(claims: Iterable[Claim]) -> dict[str, int]:
    """Короткая сводка по утверждениям для отчёта.

    Нужна интерфейсу, чтобы показать «сколько проверено, сколько требует
    внимания», не разбирая список на клиенте.
    """
    items = list(claims)
    return {
        "total": len(items),
        "supported": sum(
            1 for c in items if c.support_status is ClaimStatus.SUPPORTED
        ),
        "insufficient": sum(
            1 for c in items
            if c.support_status is ClaimStatus.INSUFFICIENT_EVIDENCE
        ),
        "not_applicable": sum(
            1 for c in items if c.support_status is ClaimStatus.NOT_APPLICABLE
        ),
        "review_required": sum(1 for c in items if c.review_required),
    }


def check_completeness(
    draft_text: str,
    requirement_amounts: Iterable[Decimal],
    *,
    section: str = "completeness",
) -> list[Claim]:
    """Требования, которые не попали в проект (Тест K ТЗ).

    Проверяется только наличие суммы требования в тексте. Если сумма
    есть, это ещё не значит, что требование рассмотрено по существу —
    такая неопределённость остаётся и показывается судье.
    """
    text = draft_text or ""
    claims: list[Claim] = []
    for index, value in enumerate(requirement_amounts, start=1):
        spaced = f"{int(value):,}".replace(",", " ")
        compact = str(int(value))
        present = spaced in text or compact in text
        if present:
            continue
        claims.append(
            Claim(
                claim_id=f"{section}-{index}",
                text=f"требование на сумму {spaced} руб.",
                claim_type=ClaimType.AMOUNT,
                section=section,
                materiality="CRITICAL",
                support_status=ClaimStatus.INSUFFICIENT_EVIDENCE,
                review_required=True,
                review_reason=(
                    "требование из материалов не отражено в проекте — "
                    "проверить полноту"
                ),
            )
        )
    return claims
