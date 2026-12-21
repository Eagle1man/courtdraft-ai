from __future__ import annotations

import logging

from app.agents.draft_agent import _full_document_blocks
from app.agents.evidence_pack import EvidencePack
from app.llm.context_budget import estimate_tokens


def _pack(documents: dict[str, str]) -> EvidencePack:
    """Минимальный пакет с заданными документами."""
    return EvidencePack(documents=documents)


def _descriptive_pack(documents: dict[str, str]) -> EvidencePack:
    """Пакет, имена документов которого подходят под секцию descriptive."""
    return _pack(documents)


class TestFullDocumentBlocks:
    def test_single_short_document_included(self) -> None:
        pack = _descriptive_pack({"isk.pdf": "Короткий текст иска."})

        blocks, citations = _full_document_blocks(pack, section_key="descriptive")

        assert citations == ["isk.pdf"]
        assert len(blocks) == 1
        assert "Короткий текст иска." in blocks[0]
        assert blocks[0].startswith("[isk]")

    def test_long_document_truncated_with_marker(self) -> None:
        per_doc = 50
        long_text = "А" * 120
        pack = _descriptive_pack({"isk.pdf": long_text})

        blocks, citations = _full_document_blocks(
            pack,
            section_key="descriptive",
            budget=10_000,
            per_doc=per_doc,
        )

        assert citations == ["isk.pdf"]
        assert len(blocks) == 1
        block = blocks[0]
        # Текст документа идёт после заголовка "[isk]\n"
        _, chunk = block.split("\n", 1)
        assert chunk.endswith("…")
        assert len(chunk) <= per_doc + 2

    def test_budget_excludes_documents_and_respects_token_budget(self) -> None:
        # Два документа-кандидата; бюджет позволяет уместить только один.
        first = "иск заявление " + ("первый " * 40)
        second = "иск продолжение " + ("второй " * 40)
        pack = _descriptive_pack(
            {
                "isk_1.pdf": first,
                "isk_2.pdf": second,
            }
        )
        # per_doc не режет, чтобы проверять именно бюджет.
        per_doc = 10_000
        # Бюджет в символах: переводится как token_budget = budget // 3.
        # Один фрагмент ~ estimate_tokens(first) токенов, два — ~вдвое больше.
        one_doc_tokens = estimate_tokens(first.strip())
        budget = (one_doc_tokens + 2) * 3  # хватает на один, но не на два

        blocks, citations = _full_document_blocks(
            pack,
            section_key="descriptive",
            budget=budget,
            per_doc=per_doc,
        )

        assert len(citations) == 1
        assert len(blocks) == 1
        assert set(citations).issubset({"isk_1.pdf", "isk_2.pdf"})

        # Включённые не превышают токенный бюджет, как это делает функция.
        token_budget = max(1, budget // 3)
        included_total = 0
        for name in citations:
            chunk = pack.documents[name].strip()
            if len(chunk) > per_doc:
                chunk = chunk[:per_doc].rstrip() + " …"
            included_total += estimate_tokens(chunk)
        assert included_total <= token_budget

    def test_unrelated_documents_not_included(self) -> None:
        pack = _descriptive_pack(
            {
                "photo.jpg": "Это не относится к делу как иск.",
                "notes.txt": "Случайный файл без ключевых слов.",
                "isk.pdf": "Текст искового заявления.",
            }
        )

        blocks, citations = _full_document_blocks(pack, section_key="descriptive")

        assert citations == ["isk.pdf"]
        assert len(blocks) == 1
        assert all("photo.jpg" not in b for b in blocks)
        assert all("notes.txt" not in b for b in blocks)

    def test_empty_documents_returns_empty(self) -> None:
        pack = _pack({})

        blocks, citations = _full_document_blocks(pack, section_key="descriptive")

        assert blocks == []
        assert citations == []

    def test_empty_text_document_ignored(self) -> None:
        pack = _descriptive_pack(
            {
                "isk_empty.pdf": "",
                "isk_real.pdf": "Реальный текст иска.",
            }
        )

        blocks, citations = _full_document_blocks(pack, section_key="descriptive")

        assert citations == ["isk_real.pdf"]
        assert len(blocks) == 1
        assert "Реальный текст иска." in blocks[0]

    def test_order_matches_pack_documents_order(self) -> None:
        # dict сохраняет порядок вставки; функция должна его придерживаться.
        pack = _descriptive_pack(
            {
                "raschet_1.pdf": "Расчёт задолженности.",
                "isk_1.pdf": "Исковое заявление.",
                "dogovor_1.pdf": "Договор займа.",
            }
        )

        _, citations = _full_document_blocks(
            pack,
            section_key="descriptive",
            budget=100_000,
            per_doc=10_000,
        )

        assert citations == ["raschet_1.pdf", "isk_1.pdf", "dogovor_1.pdf"]

    def test_excluded_document_logs_info(self, caplog) -> None:
        first = "иск заявление " + ("первый " * 40)
        second = "иск продолжение " + ("второй " * 40)
        pack = _descriptive_pack({"isk_1.pdf": first, "isk_2.pdf": second})
        per_doc = 10_000
        one_doc_tokens = estimate_tokens(first.strip())
        budget = (one_doc_tokens + 2) * 3

        with caplog.at_level(logging.INFO, logger="app.agents.draft_agent"):
            blocks, citations = _full_document_blocks(
                pack,
                section_key="descriptive",
                budget=budget,
                per_doc=per_doc,
            )

        assert len(citations) == 1
        messages = [record.getMessage() for record in caplog.records]
        assert any("в бюджет не вошли документы" in msg for msg in messages)
        assert any("descriptive" in msg for msg in messages)
        # В логе должна быть причина исключения.
        assert any("не хватает бюджета" in msg for msg in messages)

    def test_small_budget_deterministic_across_repeated_calls(self) -> None:
        pack = _descriptive_pack(
            {
                "isk_1.pdf": "Иск о взыскании долга.",
                "isk_2.pdf": "Иск о взыскании процентов за пользование займом.",
                "isk_3.pdf": "Иск о взыскании судебных расходов по делу.",
            }
        )
        # Малый бюджет: влезает только первый документ, но не все три.
        # token_budget = budget // 3 = 10 токенов.
        budget = 30
        per_doc = 500

        first = _full_document_blocks(
            pack,
            section_key="descriptive",
            budget=budget,
            per_doc=per_doc,
        )
        second = _full_document_blocks(
            pack,
            section_key="descriptive",
            budget=budget,
            per_doc=per_doc,
        )

        assert first == second
        blocks, citations = first
        assert len(citations) >= 1
        assert len(citations) < 3
        assert len(blocks) == len(citations)
