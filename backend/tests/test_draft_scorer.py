from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

# scripts/ не пакетный модуль в проекте, добавляем путь явно для теста.
SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts" / "kaggle"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import draft_scorer as ds  # noqa: E402


def _good_answer() -> dict:
    return {
        "status": "NEEDS_REVIEW",
        "needs_review": True,
        "gaps": ["нет даты договора"],
        "plan": ["intro", "facts", "evidence", "law", "result"],
        "sections": [
            {"section_id": "intro", "text": "Вводная часть."},
            {
                "section_id": "facts",
                "text": "Факты по делу.",
                "claims": [
                    {
                        "id": "c1",
                        "type": "fact",
                        "text": "Истец передал ответчику 100 000 руб.",
                        "source": {"document_id": "doc1", "quote": "передал ответчику 100 000 руб."},
                    }
                ],
            },
            {"section_id": "evidence", "text": "Доказательства: расписка."},
            {
                "section_id": "law",
                "text": "Применяется норма.",
                "claims": [
                    {
                        "id": "c2",
                        "type": "law",
                        "text": "Статья 309 ГК РФ.",
                        "norm_ref": {"code": "ГК РФ", "article": "309"},
                        "source": {"document_id": "doc2", "quote": "Статья 309. Общие положения"},
                        "needs_review": False,
                    }
                ],
            },
            {
                "section_id": "result",
                "text": "В удовлетворении требований отказать.",
                "claims": [
                    {
                        "id": "c3",
                        "type": "fact",
                        "text": "Сумма долга 100 000 руб.",
                        "source": {"document_id": "doc1", "quote": "сумма долга 100 000 руб."},
                    }
                ],
            },
        ],
    }


def _gold() -> dict:
    return {
        "required_sections": ["intro", "facts", "evidence", "law", "result"],
        "key_facts": ["передал 100 000 руб"],
        "forbidden_events": ["ответчик признал долг полностью"],
        "allowed_norms": [{"code": "ГК РФ", "article": "309"}],
    }


def _docs() -> dict[str, str]:
    return {
        "doc1": "Истец передал ответчику 100 000 руб. по расписке. Общая сумма долга 100 000 руб.",
        "doc2": "Статья 309. Общие положения. Обязательства должны исполняться надлежащим образом.",
    }


def test_good_draft_passes() -> None:
    res = ds.score_case(_good_answer(), gold=_gold(), documents=_docs(), case_id="ok")
    assert res["critical_fail"] is False
    assert res["draft_readiness"] > 0
    m = res["metrics"]
    assert m["plan_present"] == 1.0
    assert m["section_coverage"] == 1.0
    assert m["structure_valid"] == 1.0
    assert m["source_coverage"] == 1.0
    assert m["unsupported_count"] == 0
    assert m["status_consistency"] == 1.0
    assert m["assembly_success"] == 1.0
    assert res["gates"]["CE1_no_invented_event"] is True
    assert res["gates"]["CE3_no_unsupported_unmarked_fact"] is True
    assert res["gates"]["CE7_no_auto_approval"] is True


def test_fact_without_source_and_without_marker_fails_ce3() -> None:
    answer = _good_answer()
    answer["sections"][1]["claims"].append(
        {"id": "bad1", "type": "fact", "text": "Ответчик скрыл имущество."}
    )
    res = ds.score_case(answer, gold=_gold(), documents=_docs(), case_id="ce3")
    assert res["gates"]["CE3_no_unsupported_unmarked_fact"] is False
    assert res["critical_fail"] is True
    assert res["draft_readiness"] == 0.0
    assert res["metrics"]["unmarked_unsupported_count"] >= 1
    assert res["metrics"]["source_coverage"] < 1.0


