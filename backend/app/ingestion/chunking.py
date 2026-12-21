"""Чанкинг с сохранением provenance (Фаза 5, п.12, п.14).

Требование ТЗ: «не использовать одинаковый chunk для всех документов
без учёта структуры». Поэтому чанкер:

* режет по абзацам, а не по символам;
* не разрывает абзац, если он влезает;
* сохраняет заголовок раздела у каждого фрагмента — без него
  фрагмент из «претензионной части» теряет контекст и становится
  бессмысленным при цитировании;
* для каждого фрагмента запоминает документ, страницу, абзац и
  границы символов.

Provenance — не украшение: без него Verification Engine не может
отличить утверждение с источником от выдумки, а интерфейс не может
показать «источник утверждения».
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass

from app.config import Settings, get_settings
from app.ingestion.extract import Page

logger = logging.getLogger(__name__)

# Заголовок Markdown: от одной до шести решёток в начале строки.
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")

# Нумерованный пункт: «1.», «1.1.», «а)», «1)».
_NUMBERED_RE = re.compile(r"^(\d+(?:\.\d+)*[.)]?|[а-яА-Я]\))\s+")


@dataclass
class Chunk:
    """Фрагмент документа с полным provenance."""

    index: int
    text: str
    document_id: str
    page: int | None
    paragraph: int | None
    character_start: int
    character_end: int
    # Заголовок раздела, к которому относится фрагмент.
    section: str = ""
    # Поисковый якорь: однозначно идентифицирует фрагмент в интерфейсе.
    anchor: str = ""

    @property
    def chunk_id(self) -> str:
        return self.anchor

    @property
    def length(self) -> int:
        return len(self.text)

    def citation(self) -> str:
        """Человекочитаемая ссылка для интерфейса (п.36)."""
        parts: list[str] = []
        if self.page is not None:
            parts.append(f"с. {self.page}")
        if self.section:
            parts.append(self.section)
        return ", ".join(parts) if parts else "фрагмент"


@dataclass
class _Block:
    """Логический блок текста до нарезки."""

    text: str
    page: int | None
    paragraph: int
    char_start: int
    char_end: int
    section: str

    @property
    def length(self) -> int:
        """Длина блока в символах."""
        return len(self.text)


def split_pages(text: str, pages: list[Page]) -> list[tuple[str, int | None]]:
    """Разделить текст по страницам с учётом их смещений.

    Возвращает пары (текст страницы, номер страницы). Если смещения
    недоступны, весь текст считается одной страницей — лучше, чем
    потерять текст.
    """
    if not pages:
        return [(text, None)]

    if len(pages) == 1:
        return [(text, pages[0].number)]

    result: list[tuple[str, int | None]] = []
    for page in pages:
        if page.is_empty:
            continue
        result.append((page.text, page.number))

    if not result:
        return [(text, None)]
    return result


def build_blocks(text: str, pages: list[Page]) -> list[_Block]:
    """Разбить текст на блоки по абзацам, помня страницы и заголовки.

    Границы символов считаются по полному тексту документа — именно
    на них ссылается интерфейс при показе источника.
    """
    blocks: list[_Block] = []

    # Положение каждой страницы в полном тексте.
    page_spans: list[tuple[int, int, int]] = []  # (start, end, page_number)
    cursor = 0
    if pages:
        for page in pages:
            if page.is_empty:
                continue
            start = text.find(page.text[:80], cursor) if page.text else -1
            if start == -1:
                start = cursor
            end = start + len(page.text)
            page_spans.append((start, end, page.number))
            cursor = end

    def page_for(position: int) -> int | None:
        for start, end, number in page_spans:
            if start <= position < end:
                return number
        return page_spans[-1][2] if page_spans else None

    current_section = ""
    paragraph_number = 0
    position = 0

    for raw_block in text.split("\n\n"):
        block_start = text.find(raw_block[:60], position) if raw_block else -1
        if block_start == -1:
            block_start = position
        block_end = block_start + len(raw_block)
        position = block_end + 2  # разделитель "\n\n"

        stripped = raw_block.strip()
        if not stripped:
            continue

        # Заголовок обновляет текущий раздел, но сам в чанк не идёт:
        # его содержание переходит в следующие фрагменты.
        heading = _HEADING_RE.match(stripped)
        if heading:
            current_section = heading.group(2).strip()
            paragraph_number += 1
            continue

        paragraph_number += 1
        blocks.append(
            _Block(
                text=stripped,
                page=page_for(block_start),
                paragraph=paragraph_number,
                char_start=block_start,
                char_end=block_end,
                section=current_section,
            )
        )

    return blocks


def chunk_text(
    text: str,
    *,
    document_id: str,
    pages: list[Page] | None = None,
    settings: Settings | None = None,
) -> list[Chunk]:
    """Разбить документ на фрагменты с перекрытием.

    Параметры из `.env`: CHUNK_SIZE, CHUNK_OVERLAP.

    Гарантии:
    * абзац короче CHUNK_SIZE не разрывается, если есть место;
    * абзац длиннее CHUNK_SIZE режется по предложениям, и только при
      неудаче — жёстко по символам;
    * заголовок раздела добавляется к тексту фрагмента, но не входит
      в расчёт размера содержимого;
    * перекрытие переносит конец предыдущего фрагмента в начало
      следующего, чтобы утверждение на границе не потерялось.
    """
    cfg = settings or get_settings()
    page_list = pages or []
    blocks = build_blocks(text, page_list)

    if not blocks:
        return []

    limit = cfg.chunk_size
    overlap = min(cfg.chunk_overlap, max(0, limit - 100))

    chunks: list[Chunk] = []
    buffer: list[_Block] = []
    buffer_len = 0

    def flush() -> None:
        """Собрать фрагмент из накопленных блоков."""
        nonlocal buffer, buffer_len
        if not buffer:
            return

        section = buffer[0].section

        # Текст фрагмента берётся срезом исходного текста, а не склейкой
        # абзацев: только тогда смещения указывают на настоящий текст, и
        # цитату можно проверить через text[start:end]. Склейка "\n\n".join
        # теряла исходные разделители и сдвигала границы.
        body = text[buffer[0].char_start : buffer[-1].char_end]

        # Заголовок добавляется для контекста, но вычитается из лимита
        # содержимого: иначе раздел с длинным названием съел бы
        # существенную часть фрагмента.
        header = f"{section}\n\n" if section else ""
        full_text = header + body

        first = buffer[0]
        last = buffer[-1]

        index = len(chunks)
        anchor = f"{document_id}:{index}"

        chunks.append(
            Chunk(
                index=index,
                text=full_text,
                document_id=document_id,
                page=first.page,
                paragraph=first.paragraph,
                character_start=first.char_start,
                character_end=last.char_end,
                section=section,
                anchor=anchor,
            )
        )
        buffer = []
        buffer_len = 0

    for block in blocks:
        # Абзац длиннее лимита режется самостоятельно.
        if block.length > limit:
            flush()
            for piece in _split_long_block(block, limit, overlap, cfg):
                buffer.append(piece)
                flush()
            continue

        if buffer_len + block.length > limit and buffer:
            flush()

        buffer.append(block)
        buffer_len += block.length

        # Перекрытие: подтягиваем конец предыдущих блоков в следующий
        # фрагмент, чтобы утверждение на границе не потерялось.
        if buffer_len >= limit - overlap and buffer_len >= limit // 2:
            tail = _overlap_blocks(buffer, overlap)
            if tail and len(buffer) > len(tail):
                keep = buffer[: len(buffer) - len(tail)]
                buffer = keep + tail
                buffer_len = sum(b.length for b in buffer)

    flush()
    return chunks


def _overlap_blocks(blocks: list[_Block], overlap: int) -> list[_Block]:
    """Взять хвост блоков общей длиной около overlap."""
    if overlap <= 0 or not blocks:
        return []

    tail: list[_Block] = []
    total = 0
    for block in reversed(blocks):
        tail.insert(0, block)
        total += block.length
        if total >= overlap:
            break
    return tail if len(tail) < len(blocks) else []


def _split_long_block(
    block: _Block, limit: int, overlap: int, cfg: Settings
) -> list[_Block]:
    """Разрезать слишком длинный абзац, сохраняя точные смещения.

    Границы фрагмента вычисляются по исходному тексту блока и берутся
    срезом. Склейка строк через ``" ".join`` меняла разделители, и
    ``text[start:end]`` переставал совпадать с текстом фрагмента —
    цитату нельзя было проверить смещением.
    """
    text = block.text
    pieces: list[_Block] = []

    def emit(start: int, end: int) -> None:
        body = text[start:end]
        if not body.strip():
            return
        pieces.append(
            _Block(
                text=body,
                page=block.page,
                paragraph=block.paragraph,
                char_start=block.char_start + start,
                char_end=block.char_start + end,
                section=block.section,
            )
        )

    current_start: int | None = None
    current_end = 0
    previous: tuple[int, int] | None = None

    def flush_current() -> None:
        nonlocal current_start
        if current_start is not None:
            emit(current_start, current_end)
            current_start = None

    for sentence_start, sentence_end in _sentence_spans(text):
        sentence_len = sentence_end - sentence_start

        if sentence_len > limit:
            flush_current()
            _emit_hard_slices(text, sentence_start, sentence_end, limit, overlap, emit)
            previous = (sentence_start, sentence_end)
            continue

        if current_start is not None and sentence_end - current_start > limit:
            emit(current_start, current_end)
            current_start = None
            # Перекрытие: последнее предложение переходит в следующий
            # фрагмент, чтобы связь между частями не терялась.
            if previous is not None and previous[1] - previous[0] < overlap:
                current_start, current_end = previous

        if current_start is None:
            current_start = sentence_start
        current_end = sentence_end
        previous = (sentence_start, sentence_end)

    flush_current()
    return pieces


def _emit_hard_slices(
    text: str,
    start: int,
    end: int,
    limit: int,
    overlap: int,
    emit: Callable[[int, int], None],
) -> None:
    """Жёстко разрезать длинное предложение по границам слов.

    Слова переносятся парами (start, end), поэтому фрагмент — срез
    исходного текста, а не результат обратной склейки.
    """
    buffer: list[tuple[int, int]] = []
    for word in _word_spans(text, start, end):
        if buffer and word[1] - buffer[0][0] > limit:
            emit(buffer[0][0], buffer[-1][1])
            tail = buffer[-5:]
            buffer = []
            for candidate in tail:
                if candidate[1] - tail[0][0] <= overlap:
                    buffer.append(candidate)
                else:
                    break
        buffer.append(word)
    if buffer:
        emit(buffer[0][0], buffer[-1][1])


_SENTENCE_END_RE = re.compile(r"(?<=[.!?…])\s+(?=[А-ЯЁA-Z«\"(])")


def _split_sentences(text: str) -> list[str]:
    """Разбить на предложения.

    Разбиение по точке/восклицанию с последующей заглавной — эвристика
    для русских текстов, где «т. д.», «ст. 309» и инициалы дают ложные
    границы. Ошибка здесь безвредна: получаются чуть более длинные
    фрагменты, а не потерянный текст.
    """
    return [text[start:end] for start, end in _sentence_spans(text)]


def _sentence_spans(text: str) -> list[tuple[int, int]]:
    """Границы предложений в исходном тексте (без обрезки пробелов снаружи).

    Нужны именно смещения, а не строки: фрагмент собирается срезом
    исходного текста, и любые пробелы по краям должны остаться на месте.
    """
    spans: list[tuple[int, int]] = []
    cursor = 0
    for part in _SENTENCE_END_RE.split(text):
        if not part.strip():
            continue
        found = text.find(part, cursor)
        if found == -1:
            continue
        leading = len(part) - len(part.lstrip())
        trailing = len(part) - len(part.rstrip())
        start = found + leading
        end = found + len(part) - trailing
        if end > start:
            spans.append((start, end))
            cursor = end
    return spans


def _word_spans(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Границы слов через пробел внутри отрезка [start, end)."""
    spans: list[tuple[int, int]] = []
    position = start
    while position < end:
        if text[position] == " ":
            position += 1
            continue
        next_space = text.find(" ", position, end)
        if next_space == -1:
            next_space = end
        spans.append((position, next_space))
        position = next_space
    return spans
