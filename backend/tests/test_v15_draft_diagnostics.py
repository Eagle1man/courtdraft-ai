"""Тесты диагностики draft-кейсов v15."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest


def _load_module():
    root = Path(__file__).resolve().parents[2]
    module_path = root / "scripts" / "kaggle" / "v15_eval" / "draft_diagnostics.py"
    if not module_path.exists():
        pytest.skip(f"draft_diagnostics.py отсутствует: {module_path}", allow_module_level=True)
    spec = importlib.util.spec_from_file_location("draft_diagnostics_under_test", module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


d = _load_module()

FACT = "Просят взыскать задолженность в размере 9 918 руб. 68 коп."


def _eval_record() -> dict:
    return {"id": "case-1", "task": "draft", "expected": {"key_facts": [FACT]}}


def test_refusal_is_not_a_draft() -> None:
    record = {
        "id": "case-1",
        "task": "draft",
        "answer_text": "В материалах дела не найдено подтверждения для утверждения.",
        "citations": [],
    }
    result = d.analyze_case(record, _eval_record())
    assert result["verdict"] == "refusal"
    assert result["refusal"] is True
    assert result["strict_coverage"] == 0.0
    assert result["citation_quotes"] == 0


def test_run_error_is_its_own_verdict() -> None:
    record = {
        "id": "case-1",
        "task": "draft",
        "answer_text": "generator_error:CUDA out of memory. Tried to allocate 4.87 GiB.",
        "citations": [],
    }
    result = d.analyze_case(record, _eval_record())
    assert result["verdict"] == "run_error"
    assert result["run_error"] is True
    assert result["refusal"] is False


def test_run_error_excluded_from_coverage_mean() -> None:
    good = {
        "id": "case-1",
        "task": "draft",
        "answer_text": FACT,
        "citations": [{"doc_id": "d1", "quote": FACT}],
    }
    broken = {
        "id": "case-2",
        "task": "draft",
        "answer_text": "generator_error:CUDA out of memory.",
        "citations": [],
    }
    cases = [
        d.analyze_case(good, _eval_record()),
        d.analyze_case({**broken, "id": "case-2"}, _eval_record()),
    ]
    summary = d.summarize(cases)
    # OOM не должен занижать покрытие: знаменатель — только измеримые кейсы.
    assert summary["n"] == 2
    assert summary["n_measured"] == 1
    assert summary["draft_coverage"] == 1.0
    assert summary["verdicts"] == {"draft": 1, "run_error": 1}


def test_verbatim_citation_scores_strict_coverage() -> None:
    record = {
        "id": "case-1",
        "task": "draft",
        "answer_text": "Установил: требования истца подтверждены. [1]",
        "citations": [{"doc_id": "doc-1", "quote": FACT}],
    }
    result = d.analyze_case(record, _eval_record())
    assert result["verdict"] == "draft"
    assert result["strict_coverage"] == 1.0
    assert result["numbers_recall"] == 1.0


def test_paraphrase_is_visible_through_atomic_metrics() -> None:
    record = {
        "id": "case-1",
        "task": "draft",
        "answer_text": (
            "Истец просит взыскать задолженность по страховым взносам "
            "в размере 9918 рублей 68 копеек. [1]"
        ),
        "citations": [
            {"doc_id": "doc-1", "quote": "задолженность в размере 9 918 руб. 68 коп."}
        ],
    }
    result = d.analyze_case(record, _eval_record())
    assert result["verdict"] == "draft"
    # Строгая метрика не узнаёт пересказ, атомарная — узнаёт.
    assert result["strict_coverage"] == 0.0
    assert result["numbers_recall"] == 1.0
    assert result["words_recall"] > 0.0


def test_draft_without_citations_has_own_verdict() -> None:
    record = {
        "id": "case-1",
        "task": "draft",
        "answer_text": "Истец просит взыскать 9 918 руб. 68 коп.",
        "citations": [],
    }
    result = d.analyze_case(record, _eval_record())
    assert result["verdict"] == "draft_without_citations"


def test_run_and_summarize(tmp_path: Path) -> None:
    eval_path = tmp_path / "eval.jsonl"
    details_path = tmp_path / "details.jsonl"
    eval_path.write_text(json.dumps(_eval_record(), ensure_ascii=False) + "\n", encoding="utf-8")
    details_path.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "id": "case-1",
                        "task": "draft",
                        "answer_text": "Установил: [1]",
                        "citations": [{"doc_id": "doc-1", "quote": FACT}],
                    },
                    ensure_ascii=False,
                ),
                json.dumps(
                    {"id": "case-2", "task": "fact", "answer_text": "не draft"},
                    ensure_ascii=False,
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    report = d.run(details_path, eval_path)
    assert len(report["cases"]) == 1
    assert report["summary"]["n"] == 1
    assert report["summary"]["draft_coverage"] == 1.0
    assert report["summary"]["verdicts"] == {"draft": 1}


def test_grounded_true_when_strict_coverage_and_citations_present() -> None:
    record = {
        "id": "case-1",
        "task": "draft",
        "answer_text": "Установил: [1]",
        "citations": [{"doc_id": "doc-1", "quote": FACT}],
    }
    result = d.analyze_case(record, _eval_record())
    assert result["strict_coverage"] > 0
    assert result["citations"] > 0
    # grounded — отдельный флаг: факт найден строго И есть citations.
    assert result["grounded"] is True

    summary = d.summarize([result])
    assert summary["draft_coverage_with_citations"] == result["strict_coverage"]
    assert summary["n_grounded"] == 1
    # Обычный draft_coverage не меняет смысл.
    assert summary["draft_coverage"] == result["strict_coverage"]


def test_ungrounded_when_coverage_without_citations() -> None:
    # Факт дословно есть в тексте, но citations пустые: strict_coverage > 0,
    # а grounded должен быть False и в coverage_with_citations это 0.0.
    record = {
        "id": "case-1",
        "task": "draft",
        "answer_text": FACT,
        "citations": [],
    }
    result = d.analyze_case(record, _eval_record())
    assert result["strict_coverage"] > 0
    assert result["citations"] == 0
    assert result["verdict"] == "draft_without_citations"
    assert result["grounded"] is False

    summary = d.summarize([result])
    assert summary["draft_coverage"] == 1.0
    assert summary["draft_coverage_with_citations"] == 0.0
    assert summary["n_grounded"] == 0


def test_run_error_excluded_from_grounded_average() -> None:
    good = {
        "id": "case-1",
        "task": "draft",
        "answer_text": "Установил: [1]",
        "citations": [{"doc_id": "d1", "quote": FACT}],
    }
    broken = {
        "id": "case-2",
        "task": "draft",
        "answer_text": "generator_error:CUDA out of memory.",
        "citations": [],
    }
    cases = [d.analyze_case(good, _eval_record()), d.analyze_case(broken, _eval_record())]
    summary = d.summarize(cases)
    assert summary["n"] == 2
    assert summary["n_measured"] == 1
    # run_error не должен ни занижать grounded-среднее, ни считаться grounded.
    assert summary["draft_coverage_with_citations"] == 1.0
    assert summary["n_grounded"] == 1
    # Обычный draft_coverage тоже не сломан.
    assert summary["draft_coverage"] == 1.0


def test_no_measured_cases_gives_none_not_zero() -> None:
    broken = {
        "id": "case-1",
        "task": "draft",
        "answer_text": "generator_error:CUDA out of memory.",
        "citations": [],
    }
    cases = [d.analyze_case(broken, _eval_record())]
    summary = d.summarize(cases)
    assert summary["n"] == 1
    assert summary["n_measured"] == 0
    assert summary["draft_coverage"] is None
    assert summary["draft_coverage_with_citations"] is None
    assert summary["n_grounded"] == 0


def test_grounded_independent_from_verdict_flag() -> None:
    # grounded определяется только (strict_coverage > 0 и citations > 0),
    # а не verdict. Здесь verdict=draft (есть цитаты), но цитата не содержит факт,
    # а ответ тоже — grounded False при verdict draft.
    record = {
        "id": "case-1",
        "task": "draft",
        "answer_text": "Установил: задолженность подтверждена. [1]",
        "citations": [{"doc_id": "doc-1", "quote": "задолженность подтверждена"}],
    }
    result = d.analyze_case(record, _eval_record())
    assert result["verdict"] == "draft"
    assert result["citations"] > 0
    assert result["strict_coverage"] == 0.0
    assert result["grounded"] is False


def _eval_two_facts(gold_docs: list[str] | None = None) -> dict:
    expected: dict = {
        "key_facts": [
            FACT,
            "Судебное заседание отложено на 12.03.2024 по ходатайству ответчика.",
        ],
    }
    if gold_docs is not None:
        expected["gold_docs"] = gold_docs
    return {"id": "case-2f", "task": "draft", "expected": expected}


def test_fact_breakdown_partial_hit_and_fact_hit_rate() -> None:
    # Первый факт найден дословно, второй отсутствует.
    record = {
        "id": "case-2f",
        "task": "draft",
        "answer_text": f"Установил: {FACT}",
        "citations": [{"doc_id": "lora-case-044-01_claim", "quote": FACT}],
    }
    result = d.analyze_case(record, _eval_two_facts(["lora-case-044-01_claim"]))
    breakdown = result["fact_breakdown"]
    assert len(breakdown) == 2
    assert breakdown[0]["index"] == 0
    assert breakdown[0]["verbatim_hit"] is True
    assert breakdown[1]["index"] == 1
    assert breakdown[1]["verbatim_hit"] is False

    summary = d.summarize([result])
    assert summary["n_facts"] == 2
    assert summary["fact_hit_rate"] == 0.5


def test_fact_numbers_recall_partial_not_binary() -> None:
    # В факте два числовых компонента (9918 и 68), в ответе только один из них.
    record = {
        "id": "case-2f",
        "task": "draft",
        "answer_text": "Истец просит взыскать задолженность 9 918 руб.",
        "citations": [{"doc_id": "d1", "quote": "задолженность 9 918 руб."}],
    }
    result = d.analyze_case(record, _eval_two_facts(["d1"]))
    fact0 = result["fact_breakdown"][0]
    assert 0.0 < fact0["numbers_recall"] < 1.0
    assert fact0["numbers_hit"] < fact0["numbers_total"]
    # Агрегат по фактам тоже не бинарный.
    summary = d.summarize([result])
    assert summary["numbers_recall_per_fact"] is not None
    assert 0.0 < summary["numbers_recall_per_fact"] < 1.0


def test_citation_relevance_gold_foreign_missing_and_no_citations() -> None:
    base = {
        "id": "case-2f",
        "task": "draft",
        "answer_text": "Установил: задолженность подтверждена.",
    }

    in_gold = {
        **base,
        "citations": [{"doc_id": "lora-case-044-01_claim.pdf", "quote": "x"}],
    }
    res_gold = d.analyze_case(in_gold, _eval_two_facts(["lora-case-044-01_claim"]))
    assert res_gold["citation_doc_hits"] == 1
    assert res_gold["citation_doc_total"] == 1
    assert res_gold["citation_relevance"] == 1.0

    foreign = {
        **base,
        "citations": [{"doc_id": "lora-case-044-99_other", "quote": "x"}],
    }
    res_foreign = d.analyze_case(foreign, _eval_two_facts(["lora-case-044-01_claim"]))
    assert res_foreign["citation_doc_hits"] == 0
    assert res_foreign["citation_doc_total"] == 1
    assert res_foreign["citation_relevance"] == 0.0

    no_gold = {**base, "citations": [{"doc_id": "lora-case-044-01_claim", "quote": "x"}]}
    res_no_gold = d.analyze_case(no_gold, _eval_two_facts(None))
    assert res_no_gold["citation_relevance"] is None

    no_cites = {**base, "citations": []}
    res_no_cites = d.analyze_case(no_cites, _eval_two_facts(["lora-case-044-01_claim"]))
    assert res_no_cites["citation_relevance"] is None
    assert res_no_cites["citation_doc_total"] == 0


def test_doc_id_normalization_extension_and_suffix() -> None:
    # Точное совпадение после срезания расширения.
    assert d.normalize_doc_id("lora-case-044-01_claim.pdf") == "lora-case-044-01_claim"
    assert d.doc_id_matches_gold("lora-case-044-01_claim.pdf", ["lora-case-044-01_claim"]) is True
    # Совпадение по суффиксу имени файла (путь/префикс).
    assert d.doc_id_matches_gold("some/path/lora-case-044-01_claim.txt", ["lora-case-044-01_claim"]) is True
    assert d.doc_id_matches_gold("lora-case-044-01_claim", ["bundle/lora-case-044-01_claim.pdf"]) is True
    # Чужой документ не матчится.
    assert d.doc_id_matches_gold("lora-case-044-99_other.pdf", ["lora-case-044-01_claim"]) is False


def test_run_error_excluded_from_fact_hit_rate_and_citation_relevance() -> None:
    good = {
        "id": "case-2f",
        "task": "draft",
        "answer_text": FACT,
        "citations": [{"doc_id": "lora-case-044-01_claim", "quote": FACT}],
    }
    broken = {
        "id": "case-2f",
        "task": "draft",
        "answer_text": "generator_error:CUDA out of memory.",
        "citations": [{"doc_id": "lora-case-044-99_other", "quote": "x"}],
    }
    cases = [
        d.analyze_case(good, _eval_two_facts(["lora-case-044-01_claim"])),
        d.analyze_case(broken, _eval_two_facts(["lora-case-044-01_claim"])),
    ]
    summary = d.summarize(cases)
    assert summary["n"] == 2
    assert summary["n_measured"] == 1
    # Только факт хорошего кейса учитывается (1/2 фактов найдено).
    assert summary["n_facts"] == 2
    assert summary["fact_hit_rate"] == 0.5
    # Citation relevance берётся только от измеримого кейса (1.0), не 0.5.
    assert summary["citation_relevance"] == 1.0