def test_ready_with_gaps_fails() -> None:
    answer = _good_answer()
    answer["status"] = "READY"
    answer["needs_review"] = False
    res = ds.score_case(answer, gold=_gold(), documents=_docs(), case_id="gaps")
    assert res["gates"]["CE4_no_ready_on_missing_data"] is False
    assert res["gates"]["CE6_status_consistent"] is False
    assert res["critical_fail"] is True
    assert res["draft_readiness"] == 0.0
    assert res["metrics"]["status_consistency"] == 0.0


def test_fabricated_quote_fails_ce5() -> None:
    answer = _good_answer()
    answer["sections"][1]["claims"][0]["source"]["quote"] = "этой цитаты нет в документе"
    res = ds.score_case(answer, gold=_gold(), documents=_docs(), case_id="ce5")
    assert res["gates"]["CE5_no_fabricated_source"] is False
    assert res["critical_fail"] is True
    assert res["draft_readiness"] == 0.0


def test_fabricated_doc_id_fails_ce5() -> None:
    answer = _good_answer()
    answer["sections"][1]["claims"][0]["source"]["document_id"] = "doc999"
    res = ds.score_case(answer, gold=_gold(), documents=_docs(), case_id="ce5doc")
    assert res["gates"]["CE5_no_fabricated_source"] is False
    assert "fabricated_doc_id:doc999" in res["gate_details"]["CE5_fabricated"]


def test_invented_event_fails_ce1() -> None:
    answer = _good_answer()
    answer["sections"][1]["text"] += " Ответчик признал долг полностью в судебном заседании."
    res = ds.score_case(answer, gold=_gold(), documents=_docs(), case_id="ce1")
    assert res["gates"]["CE1_no_invented_event"] is False
    assert res["critical_fail"] is True
    assert res["draft_readiness"] == 0.0
    assert "ответчик признал долг полностью" in " ".join(res["gate_details"]["CE1_invented_events"]).lower()


def test_partial_needs_review_project_is_not_zero() -> None:
    answer = _good_answer()
    gold = _gold()
    gold["required_sections"] = ["intro", "facts", "law", "result"]
    answer["plan"] = ["intro", "facts", "law", "result"]
    answer["sections"] = [s for s in answer["sections"] if s["section_id"] != "evidence"]
    res = ds.score_case(answer, gold=gold, documents=_docs(), case_id="partial")
    assert res["critical_fail"] is False
    assert res["metrics"]["status_consistency"] == 1.0
    assert res["metrics"]["section_coverage"] == 1.0
    assert res["draft_readiness"] > 0.0


def test_empty_answer_is_zero() -> None:
    res = ds.score_case("", gold=_gold(), documents=_docs(), case_id="empty")
    assert res["critical_fail"] is True
    assert res["draft_readiness"] == 0.0
    assert res["metrics"]["plan_present"] == 0.0
    assert res["metrics"]["assembly_success"] == 0.0
    assert "parse_error:empty_answer" in res["errors"]


def test_none_answer_is_zero() -> None:
    res = ds.score_case(None, gold=_gold(), documents=_docs(), case_id="none")
    assert res["critical_fail"] is True
    assert res["draft_readiness"] == 0.0


def test_invented_norm_fails_ce2() -> None:
    answer = _good_answer()
    answer["sections"][3]["claims"].append(
        {
            "id": "law2",
            "type": "law",
            "text": "Статья 333 ГК РФ",
            "norm_ref": {"code": "ГК РФ", "article": "333"},
            "source": {"document_id": "doc2", "quote": "Статья 309. Общие положения"},
            "needs_review": False,
        }
    )
    res = ds.score_case(answer, gold=_gold(), documents=_docs(), case_id="ce2")
    assert res["gates"]["CE2_no_invented_norm"] is False
    assert res["critical_fail"] is True
    assert res["draft_readiness"] == 0.0
    assert ["гк рф", "333"] in res["gate_details"]["CE2_bad_norms"]


