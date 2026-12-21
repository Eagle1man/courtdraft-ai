"""Построение иерархического дерева документа.

Дерево заменяет векторный индекс: узел — это раздел, статья или абзац с
точным ``locator``. Поиск идёт по дереву, а цитата берётся дословно из
узла, без пересказа моделью.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from .models import Document, TreeNode, node_id

#: Заголовки, которые реально встречаются в наших текстах: статьи кодекса,
#: части/главы и вводные части судебных актов. Случайные строки вроде
#: «статья 105» внутри текста не подходят — ищем только с начала строки.
_HEADING = re.compile(
    r"(?m)^\s*(?:"
    r"Статья\s+\d+(?:\.\d+)*\s*\.\s*[^\n]+"
    r"|(?:Раздел|Глава|Часть)\s+[^\n]+"
    r"|Именем\s+Российской\s+Федерации"
    r"|УСТАНОВИЛ|РЕШИЛ|ПРИГОВОР|ПОСТАНОВЛЕНИЕ"
    r")\s*$",
    re.IGNORECASE,
)
_WS = re.compile(r"[ \t]+")
_BLANKS = re.compile(r"\n{3,}")


def _clean(text: str) -> str:
    cleaned = text.replace("\u00a0", " ").replace("\u200b", "")
    cleaned = _WS.sub(" ", cleaned)
    cleaned = _BLANKS.sub("\n\n", cleaned)
    return cleaned.strip()


def _blocks(text: str) -> list[tuple[str, str]]:
    """Разбить текст на блоки с локтором, если заголовков нет."""
    result: list[tuple[str, str]] = []
    current: list[str] = []
    length = 0
    index = 0
    for paragraph in text.split("\n"):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if current and length + len(paragraph) > 1200:
            index += 1
            result.append((f"block:{index}", "\n".join(current)))
            current = []
            length = 0
        current.append(paragraph)
        length += len(paragraph) + 1
    if current:
        index += 1
        result.append((f"block:{index}", "\n".join(current)))
    return result


def build_tree(document: Document) -> tuple[TreeNode, dict[str, TreeNode]]:
    """Вернуть корень и все узлы документа."""
    text = _clean(document.text)
    if not text:
        raise ValueError(f"пустой документ: {document.document_id}")

    nodes: dict[str, TreeNode] = {}
    children: list[str] = []
    matches = list(_HEADING.finditer(text))

    if matches:
        for position, match in enumerate(matches):
            start = match.end()
            end = matches[position + 1].start() if position + 1 < len(matches) else len(text)
            body = text[start:end].strip()
            if not body:
                continue
            line = text[: match.start()].count("\n") + 1
            title = match.group(0).strip()
            locator = f"line:{line}"
            identifier = node_id(document.document_id, locator, title)
            nodes[identifier] = TreeNode(
                node_id=identifier,
                document_id=document.document_id,
                title=title,
                locator=locator,
                text=body,
            )
            children.append(identifier)
    else:
        for locator, body in _blocks(text):
            identifier = node_id(document.document_id, locator, body[:40])
            nodes[identifier] = TreeNode(
                node_id=identifier,
                document_id=document.document_id,
                title=f"Абзац {locator}",
                locator=locator,
                text=body,
            )
            children.append(identifier)

    if not children:
        # Заголовки нашлись, но после каждого оказался пустой текст —
        # это не основание выбрасывать документ. Падаем к поблочному разбору.
        for locator, body in _blocks(text):
            identifier = node_id(document.document_id, locator, body[:40])
            nodes[identifier] = TreeNode(
                node_id=identifier,
                document_id=document.document_id,
                title=f"Абзац {locator}",
                locator=locator,
                text=body,
            )
            children.append(identifier)

    if not children:
        raise ValueError(f"не удалось разбить документ: {document.document_id}")

    root_key = node_id(document.document_id, "root", document.name)
    root = TreeNode(
        node_id=root_key,
        document_id=document.document_id,
        title=document.name or document.document_id,
        locator="root",
        text="",
        children=tuple(children),
    )
    nodes[root_key] = root
    return root, nodes


def build_index(documents: Sequence[Document]) -> dict[str, tuple[TreeNode, dict[str, TreeNode]]]:
    """Построить дерево для каждого документа."""
    result: dict[str, tuple[TreeNode, dict[str, TreeNode]]] = {}
    for document in documents:
        result[document.document_id] = build_tree(document)
    return result
