"""Работа со смещениями текста и страницами для FAV.

Модуль знает только про текст, смещения и карту страниц. Он не читает файлы,
не обращается к БД и не принимает решений о линковке: это низкоуровневые
операции, на которые опираются хранилище и проверка цитат.
"""

from __future__ import annotations

from collections.abc import Sequence

from app.fav.schema import TextSpan


def page_for_offset(page_offsets: Sequence[tuple[int, int]], offset: int) -> int | None:
    """Вернуть индекс страницы, в которую попадает смещение.

    Диапазон страницы трактуется как полуинтервал ``[start, end)``: начало
    включается, конец — нет, поэтому смещение на границе страниц относится
    к следующей странице. При перекрывающихся диапазонах возвращается первый
    подходящий индекс в порядке карты.
    """
    for index, (start, end) in enumerate(page_offsets):
        if start <= offset < end:
            return index
    return None


def page_offsets_from_pages(pages: Sequence[str]) -> list[tuple[int, int]]:
    """Построить карту смещений по страницам без разделителей.

    Страницы склеиваются как есть: ``"".join(pages)``. Разделители намеренно
    не добавляются, потому что карта должна описывать уже готовый текст версии
    документа, а не придумывать свой формат склейки.
    """
    offsets: list[tuple[int, int]] = []
    cursor = 0
    for page_text in pages:
        start = cursor
        cursor += len(page_text)
        offsets.append((start, cursor))
    return offsets


def build_span(
    text: str,
    start: int,
    end: int,
    page_offsets: Sequence[tuple[int, int]] | None = None,
) -> TextSpan:
    """Создать ``TextSpan`` из границ в тексте.

    Цитата берётся ровно как ``text[start:end]``, чтобы инвариант TextSpan
    выполнялся по построению, а не после подгонки. Границы проверяются явно:
    silent-slicing в Python скрыл бы ошибку вызывающего кода.
    """
    if end <= start:
        msg = f"end ({end}) должен быть больше start ({start})"
        raise ValueError(msg)
    if start < 0 or end > len(text):
        msg = f"границы ({start}, {end}) вне текста длины {len(text)}"
        raise IndexError(msg)

    quote = text[start:end]
    page = page_for_offset(page_offsets, start) if page_offsets is not None else None
    return TextSpan(start=start, end=end, quote=quote, page=page)


def verify_span(text: str, span: TextSpan) -> bool:
    """Проверить, что span указывает на ту же цитату в тексте.

    Возвращает ``False`` на некорректных границах вместо исключения: проверка
    используется как предикат при валидации сохранённых/внешних данных.
    """
    if span.start < 0 or span.end > len(text) or span.end <= span.start:
        return False
    return text[span.start : span.end] == span.quote


def span_from_quote(text: str, quote: str, occurrence: int = 0) -> TextSpan:
    """Найти ``occurrence``-е вхождение цитаты и вернуть span.

    Страница не вычисляется: у функции нет карты страниц, а угадывать её
    нельзя. Для привязки к странице вызывающий код передаёт карту в
    ``build_span`` или использует ``page_for_offset``.
    """
    if occurrence < 0:
        msg = f"occurrence должен быть неотрицательным, получено {occurrence}"
        raise ValueError(msg)
    if quote == "":
        msg = "quote не может быть пустым"
        raise ValueError(msg)

    search_from = 0
    found = -1
    for _ in range(occurrence + 1):
        found = text.find(quote, search_from)
        if found == -1:
            msg = f"вхождение {occurrence} цитаты не найдено"
            raise ValueError(msg)
        search_from = found + 1

    start = found
    end = found + len(quote)
    return TextSpan(start=start, end=end, quote=quote, page=None)