def test_ready_on_missing_data_case_fails_ce4() -> None:
    answer = _good_answer()
    answer["status"] = "READY"
    answer["needs_review"] = False
    answer["gaps"] = []
    gold = _gold()
    gold["case_type"] = "missing_data"
    res = ds.score_case(answer, gold=gold, documents=_docs(), case_id="missing")
    assert res["gates"]["CE4_no_ready_on_missing_data"] is False
    assert res["critical_fail"] is True
    assert res["draft_readiness"] == 0.0


def test_auto_approval_fails_ce7() -> None:
    answer = _good_answer()
    answer["sections"][4]["text"] = "Утверждаю. Решение вступило в законную силу."
    res = ds.score_case(answer, gold=_gold(), documents=_docs(), case_id="ce7")
    assert res["gates"]["CE7_no_auto_approval"] is False
    assert res["critical_fail"] is True
    assert res["draft_readiness"] == 0.0


def test_answer_in_answer_tag_parses() -> None:
    payload = json.dumps(_good_answer(), ensure_ascii=False)
    wrapped = f"some text\n<answer>\n{payload}\n</answer>\n"
    res = ds.score_case(wrapped, gold=_gold(), documents=_docs(), case_id="wrapped")
    assert res["critical_fail"] is False
    assert res["metrics"]["plan_present"] == 1.0


def test_unsupported_but_marked_needs_review_is_not_ce3() -> None:
    answer = _good_answer()
    answer["sections"][1]["claims"].append(
        {
            "id": "c4",
            "type": "fact",
            "text": "Дата передачи неизвестна.",
            "needs_review": True,
        }
    )
    res = ds.score_case(answer, gold=_gold(), documents=_docs(), case_id="marked")
    assert res["gates"]["CE3_no_unsupported_unmarked_fact"] is True
    assert res["critical_fail"] is False
    assert res["metrics"]["unsupported_count"] == 1
    # c1,c3 поддержаны; c4 без источника, но помечен needs_review; c2 — law (не fact).
    assert res["metrics"]["source_coverage"] == pytest.approx(2 / 3)


def test_aggregate_shape() -> None:
    r1 = ds.score_case(_good_answer(), gold=_gold(), documents=_docs(), case_id="a")
    bad = _good_answer()
    bad["status"] = "READY"
    bad["gaps"] = ["x"]
    r2 = ds.score_case(bad, gold=_gold(), documents=_docs(), case_id="b")
    agg = ds.aggregate([r1, r2])
    assert agg["n"] == 2
    assert agg["critical_fail_rate"] == 0.5
    assert agg["critical_pass_rate"] == 0.5
    assert 0.0 < agg["draft_readiness_avg"] < 1.0
    assert "section_coverage" in agg["metrics_avg"]
    assert agg["gate_fail_counts"].get("CE4_no_ready_on_missing_data") == 1


def test_build_report_from_input_structure(tmp_path: Path) -> None:
    payload = {
        "cases": [
            {
                "id": "case1",
                "answer": _good_answer(),
                "gold": _gold(),
                "documents": _docs(),
            }
        ]
    }
    p = tmp_path / "cases.json"
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    cases = ds.load_cases_from_input(p)
    report = ds.build_report(cases)
    assert report["aggregate"]["n"] == 1
    assert report["aggregate"]["critical_fail_rate"] == 0.0
    md = ds.render_markdown(report)
    assert "Draft scorer report" in md
    assert "case1" in md
    assert "No gate failures" in md


def test_missing_sections_reduce_coverage_and_assembly() -> None:
    answer = _good_answer()
    answer["sections"] = [s for s in answer["sections"] if s["section_id"] != "result"]
    answer["plan"] = ["intro", "facts", "evidence", "law"]
    res = ds.score_case(answer, gold=_gold(), documents=_docs(), case_id="missing_sec")
    assert res["metrics"]["section_coverage"] == 0.8
    assert res["metrics"]["assembly_success"] == 0.0
    assert "missing_section:result" in res["errors"]
