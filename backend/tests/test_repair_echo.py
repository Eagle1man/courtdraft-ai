"""Ответ-эхо заменяется цитатой, а не остаётся в обучении."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "kaggle"))

from repair_echo_answers import repair_row  # noqa: E402

QUESTION = "Какова цена иска по исковому заявлению?"
QUOTE = "Цена иска: 89 122 (восемьдесят девять тысяч сто двадцать два) руб. 19 коп."
CASE_ID = "case-1"
DOC_ID = "case-1-01_claim"


def _row(answer: str, citations: list[dict] | None = None) -> dict:
    payload = {
        "answer": answer,
        "citations": citations if citations is not None else [
            {"doc_id": DOC_ID, "quote": QUOTE}
        ],
        "norms": [],
        "needs_review": False,
        "gaps": [],
    }
    return {
        "id": "case-1-amount-01",
        "case_id": CASE_ID,
        "task": "amount",
        "messages": [
            {"role": "system", "content": "system"},
            {"role": "user", "content": QUESTION},
            {"role": "assistant", "content": "<answer>" + json.dumps(payload, ensure_ascii=False) + "</answer>"},
        ],
    }


DOCUMENTS = {CASE_ID: {DOC_ID: "Исковое заявление. " + QUOTE + " Подпись."}}


def test_echo_answer_is_replaced_with_quote() -> None:
    row = _row(QUESTION)
    status, reason = repair_row(row, DOCUMENTS)
    assert status == "replaced"
    assert reason == ""
    answer = json.loads(row["messages"][-1]["content"][len("<answer>"):-len("</answer>")])
    assert answer["answer"] == QUOTE
    assert answer["citations"][0]["quote"] == QUOTE


def test_real_answer_is_kept() -> None:
    row = _row(QUOTE)
    assert repair_row(row, DOCUMENTS) == ("ok", "")


def test_echo_without_citation_is_dropped() -> None:
    row = _row(QUESTION, citations=[])
    assert repair_row(row, DOCUMENTS)[0] == "dropped"


def test_quote_not_in_document_is_error() -> None:
    row = _row(QUESTION, citations=[{"doc_id": DOC_ID, "quote": "другой текст"}])
    assert repair_row(row, DOCUMENTS)[0] == "invalid"
