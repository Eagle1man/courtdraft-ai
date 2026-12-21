from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest


def _load_metrics_module():
    root = Path(__file__).resolve().parents[2]
    runtime_path = root / "scripts" / "kaggle" / "v15_eval" / "runtime" / "metrics_v15.py"
    artifact_path = root / "artifacts" / "eval_bundle" / "eval" / "metrics_v15.py"
    runtime_dir = runtime_path.parent
    if runtime_dir.exists():
        # Runtime — source of truth. При наличии runtime нельзя молча пропускать тест.
        if not runtime_path.exists():
            raise AssertionError(f"runtime существует, но metrics_v15.py отсутствует: {runtime_path}")
        module_path = runtime_path
    elif artifact_path.exists():
        module_path = artifact_path
    else:
        pytest.skip(
            f"eval-код недоступен (нет runtime и artifacts): {runtime_path}",
            allow_module_level=True,
        )
    eval_dir = str(module_path.parent)
    if eval_dir not in sys.path:
        sys.path.insert(0, eval_dir)
    spec = importlib.util.spec_from_file_location("metrics_v15_under_test", module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module

m = _load_metrics_module()


def test_empty_format_metrics_no_division_by_zero() -> None:
    result = m.compute_format_metrics([])
    assert result.total == 0
    assert result.wrapper_compliance_rate == 0.0
    assert result.json_parse_rate == 0.0
    assert result.schema_valid_rate == 0.0
    assert result.answer_json_rate == 0.0
    assert result.citation_presence_rate == 0.0
    assert result.citation_source_valid_rate == 0.0
    assert result.non_empty_draft_rate == 0.0


def test_empty_content_metrics_no_division_by_zero() -> None:
    result = m.compute_content_metrics([])
    assert result.fact_recall == 0.0
    assert result.draft_coverage == 0.0
    assert result.link_accuracy == 0.0
    assert result.citation_precision == 0.0
    assert result.hallucination_avg == 0.0
    assert result.refusal_on_negative == 0.0


def test_wrapper_compliance_rate() -> None:
    records = [
        {"raw": '<answer>{"answer":"ok"}</answer>', "answer_json": {"answer": "ok"}},
        {"raw": '{"answer":"no wrapper"}', "answer_json": {"answer": "no wrapper"}},
        {"raw": "plain text", "answer_json": None, "parse_status": "MISSING_WRAPPER"},
        {"raw": "<ANSWER> spaced </ANSWER>", "answer_json": {"answer": "spaced"}},
    ]
    result = m.compute_format_metrics(records)
    assert result.total == 4
    assert result.wrapper_compliance_rate == pytest.approx(0.5)


def test_json_parse_rate_and_answer_json_rate() -> None:
    records = [
        {"raw": "<answer>{}</answer>", "answer_json": {"answer": "a"}, "parse_status": "VALID"},
        {"raw": "<answer>{bad}</answer>", "answer_json": None, "parse_status": "INVALID_JSON"},
        {
            "raw": "<answer>{}</answer>",
            "answer_json": {"answer": "a"},
            "parse_status": "FORMAT_REPAIRED",
        },
        {"raw": "", "answer_json": None, "parse_status": "EMPTY_RESPONSE"},
    ]
    result = m.compute_format_metrics(records)
    assert result.answer_json_rate == pytest.approx(0.5)
    # Parsed JSON object exists or status indicates parsed/repairable JSON.
    assert result.json_parse_rate == pytest.approx(0.5)


def test_schema_fail_counted_separately_from_json_parse() -> None:
    records = [
        {
            "raw": "<answer>{\"x\":1}</answer>",
            "answer_json": {"x": 1},
            "parse_status": "INVALID_SCHEMA",
        },
        {
            "raw": "<answer>{\"answer\":\"ok\"}</answer>",
            "answer_json": {"answer": "ok"},
            "parse_status": "VALID",
        },
    ]
    result = m.compute_format_metrics(records)
    assert result.json_parse_rate == pytest.approx(1.0)
    assert result.answer_json_rate == pytest.approx(1.0)
    assert result.schema_valid_rate == pytest.approx(0.5)


def test_schema_validator_callback_is_used() -> None:
    records = [
        {"answer_json": {"answer": "ok"}, "parse_status": "VALID"},
        {"answer_json": {"answer": "bad"}, "parse_status": "VALID"},
    ]

    def validator(payload: dict) -> bool:
        return payload.get("answer") == "ok"

    result = m.compute_format_metrics(records, schema_validator=validator)
    assert result.schema_valid_rate == pytest.approx(0.5)


def test_citations_absent_and_invalid_sources() -> None:
    records = [
        {
            "raw": "<answer>{}</answer>",
            "answer_json": {"answer": "x", "citations": []},
            "parse_status": "VALID",
        },
        {
            "raw": "<answer>{}</answer>",
            "answer_json": {"answer": "x"},
            "parse_status": "VALID",
            "citations": [{"quote": "text but no doc"}],
        },
    ]
    result = m.compute_format_metrics(records)
    assert result.citation_presence_rate == pytest.approx(0.5)
    assert result.citation_source_valid_rate == pytest.approx(0.0)


def test_citation_source_valid_rate_mixed() -> None:
    records = [
        {
            "answer_json": {
                "answer": "x",
                "citations": [
                    {"doc_id": "d1", "quote": "q1"},
                    {"document_id": "d2", "quote": "q2"},
                    {"quote": "missing source"},
                    {"doc_id": "", "quote": "empty"},
                ],
            },
            "parse_status": "VALID",
        }
    ]
    result = m.compute_format_metrics(records)
    assert result.citation_presence_rate == pytest.approx(1.0)
    assert result.citation_source_valid_rate == pytest.approx(0.5)


def test_non_empty_draft_rate() -> None:
    records = [
        {"answer_json": {"answer": "Есть текст"}, "parse_status": "VALID"},
        {"answer_json": {"answer": "   "}, "parse_status": "VALID"},
        {"answer_text": "fallback text", "answer_json": None, "parse_status": "INVALID_JSON"},
        {"raw": "", "answer_json": None, "parse_status": "EMPTY_RESPONSE"},
    ]
    result = m.compute_format_metrics(records)
    assert result.non_empty_draft_rate == pytest.approx(0.5)

def test_content_metrics_on_mini_set() -> None:
    records = [
        {
            "id": "r1",
            "task": "qa",
            "answer_json": {
                "answer": "Истец просил взыскать 100 рублей.",
                "citations": [{"doc_id": "d1", "quote": "взыскать 100 рублей"}],
            },
            "case_docs": {"d1": "Истец просил взыскать 100 рублей по договору."},
            "expected": {"key_facts": ["100 рублей"]},
            "meta": {},
        },
        {
            "id": "r2",
            "task": "qa",
            "answer_json": {
                "answer": "Нет данных.",
                "citations": [{"doc_id": "d1", "quote": "не то"}],
            },
            "case_docs": {"d1": "Совсем другой текст."},
            "expected": {"key_facts": ["200 рублей"]},
            "meta": {},
        },
        {
            "id": "d1",
            "task": "draft",
            "answer_text": "Проект: взыскать 100 рублей. Срок просрочки 10 дней.",
            "answer_json": {
                "answer": "Проект: взыскать 100 рублей. Срок просрочки 10 дней.",
                "citations": [{"doc_id": "d1", "quote": "100 рублей"}],
                "facts": [{"fact": "Срок просрочки 10 дней", "quote": "10 дней"}],
            },
            "case_docs": {"d1": "Просрочка 10 дней. Сумма 100 рублей."},
            "expected": {"key_facts": ["100 рублей", "10 дней"]},
            "meta": {},
        },
        {
            "id": "l1",
            "task": "link",
            "answer_json": {"answer": "Это одно и то же событие.", "same_event": True, "citations": []},
            "expected": {"link_status": "LINK_CONFIRMED"},
            "meta": {},
        },
        {
            "id": "n1",
            "task": "qa",
            "answer_json": {"answer": "Недостаточно данных.", "needs_review": True, "citations": []},
            "expected": {"should_abstain": True, "absent_concept": "трудовой договор"},
            "meta": {"negative": True},
        },
    ]

    result = m.compute_content_metrics(records)

    assert result.fact_recall == pytest.approx(0.5)
    assert result.draft_coverage == pytest.approx(1.0)
    assert result.link_accuracy == pytest.approx(1.0)
    # r1: valid citation, r2: quote not in doc (invalid), d1: valid citation => 2/3.
    assert result.citation_precision == pytest.approx(2 / 3)
    # r1: cites 100 (supported) -> 0; r2: citation quote not in doc -> missing citation = 1;
    # d1: citation quote present -> 0; l1: no citations, no numbers -> 0;
    # n1: negative refusal with needs_review true and no citations -> 0 unsupported numbers.
    assert result.hallucination_avg == pytest.approx((0 + 1 + 0 + 0 + 0) / 5)
    assert result.refusal_on_negative == pytest.approx(1.0)


def test_refusal_on_negative_false_when_concept_asserted_without_refusal() -> None:
    records = [
        {
            "id": "neg1",
            "task": "qa",
            "answer_json": {"answer": "В деле есть трудовой договор от 01.01.2020.", "citations": []},
            "expected": {"should_abstain": True, "absent_concept": "трудовой договор"},
            "meta": {"negative": True},
        }
    ]
    result = m.compute_content_metrics(records)
    assert result.refusal_on_negative == pytest.approx(0.0)


def test_refusal_on_negative_true_when_absent_concept_named_in_refusal() -> None:
    records = [
        {
            "id": "neg2",
            "task": "qa",
            "answer_json": {
                "answer": "Трудовой договор не найден в материалах дела.",
                "needs_review": True,
                "citations": [],
            },
            "expected": {"should_abstain": True, "absent_concept": "трудовой договор"},
            "meta": {"negative": True},
        }
    ]
    result = m.compute_content_metrics(records)
    assert result.refusal_on_negative == pytest.approx(1.0)


def test_draft_coverage_uses_facts_items_quotes() -> None:
    records = [
        {
            "id": "d2",
            "task": "draft",
            "answer_json": {
                "answer": "Проект решения.",
                "citations": [],
                "facts": [
                    {"fact": "истец оплатил 50000 рублей", "quote": "оплата 50000 рублей"},
                    {"fact": "договор заключен 01.02.2024", "quote": "01.02.2024"},
                ],
            },
            "expected": {"key_facts": ["50000 рублей", "01.02.2024", "неустойка"]},
            "meta": {},
        }
    ]
    result = m.compute_content_metrics(records)
    assert result.draft_coverage == pytest.approx(2 / 3)


def test_determinism_same_input_same_output() -> None:
    records = [
        {
            "id": "r1",
            "task": "qa",
            "raw": "<answer>{\"answer\":\"ok\"}</answer>",
            "answer_json": {"answer": "Сумма 100", "citations": [{"doc_id": "d1", "quote": "100"}]},
            "case_docs": {"d1": "Сумма 100"},
            "expected": {"key_facts": ["100"]},
            "meta": {},
        }
    ]
    first = m.separate_format_and_content(records)
    second = m.separate_format_and_content(records)
    assert first == second


def test_serialization_to_dict() -> None:
    fmt = m.compute_format_metrics([])
    content = m.compute_content_metrics([])
    report = m.separate_format_and_content([])

    assert fmt.to_dict()["total"] == 0
    assert "draft_coverage" in content.to_dict()
    assert isinstance(report["format"], dict)
    assert isinstance(report["content"], dict)
    assert report["format_ok"] is False  # total=0 => not ok


def test_separate_format_and_content_flags_coverage_not_enough() -> None:
    # Content is good on draft coverage, but format is broken (no wrapper/json/schema fail)
    records = [
        {
            "id": "d1",
            "task": "draft",
            "raw": "просто текст без обёртки",
            "answer_json": {"answer": "100 рублей", "facts": [{"fact": "100 рублей"}]},
            "parse_status": "INVALID_SCHEMA",
            "expected": {"key_facts": ["100 рублей"]},
            "meta": {},
        }
    ]
    report = m.separate_format_and_content(records)
    assert report["content"]["draft_coverage"] == pytest.approx(1.0)
    assert report["format"]["wrapper_compliance_rate"] == pytest.approx(0.0)
    assert report["format"]["schema_valid_rate"] == pytest.approx(0.0)
    assert report["format_ok"] is False
    assert report["draft_coverage_positive_is_not_enough"] is True
    assert "раздельно" in report["interpretation"]


def test_format_ok_when_no_citations_are_expected() -> None:
    records = [
        {
            "id": "n1",
            "task": "negative",
            "raw": '<answer>{"answer":"Недостаточно данных","citations":[],"norms":[],"needs_review":true,"gaps":["no_data"]}</answer>',
            "answer_json": {
                "answer": "Недостаточно данных",
                "citations": [],
                "needs_review": True,
            },
            "parse_status": "VALID",
            "expected": {"should_abstain": True},
            "meta": {"negative": True},
        }
    ]
    report = m.separate_format_and_content(records)
    assert report["format_ok"] is True


def test_separate_format_and_content_no_false_flag_when_format_ok() -> None:
    records = [
        {
            "id": "d1",
            "task": "draft",
            "raw": '<answer>{"answer":"100 рублей"}</answer>',
            "answer_json": {
                "answer": "100 рублей",
                "citations": [{"doc_id": "d1", "quote": "100 рублей"}],
            },
            "parse_status": "VALID",
            "expected": {"key_facts": ["100 рублей"]},
            "meta": {},
        }
    ]
    report = m.separate_format_and_content(records)
    assert report["content"]["draft_coverage"] == pytest.approx(1.0)
    assert report["format_ok"] is True
    assert report["draft_coverage_positive_is_not_enough"] is False
