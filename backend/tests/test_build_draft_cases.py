"""Tests for deterministic draft-case builder (v15 eval expansion)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest


def _load_module():
    root = Path(__file__).resolve().parents[2]
    module_path = root / "scripts" / "kaggle" / "v15_eval" / "build_draft_cases.py"
    if not module_path.exists():
        pytest.skip(f"build_draft_cases.py отсутствует: {module_path}", allow_module_level=True)
    spec = importlib.util.spec_from_file_location("build_draft_cases_under_test", module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


b = _load_module()


def _case(
    case_id: str = "case-001",
    *,
    split: str = "eval",
    claim_text: str = "",
    protocol_text: str = "",
    extra_docs: list[dict] | None = None,
) -> dict:
    docs = [
        {"doc_id": f"{case_id}-00_case_info", "role": "case_info", "filename": "00_case_info.txt", "text": "Карточка дела."},
        {"doc_id": f"{case_id}-01_claim", "role": "claim", "filename": "01_claim.txt", "text": claim_text},
        {"doc_id": f"{case_id}-05_protocol", "role": "protocol", "filename": "05_protocol.txt", "text": protocol_text},
    ]
    if extra_docs:
        docs.extend(extra_docs)
    return {"case_id": case_id, "split": split, "docs": docs}


def _write_case(tmp_path: Path, case: dict) -> Path:
    path = tmp_path / f"{case['case_id']}.json"
    path.write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")
    return path


CLAIM_TEXT = (
    "ИСКОВОЕ ЗАЯВЛЕНИЕ ИСТЦА\n\n"
    "Истец обратился в суд. "
    "Просят взыскать с ответчика задолженность в размере 1000 руб. 50 коп., а также расходы. "
    "Иные сведения."
)
PROTOCOL_TEXT = (
    "ХОД СУДЕБНОГО ЗАСЕДАНИЯ\n\n"
    "Представитель истца явился. "
    "Просит отказ от исковых требований принять в отсутствие представителя истца. "
    "Суд удалился."
)


def test_extracts_claim_and_protocol_facts() -> None:
    case = _case(claim_text=CLAIM_TEXT, protocol_text=PROTOCOL_TEXT)
    facts = b.extract_facts(case)

    assert len(facts) == 2
    assert facts[0].rule == "claim_request"
    assert facts[0].doc_id == "case-001-01_claim"
    assert "Просят взыскать с ответчика задолженность" in facts[0].text
    assert facts[1].rule == "protocol_position"
    assert facts[1].doc_id == "case-001-05_protocol"
    assert "Просит отказ от исковых требований принять" in facts[1].text


def test_key_fact_is_exact_substring_with_offsets() -> None:
    case = _case(claim_text=CLAIM_TEXT, protocol_text=PROTOCOL_TEXT)
    facts = b.extract_facts(case)

    claim_doc = case["docs"][1]["text"]
    protocol_doc = case["docs"][2]["text"]
    assert facts[0].text in claim_doc
    assert claim_doc[facts[0].start : facts[0].end] == facts[0].text
    assert facts[1].text in protocol_doc
    assert protocol_doc[facts[1].start : facts[1].end] == facts[1].text


def test_less_than_two_facts_is_skipped(tmp_path: Path) -> None:
    case = _case(claim_text="Истец обратился в суд. Сведений нет.", protocol_text="Суд удалился.")
    _write_case(tmp_path, case)

    records, manifest = b.build_cases(cases_dir=tmp_path, existing_eval=None, splits={"eval"}, limit=None)

    assert records == []
    assert manifest["counts"] == {"total_files": 1, "built": 0, "skipped": 1, "errors": 0}
    assert manifest["items"][0]["status"] == "skipped"
    assert manifest["items"][0]["reason"] == "fewer_than_2_facts"
    assert manifest["items"][0]["facts_found"] == 0


def test_facts_not_leaked_into_messages(tmp_path: Path) -> None:
    case = _case(claim_text=CLAIM_TEXT, protocol_text=PROTOCOL_TEXT)
    _write_case(tmp_path, case)

    records, manifest = b.build_cases(cases_dir=tmp_path, existing_eval=None, splits={"eval"}, limit=None)

    assert manifest["counts"]["built"] == 1
    record = records[0]
    system = record["messages"][0]["content"]
    user = record["messages"][1]["content"]
    for fact in record["expected"]["key_facts"]:
        assert fact not in system
        assert fact not in user
    # sanity: prompt still mentions the case
    assert "case-001" in user


def test_existing_case_id_is_not_duplicated(tmp_path: Path) -> None:
    case = _case(claim_text=CLAIM_TEXT, protocol_text=PROTOCOL_TEXT)
    _write_case(tmp_path, case)
    existing = tmp_path / "eval.jsonl"
    existing.write_text(
        json.dumps({"id": "case-001-draft-01", "case_id": "case-001", "task": "draft"}) + "\n",
        encoding="utf-8",
    )

    records, manifest = b.build_cases(cases_dir=tmp_path, existing_eval=existing, splits={"eval"}, limit=None)

    assert records == []
    assert manifest["items"][0]["status"] == "skipped"
    assert manifest["items"][0]["reason"] == "case_id_already_in_existing_eval"


def test_deterministic_output(tmp_path: Path) -> None:
    case = _case(claim_text=CLAIM_TEXT, protocol_text=PROTOCOL_TEXT)
    _write_case(tmp_path, case)

    records1, manifest1 = b.build_cases(cases_dir=tmp_path, existing_eval=None, splits={"eval"}, limit=None)
    records2, manifest2 = b.build_cases(cases_dir=tmp_path, existing_eval=None, splits={"eval"}, limit=None)

    assert records1 == records2
    assert manifest1["items"] == manifest2["items"]
    assert manifest1["counts"] == manifest2["counts"]


def test_fail_closed_on_broken_json(tmp_path: Path) -> None:
    bad = tmp_path / "case-bad.json"
    bad.write_text("{not json", encoding="utf-8")

    records, manifest = b.build_cases(cases_dir=tmp_path, existing_eval=None, splits={"eval"}, limit=None)

    assert records == []
    assert manifest["status"] == "error"
    assert manifest["counts"]["errors"] == 1
    assert manifest["items"][0]["status"] == "error"
    assert "invalid JSON" in manifest["items"][0]["reason"]


def test_fail_closed_on_missing_docs_list(tmp_path: Path) -> None:
    path = tmp_path / "case-x.json"
    path.write_text(json.dumps({"case_id": "case-x", "split": "eval"}), encoding="utf-8")

    records, manifest = b.build_cases(cases_dir=tmp_path, existing_eval=None, splits={"eval"}, limit=None)

    assert records == []
    assert manifest["status"] == "error"
    assert "has no docs list" in manifest["items"][0]["reason"]


def test_claim_marker_case_insensitive_and_position_markers() -> None:
    case = _case(
        claim_text="Истец заявил. в котором просит взыскать с ответчика 500 руб. Конец.",
        protocol_text=(
            "Заседание. Представитель просила прекратить производство. "
            "Просит принять отказ от иска в отсутствие стороны. "
            "Суд удалился в совещательную комнату. Конец."
        ),
    )
    facts = b.extract_facts(case)
    texts = [f.text for f in facts]

    assert any("просит взыскать с ответчика 500 руб." in t for t in texts)
    # Форма «просила» — тоже позиция стороны: правило не требует точного «просит».
    assert any("просила прекратить" in t for t in texts)
    assert any("Просит принять отказ от иска" in t for t in texts)
    # Нейтральная процессуальная фраза без маркера позиции не извлекается.
    assert not any("совещательную комнату" in t for t in texts)


def test_select_key_facts_takes_last_claim_and_priority_positions() -> None:
    facts = [
        b.Fact("Раннее требование.", "claim-1", 0, 5, "claim_request"),
        b.Fact("Итоговое требование истца.", "claim-1", 10, 15, "claim_request"),
        b.Fact("Просит принять отказ от иска.", "protocol-1", 0, 5, "protocol_position"),
        b.Fact("Ответчик не явился.", "protocol-1", 10, 15, "protocol_position"),
        b.Fact("Представитель поддержал требования.", "protocol-1", 20, 25, "protocol_position"),
    ]
    selected = b.select_key_facts(facts)
    texts = [fact.text for fact in selected]

    # Берётся последнее требование (обычно в конце иска) и не больше двух позиций.
    assert texts[0] == "Итоговое требование истца."
    assert len(selected) == 3
    assert "Просит принять отказ от иска." in texts
    assert "Представитель поддержал требования." not in texts


def test_no_split_inside_rub_abbreviation() -> None:
    # "руб. 50 коп." must not be split at "руб. "
    text = "Просят взыскать 1000 руб. 50 коп. Далее."
    case = _case(claim_text=text, protocol_text="Просит принять отказ от иска. Ок.")
    facts = b.extract_facts(case)
    claim_facts = [f for f in facts if f.rule == "claim_request"]
    assert len(claim_facts) == 1
    assert "1000 руб. 50 коп." in claim_facts[0].text
    assert claim_facts[0].text in case["docs"][1]["text"]


def test_build_record_includes_tool_messages_with_source_text() -> None:
    case = _case(claim_text=CLAIM_TEXT, protocol_text=PROTOCOL_TEXT)
    facts = b.extract_facts(case)
    docs = {doc["doc_id"]: doc for doc in case["docs"] if isinstance(doc, dict)}
    record = b.build_record(
        case, Path("case-001.json"), facts, existing_record_ids=set(), docs_by_id=docs
    )

    tool_messages = [m for m in record["messages"] if m.get("role") == "tool"]
    assert tool_messages
    joined = "\n".join(str(m["content"]) for m in tool_messages)
    # Материалы обязаны быть дословно: иначе инъекция в промпт ничего не даст.
    assert facts[0].text in joined
    assert all(fact.doc_id in joined for fact in facts)


def test_build_record_shape_and_id() -> None:
    case = _case(claim_text=CLAIM_TEXT, protocol_text=PROTOCOL_TEXT)
    facts = b.extract_facts(case)
    record = b.build_record(case, Path("case-001.json"), facts, existing_record_ids=set())

    assert record["id"] == "case-001-draft-01"
    assert record["case_id"] == "case-001"
    assert record["split"] == "eval"
    assert record["task"] == "draft"
    assert record["tools"] == b.TOOLS
    assert record["messages"][0]["role"] == "system"
    assert record["messages"][0]["content"] == b.SYSTEM_PROMPT
    assert record["messages"][1]["role"] == "user"
    assert "case-001" in record["messages"][1]["content"]
    assert record["expected"]["key_facts"] == [facts[0].text, facts[1].text]
    assert record["expected"]["gold_docs"] == [facts[0].doc_id, facts[1].doc_id]
    assert record["meta"]["adjudication"] == "pending_human"
    assert record["meta"]["extraction_rule"] == "deterministic_sentence_markers_v2"
    assert len(record["meta"]["source_spans"]) == 2
    assert record["meta"]["source_spans"][0]["doc_id"] == facts[0].doc_id


def test_limit_and_split_filter(tmp_path: Path) -> None:
    for i, split in enumerate(["val", "eval", "eval"], start=1):
        case = _case(case_id=f"case-00{i}", split=split, claim_text=CLAIM_TEXT, protocol_text=PROTOCOL_TEXT)
        _write_case(tmp_path, case)

    records, manifest = b.build_cases(cases_dir=tmp_path, existing_eval=None, splits={"eval"}, limit=1)

    assert len(records) == 1
    assert records[0]["case_id"] == "case-002"
    assert manifest["counts"]["built"] == 1
    reasons = {item["case_id"]: item["reason"] for item in manifest["items"]}
    # case-001 skipped by split filter, case-002 built, case-003 not processed due to limit
    assert reasons["case-001"] == "split_not_selected:val"
    assert "case-003" not in reasons


def test_duplicate_fact_text_not_duplicated() -> None:
    same = "Просят взыскать с ответчика 100 руб. 00 коп."
    case = _case(
        claim_text=f"Вступление. {same} Конец.",
        protocol_text=f"Начало. {same} Просит принять отказ от иска. Конец.",
    )
    facts = b.extract_facts(case)
    texts = [f.text for f in facts]
    assert texts.count(same) == 1
