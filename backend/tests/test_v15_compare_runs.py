"""Тесты для scripts/kaggle/v15_eval/compare_runs.py."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest


def _load_module():
    root = Path(__file__).resolve().parents[2]
    module_path = root / "scripts" / "kaggle" / "v15_eval" / "compare_runs.py"
    if not module_path.exists():
        pytest.skip(f"compare_runs.py отсутствует: {module_path}", allow_module_level=True)
    spec = importlib.util.spec_from_file_location("compare_runs_under_test", module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


cr = _load_module()


def _postrun(
    *,
    variant: str = "baseline",
    metrics: dict[str, Any] | None = None,
    draft_cases: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "summary_path": f"{variant}_summary.json",
        "variants": {
            variant: {
                "arms": {
                    "drtulu_lora": {
                        "metrics": metrics or {},
                        "draft_cases": draft_cases or [],
                    }
                }
            }
        },
    }


def _metrics(**overrides: Any) -> dict[str, Any]:
    # Минимальный набор метрик, достаточный для правил.
    base = {
        "n": 41,
        "fact_recall": 0.30,
        "citation_precision": 0.60,
        "citation_precision_ok": 6,
        "citation_precision_total": 10,
        "hallucination_avg": 0.50,
        "draft_coverage": 0.2,
        "json_parse_rate": 1.0,
        "schema_valid_rate": 1.0,
        "wrapper_compliance_rate": 1.0,
    }
    base.update(overrides)
    return base


def _draft_case(
    case_id: str,
    *,
    verdict: str = "draft",
    strict_coverage: float = 0.0,
    citations: int = 0,
    split: str | None = None,
) -> dict[str, Any]:
    case: dict[str, Any] = {
        "id": case_id,
        "verdict": verdict,
        "strict_coverage": strict_coverage,
        "citations": citations,
    }
    if verdict == "run_error":
        case["run_error"] = True
    if verdict == "refusal":
        case["refusal"] = True
    if split is not None:
        case["split"] = split
    return case

def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
        encoding="utf-8",
    )


def _rule_by_id(report: dict[str, Any], rule_id: str) -> dict[str, Any]:
    for cmp in report.get("comparisons", []):
        for rule in cmp.get("rules", []):
            if rule.get("id") == rule_id:
                return rule
    raise AssertionError(f"rule not found: {rule_id}")


def _comparison(report: dict[str, Any], variant: str = "baseline") -> dict[str, Any]:
    for cmp in report.get("comparisons", []):
        if cmp.get("variant") == variant:
            return cmp
    raise AssertionError(f"comparison not found: {variant}")

def test_metric_delta_and_citation_precision_drop_fails() -> None:
    base = _postrun(metrics=_metrics(citation_precision=0.60, hallucination_avg=0.50))
    cand = _postrun(metrics=_metrics(citation_precision=0.50, hallucination_avg=0.40))

    report = cr.compare_runs(base, cand)

    cmp = _comparison(report)
    cp = cmp["metrics"]["citation_precision"]
    assert cp["base"] == 0.60
    assert cp["candidate"] == 0.50
    assert cp["delta_abs"] == pytest.approx(-0.10)
    assert cp["delta_rel"] == pytest.approx(-0.10 / 0.60)
    assert cp["status"] == "OK"

    # Порог из guard-документа 0.5263: 0.50 ниже => FAIL.
    rule = _rule_by_id(report, "baseline.citation_precision_min")
    assert rule["status"] == "FAIL"
    assert "0.5" in str(rule["actual"])


def test_hallucination_growth_fails() -> None:
    base = _postrun(metrics=_metrics(hallucination_avg=0.40))
    cand = _postrun(metrics=_metrics(hallucination_avg=0.55))

    report = cr.compare_runs(base, cand)
    rule = _rule_by_id(report, "baseline.hallucination_not_worse")
    assert rule["status"] == "FAIL"
    assert "0.55" in str(rule["actual"])


def test_run_error_in_candidate_fails() -> None:
    base = _postrun(
        metrics=_metrics(),
        draft_cases=[_draft_case("d1", verdict="draft", strict_coverage=0.5, citations=1)],
    )
    cand = _postrun(
        metrics=_metrics(),
        draft_cases=[_draft_case("d1", verdict="run_error", strict_coverage=0.0, citations=0)],
    )

    report = cr.compare_runs(base, cand)
    rule = _rule_by_id(report, "baseline.draft_run_errors")
    assert rule["status"] == "FAIL"
    assert rule["actual"]["run_errors"] == 1
    assert "d1" in rule["actual"]["ids"]


def test_good_draft_regression_to_refusal_fails() -> None:
    base = _postrun(
        metrics=_metrics(),
        draft_cases=[_draft_case("d1", verdict="draft", strict_coverage=0.5, citations=2)],
    )
    cand = _postrun(
        metrics=_metrics(),
        draft_cases=[_draft_case("d1", verdict="refusal", strict_coverage=0.0, citations=0)],
    )

    report = cr.compare_runs(base, cand)
    rule = _rule_by_id(report, "baseline.no_good_to_bad_draft_regression")
    assert rule["status"] == "FAIL"
    assert rule["actual"]["regressions"][0]["id"] == "d1"

    cmp = _comparison(report)
    assert "d1" in cmp["draft"]["regressed"]
    assert "d1" not in cmp["draft"]["improved"]

def test_non_draft_change_fails_and_missing_details_is_no_data(tmp_path: Path) -> None:
    base = _postrun(metrics=_metrics(), draft_cases=[_draft_case("d1", verdict="draft", strict_coverage=0.5, citations=1)])
    cand = _postrun(metrics=_metrics(), draft_cases=[_draft_case("d1", verdict="draft", strict_coverage=0.5, citations=1)])

    # Без details -> NO_DATA по non-draft правилу.
    report_no_details = cr.compare_runs(base, cand)
    rule_no_details = _rule_by_id(report_no_details, "baseline.non_draft_unchanged")
    assert rule_no_details["status"] == "NO_DATA"
    assert rule_no_details["actual"]["reason"] == "details not provided"

    # С details: non-draft изменился -> FAIL.
    base_dir = tmp_path / "base_v15"
    cand_dir = tmp_path / "cand_v15"
    base_details = [
        {"id": "nd1", "task": "qa", "answer_text": "old"},
        {"id": "d1", "task": "draft", "answer_text": "draft-old"},
    ]
    cand_details = [
        {"id": "nd1", "task": "qa", "answer_text": "new"},
        {"id": "d1", "task": "draft", "answer_text": "draft-new"},
    ]
    _write_jsonl(base_dir / "v15_baseline" / "results_details.jsonl", base_details)
    _write_jsonl(cand_dir / "v15_baseline" / "results_details.jsonl", cand_details)

    report = cr.compare_runs(base, cand, base_details_dir=base_dir, cand_details_dir=cand_dir)
    rule = _rule_by_id(report, "baseline.non_draft_unchanged")
    assert rule["status"] == "FAIL"
    assert rule["actual"]["changed_count"] == 1
    assert rule["actual"]["changed_ids"] == ["nd1"]

    # Сверяем, что draft-разница не попала в non-draft проверку.
    cmp = _comparison(report)
    assert cmp["non_draft"]["changed_count"] == 1


def test_split_aggregates_not_mixed(tmp_path: Path) -> None:
    base = _postrun(
        metrics=_metrics(),
        draft_cases=[
            _draft_case("e1", verdict="draft", strict_coverage=0.0, citations=1),
            _draft_case("v1", verdict="draft", strict_coverage=0.0, citations=1),
        ],
    )
    cand = _postrun(
        metrics=_metrics(),
        draft_cases=[
            _draft_case("e1", verdict="draft", strict_coverage=1.0, citations=1),
            _draft_case("v1", verdict="draft", strict_coverage=0.0, citations=1),
        ],
    )
    eval_path = tmp_path / "eval.jsonl"
    _write_jsonl(eval_path, [
        {"id": "e1", "task": "draft", "split": "eval"},
        {"id": "v1", "task": "draft", "split": "val"},
        # non-draft записи не должны влиять на split_map.
        {"id": "nd1", "task": "qa", "split": "eval"},
    ])

    report = cr.compare_runs(base, cand, eval_path=eval_path)
    cmp = _comparison(report)
    aggs = cmp["draft"]["split_aggregates"]

    assert set(aggs.keys()) == {"eval", "val"}
    assert aggs["eval"]["n"] == 1
    assert aggs["val"]["n"] == 1
    assert aggs["eval"]["candidate_coverage_avg"] == pytest.approx(1.0)
    assert aggs["val"]["candidate_coverage_avg"] == pytest.approx(0.0)
    # Улучшение только в eval.
    assert aggs["eval"]["improved"] == 1
    assert aggs["val"]["improved"] == 0

def test_missing_metric_is_none_and_no_data_not_zero() -> None:
    base = _postrun(metrics=_metrics())  # citation_precision есть
    cand_metrics = _metrics()
    del cand_metrics["citation_precision"]  # отсутствует в candidate
    cand = _postrun(metrics=cand_metrics)

    report = cr.compare_runs(base, cand)
    cmp = _comparison(report)
    cp = cmp["metrics"]["citation_precision"]

    assert cp["base"] == 0.60
    assert cp["candidate"] is None
    assert cp["delta_abs"] is None
    assert cp["delta_rel"] is None
    assert cp["status"] == "NO_DATA"
    # Важно: None/NO_DATA, а не 0.
    assert cp["candidate"] != 0

    # Отсутствие метрики для правила даёт NO_DATA по правилу.
    rule = _rule_by_id(report, "baseline.citation_precision_min")
    assert rule["status"] == "NO_DATA"


def test_verdict_logic_explicit() -> None:
    # FAIL при наличии FAIL.
    rules = [
        {"id": "a", "status": "PASS", "mandatory": True},
        {"id": "b", "status": "FAIL", "mandatory": True},
    ]
    assert cr.compute_verdict(rules) == "FAIL"

    # PASS только если есть PASS и нет NO_DATA среди обязательных.
    rules = [
        {"id": "a", "status": "PASS", "mandatory": True},
        {"id": "b", "status": "PASS", "mandatory": True},
    ]
    assert cr.compute_verdict(rules) == "PASS"

    # PASS + обязательный NO_DATA => NO_DATA.
    rules = [
        {"id": "a", "status": "PASS", "mandatory": True},
        {"id": "b", "status": "NO_DATA", "mandatory": True},
    ]
    assert cr.compute_verdict(rules) == "NO_DATA"

    # Все NO_DATA => NO_DATA.
    rules = [
        {"id": "a", "status": "NO_DATA", "mandatory": True},
        {"id": "b", "status": "NO_DATA", "mandatory": True},
    ]
    assert cr.compute_verdict(rules) == "NO_DATA"

    # PASS + необязательный NO_DATA => PASS (ветка спецификации).
    rules = [
        {"id": "a", "status": "PASS", "mandatory": True},
        {"id": "b", "status": "NO_DATA", "mandatory": False},
    ]
    assert cr.compute_verdict(rules) == "PASS"


def test_cli_writes_json_and_md(tmp_path: Path) -> None:
    base_path = tmp_path / "base.json"
    cand_path = tmp_path / "cand.json"
    out_path = tmp_path / "out" / "report.json"
    md_path = tmp_path / "out" / "report.md"

    base = _postrun(
        metrics=_metrics(citation_precision=0.60, hallucination_avg=0.40),
        draft_cases=[_draft_case("d1", verdict="draft", strict_coverage=0.5, citations=1, split="eval")],
    )
    cand = _postrun(
        metrics=_metrics(citation_precision=0.70, hallucination_avg=0.30),
        draft_cases=[_draft_case("d1", verdict="draft", strict_coverage=0.5, citations=1, split="eval")],
    )
    _write_json(base_path, base)
    _write_json(cand_path, cand)

    rc = cr.main([
        "--base", str(base_path),
        "--candidate", str(cand_path),
        "--out", str(out_path),
        "--md", str(md_path),
    ])
    assert rc == 0
    assert out_path.exists()
    assert md_path.exists()

    report = json.loads(out_path.read_text(encoding="utf-8"))
    assert report["overall_verdict"] == "NO_DATA"  # non-draft правило без details => NO_DATA (обязательное)
    md = md_path.read_text(encoding="utf-8")
    assert "# V15 Compare Runs" in md
    assert "Контрольные правила" in md


def _metrics_with_diagnostics(**overrides: Any) -> dict[str, Any]:
    base = _metrics()
    base.update(overrides)
    return base


def _postrun_with_diagnostics(
    *,
    variant: str = "baseline",
    metrics: dict[str, Any] | None = None,
    draft_cases: list[dict[str, Any]] | None = None,
    diagnostics: dict[str, Any] | None = None,
    draft_by_split: dict[str, Any] | None = None,
    include_diagnostics: bool = True,
    include_draft_by_split: bool = True,
) -> dict[str, Any]:
    arm: dict[str, Any] = {
        "metrics": metrics or _metrics(),
        "draft_cases": draft_cases or [],
    }
    if include_diagnostics:
        arm["draft_diagnostics_summary"] = diagnostics
    if include_draft_by_split:
        arm["draft_by_split"] = draft_by_split
    return {
        "summary_path": f"{variant}_summary.json",
        "variants": {
            variant: {
                "arms": {
                    "drtulu_lora": arm,
                }
            }
        },
    }


def _diagnostics_summary(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "n": 9,
        "n_measured": 9,
        "draft_coverage": 0.1,
        "draft_coverage_with_citations": 0.0,
        "n_grounded": 0,
        "numbers_recall": 0.2,
        "words_recall": 0.2,
        "fact_hit_rate": 0.1,
        "numbers_recall_per_fact": 0.5,
        "citation_relevance": 0.25,
        "n_facts": 18,
        "verdicts": {"draft": 4},
    }
    base.update(overrides)
    return base


def _split_diag(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "n": 5,
        "n_measured": 5,
        "coverage": 0.2,
        "coverage_with_citations": 0.0,
        "with_citations": 1,
        "refusals": 0,
        "run_errors": 0,
        "n_grounded": 0,
        "fact_hit_rate": 0.2,
        "numbers_recall_per_fact": 0.5,
        "citation_relevance": 0.0,
        "n_facts": 10,
    }
    base.update(overrides)
    return base


def test_old_postrun_without_diagnostics_is_no_data_and_verdict_unchanged() -> None:
    # Старый postrun (v5): нет draft_diagnostics_summary и нет новых полей в draft_by_split.
    base = _postrun(
        metrics=_metrics(citation_precision=0.60, hallucination_avg=0.40),
        draft_cases=[_draft_case("d1", verdict="draft", strict_coverage=0.5, citations=1, split="eval")],
    )
    cand = _postrun(
        metrics=_metrics(citation_precision=0.60, hallucination_avg=0.40),
        draft_cases=[_draft_case("d1", verdict="draft", strict_coverage=0.5, citations=1, split="eval")],
    )

    report = cr.compare_runs(base, cand)
    cmp = _comparison(report)

    diag = cmp["draft_diagnostics"]
    assert diag["status"] == "NO_DATA"
    assert diag["base_present"] is False
    assert diag["candidate_present"] is False
    assert "отсутствует" in str(diag["reason"])
    # Метрики присутствуют в структуре, но все NO_DATA/None.
    assert diag["metrics"]["citation_relevance"]["base"] is None
    assert diag["metrics"]["citation_relevance"]["candidate"] is None
    assert diag["metrics"]["citation_relevance"]["status"] == "NO_DATA"

    by_split = cmp["draft_diagnostics_by_split"]
    assert by_split["status"] == "NO_DATA"
    assert "eval" in by_split["splits"]
    assert "val" in by_split["splits"]

    # Verdict не меняется из-за отсутствия диагностик (он определяется правилами).
    report_without_diag = cr.compare_runs(base, cand)
    assert report_without_diag["overall_verdict"] == report["overall_verdict"]
    # Контрольные правила те же по составу/статусам.
    base_rule_ids = [(c["variant"], r["id"], r["status"]) for c in report["comparisons"] for r in c["rules"]]
    no_diag_rule_ids = [(c["variant"], r["id"], r["status"]) for c in report_without_diag["comparisons"] for r in c["rules"]]
    assert base_rule_ids == no_diag_rule_ids


def test_diagnostic_delta_computed_and_rendered_in_markdown(tmp_path: Path) -> None:
    base = _postrun_with_diagnostics(
        metrics=_metrics(),
        draft_cases=[_draft_case("d1", verdict="draft", strict_coverage=0.5, citations=1)],
        diagnostics=_diagnostics_summary(citation_relevance=0.25, draft_coverage=0.1, fact_hit_rate=0.1),
        draft_by_split={"eval": _split_diag(citation_relevance=0.0), "val": _split_diag(citation_relevance=0.2, n=4)},
    )
    cand = _postrun_with_diagnostics(
        metrics=_metrics(),
        draft_cases=[_draft_case("d1", verdict="draft", strict_coverage=0.5, citations=1)],
        diagnostics=_diagnostics_summary(citation_relevance=0.5, draft_coverage=0.2, fact_hit_rate=0.2),
        draft_by_split={"eval": _split_diag(citation_relevance=0.5), "val": _split_diag(citation_relevance=0.4, n=4)},
    )

    report = cr.compare_runs(base, cand)
    cmp = _comparison(report)
    diag = cmp["draft_diagnostics"]
    assert diag["status"] == "OK"
    cr_metric = diag["metrics"]["citation_relevance"]
    assert cr_metric["base"] == 0.25
    assert cr_metric["candidate"] == 0.5
    assert cr_metric["delta_abs"] == pytest.approx(0.25)
    assert cr_metric["delta_rel"] == pytest.approx(1.0)
    assert cr_metric["status"] == "OK"

    # Markdown содержит секцию и дельту.
    md = cr.render_markdown(report)
    assert "Draft-диагностика (информационно, не влияет на приёмку)" in md
    assert "Draft-диагностика по split (информационно, не влияет на приёмку)" in md
    assert "citation_relevance" in md
    assert "+0.25" in md


def test_diagnostic_none_on_one_side_is_no_data_not_zero() -> None:
    base = _postrun_with_diagnostics(
        metrics=_metrics(),
        diagnostics=_diagnostics_summary(),  # citation_relevance есть
        draft_by_split={"eval": _split_diag(), "val": _split_diag(n=4)},
    )
    cand_diag = _diagnostics_summary()
    del cand_diag["citation_relevance"]
    del cand_diag["n_grounded"]
    cand = _postrun_with_diagnostics(
        metrics=_metrics(),
        diagnostics=cand_diag,
        draft_by_split={"eval": _split_diag(), "val": _split_diag(n=4)},
    )

    report = cr.compare_runs(base, cand)
    cmp = _comparison(report)
    cr_metric = cmp["draft_diagnostics"]["metrics"]["citation_relevance"]
    assert cr_metric["base"] == 0.25
    assert cr_metric["candidate"] is None
    assert cr_metric["delta_abs"] is None
    assert cr_metric["delta_rel"] is None
    assert cr_metric["status"] == "NO_DATA"
    assert cr_metric["candidate"] != 0

    grounded = cmp["draft_diagnostics"]["metrics"]["n_grounded"]
    assert grounded["candidate"] is None
    assert grounded["status"] == "NO_DATA"

    # Секция в целом NO_DATA, т.к. часть метрик отсутствует.
    assert cmp["draft_diagnostics"]["status"] == "NO_DATA"


def test_split_diagnostics_are_separate_eval_val() -> None:
    base = _postrun_with_diagnostics(
        metrics=_metrics(),
        diagnostics=_diagnostics_summary(),
        draft_by_split={
            "eval": _split_diag(coverage=0.2, citation_relevance=0.0, n_facts=10),
            "val": _split_diag(coverage=0.0, citation_relevance=0.3, n_facts=8, n=4),
        },
    )
    cand = _postrun_with_diagnostics(
        metrics=_metrics(),
        diagnostics=_diagnostics_summary(),
        draft_by_split={
            "eval": _split_diag(coverage=0.4, citation_relevance=0.5, n_facts=10),
            "val": _split_diag(coverage=0.1, citation_relevance=0.1, n_facts=8, n=4),
        },
    )

    report = cr.compare_runs(base, cand)
    cmp = _comparison(report)
    by_split = cmp["draft_diagnostics_by_split"]
    assert by_split["status"] == "OK"
    assert list(by_split["splits"].keys())[:2] == ["eval", "val"]

    eval_cov = by_split["splits"]["eval"]["metrics"]["coverage"]
    val_cov = by_split["splits"]["val"]["metrics"]["coverage"]
    assert eval_cov["base"] == 0.2
    assert eval_cov["candidate"] == 0.4
    assert eval_cov["delta_abs"] == pytest.approx(0.2)
    assert val_cov["base"] == 0.0
    assert val_cov["candidate"] == 0.1
    assert val_cov["delta_abs"] == pytest.approx(0.1)

    # eval и val не смешаны: citation_relevance различается.
    eval_cr = by_split["splits"]["eval"]["metrics"]["citation_relevance"]
    val_cr = by_split["splits"]["val"]["metrics"]["citation_relevance"]
    assert eval_cr["candidate"] == 0.5
    assert val_cr["candidate"] == 0.1


def test_self_comparison_gives_zero_deltas_when_data_present() -> None:
    postrun = _postrun_with_diagnostics(
        metrics=_metrics(),
        diagnostics=_diagnostics_summary(),
        draft_by_split={"eval": _split_diag(), "val": _split_diag(n=4)},
    )

    report = cr.compare_runs(postrun, postrun)
    cmp = _comparison(report)
    diag = cmp["draft_diagnostics"]
    assert diag["status"] == "OK"
    for name, entry in diag["metrics"].items():
        assert entry["status"] == "OK", name
        assert entry["delta_abs"] == pytest.approx(0.0), name
        # delta_rel для нулевой базы может быть None, но delta_abs всё равно 0.

    by_split = cmp["draft_diagnostics_by_split"]
    assert by_split["status"] == "OK"
    for split_name in ("eval", "val"):
        for name, entry in by_split["splits"][split_name]["metrics"].items():
            assert entry["status"] == "OK", f"{split_name}.{name}"
            assert entry["delta_abs"] == pytest.approx(0.0), f"{split_name}.{name}"


def test_verdict_does_not_change_when_diagnostics_present() -> None:
    # База: старый postrun без диагностик.
    base_old = _postrun(metrics=_metrics(citation_precision=0.60, hallucination_avg=0.40))
    cand_old = _postrun(metrics=_metrics(citation_precision=0.60, hallucination_avg=0.40))
    report_old = cr.compare_runs(base_old, cand_old)

    # Тот же смысл метрик/кейсов, но с диагностиками (в т.ч. "плохими").
    base_new = _postrun_with_diagnostics(
        metrics=_metrics(citation_precision=0.60, hallucination_avg=0.40),
        diagnostics=_diagnostics_summary(citation_relevance=0.9),
        draft_by_split={"eval": _split_diag(), "val": _split_diag(n=4)},
    )
    cand_new = _postrun_with_diagnostics(
        metrics=_metrics(citation_precision=0.60, hallucination_avg=0.40),
        diagnostics=_diagnostics_summary(citation_relevance=0.0),  # ухудшение, но информационное
        draft_by_split={"eval": _split_diag(citation_relevance=0.0), "val": _split_diag(n=4)},
    )
    report_new = cr.compare_runs(base_new, cand_new)

    assert report_old["overall_verdict"] == report_new["overall_verdict"]
    old_rules = [(c["variant"], [r["status"] for r in c["rules"]]) for c in report_old["comparisons"]]
    new_rules = [(c["variant"], [r["status"] for r in c["rules"]]) for c in report_new["comparisons"]]
    assert old_rules == new_rules
    # Но диагностическая секция при этом показывает реальную дельту.
    new_diag = _comparison(report_new)["draft_diagnostics"]["metrics"]["citation_relevance"]
    assert new_diag["delta_abs"] == pytest.approx(-0.9)


def test_self_comparison_on_real_v5_postrun_has_no_diagnostics() -> None:
    # Самосравнение реального v5: поля draft_diagnostics_summary нет => NO_DATA.
    root = Path(__file__).resolve().parents[2]
    postrun_path = root / "artifacts" / "kaggle" / "v15_output_v5" / "postrun.json"
    if not postrun_path.exists():
        pytest.skip(f"v5 postrun отсутствует: {postrun_path}")
    postrun = json.loads(postrun_path.read_text(encoding="utf-8"))
    report = cr.compare_runs(postrun, postrun)
    cmp = _comparison(report)
    assert cmp["draft_diagnostics"]["status"] == "NO_DATA"
    assert cmp["draft_diagnostics"]["base_present"] is False
    # Метрики, которые есть в v5, дают нулевые дельты.
    fact = cmp["metrics"]["fact_recall"]
    assert fact["status"] == "OK"
    assert fact["delta_abs"] == pytest.approx(0.0)
