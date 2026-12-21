"""Локальный PageIndex: дерево, цитаты и ограничение шагов."""

from __future__ import annotations

import asyncio

from app.llm.mock import MockLLMProvider
from app.pageindex.index import build_tree
from app.pageindex.models import Document
from app.pageindex.search import search, search_sync

TEXT = """
Уголовный кодекс Российской Федерации

Статья 105. Убийство
1. Убийство, то есть умышленное причинение смерти другому человеку, наказывается.

Статья 106. Убийство матерью новорожденного ребенка
Убийство матерью новорожденного ребенка наказывается лишением свободы.

Статья 158. Кража
Кража, то есть тайное хищение чужого имущества, наказывается штрафом.
"""


def _documents() -> list[Document]:
    return [
        Document(document_id="uk", name="УК РФ", text=TEXT),
        Document(
            document_id="practice",
            name="Решение",
            text=(
                "Именем Российской Федерации\n"
                "УСТАНОВИЛ: гражданин <ФИО1> заявлено требование.\n"
                "РЕШИЛ: отказать в удовлетворении требования."
            ),
        ),
    ]


class TestTree:
    def test_headings_become_nodes(self) -> None:
        root, nodes = build_tree(_documents()[0])
        assert len(root.children) == 3
        assert any("Убийство" in nodes[item].title for item in root.children)

    def test_locator_is_precise(self) -> None:
        _root, nodes = build_tree(_documents()[0])
        assert all(node.locator.startswith("line:") for node in nodes.values() if node.locator != "root")

    def test_fallback_blocks(self) -> None:
        document = Document(document_id="plain", name="Текст", text="Первый абзац.\n\nВторой абзац.")
        root, nodes = build_tree(document)
        assert len(root.children) == 1
        assert nodes[root.children[0]].locator.startswith("block:")


class TestSearch:
    def test_sync_search_finds_article(self) -> None:
        hits, steps = search_sync("кража чужого имущества", _documents(), top_k=3)
        assert hits
        assert any("158" in hit.title for hit in hits)
        assert all(hit.quote in TEXT for hit in hits)
        assert steps[0].source == "lexical"

    def test_quote_is_verbatim(self) -> None:
        hits, _steps = search_sync("убийство матерью", _documents(), top_k=1)
        assert hits[0].quote in TEXT

    def test_mock_provider_does_not_change_result(self) -> None:
        async def run() -> tuple[list[object], list[object]]:
            return await search(
                "кража", _documents(), provider=MockLLMProvider(), top_k=2
            )

        hits, steps = asyncio.run(run())
        assert len(hits) <= 2
        assert all(step.source == "lexical" for step in steps)

    def test_step_limit(self) -> None:
        try:
            asyncio.run(search("кража", _documents(), max_steps=0))
        except ValueError:
            pass
        else:
            raise AssertionError("ожидался отказ при нулевом лимите шагов")
