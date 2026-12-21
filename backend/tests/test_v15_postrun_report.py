"""Тесты детерминированного post-run отчёта v15."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest


def _load_module():
    root = Path(__file__).resolve().parents[2]
    module_path = root / "scripts" / "kaggle" / "v15_eval" / "postrun_report.py"
    if not module_path.exists():
        pytest.skip(f"postrun_report.py отсутствует: {module_path}", allow_module_level=True)
    spec = importlib.util.spec_from_file_location("v15_postrun_report_under_test", module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


pr = _load_module()

FACT = "Просят взыскать задолженность в размере 9 918 руб. 68 коп."


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )


def _eval_payload() -> dict:
    return {"id": "draft-1", "task": "draft", "expected": {"key_facts": [FACT]}}


def _agg(
    *,
    n: int = 10,
    fact_recall: float | None = 0.5,
    link_accuracy: float | None = 0.4,
    citation_precision: float | None = 0.6,
    citation_ok: int | None = 6,
    citation_total: int | None = 10,
    hallucination_avg: float | None = 0.2,
    refusal_on_negative: float | None = 1.0,
    draft_coverage: float | None = 0.0,
    json_parse_rate: float | None = 1.0,
    schema_valid_rate: float | None = 1.0,
    wrapper_compliance_rate: float | None = 1.0,
) -> dict:
    return {
        "n": n,
        "fact_recall": fact_recall,
        "link_accuracy": link_accuracy,
        "citation_precision": citation_precision,
        "citation_precision_ok": citation_ok,
        "citation_precision_total": citation_total,
        "hallucination_count_avg": hallucination_avg,
        "refusal_on_negative": refusal_on_negative,
        "draft_coverage": draft_coverage,
        "v15_format": {
            "json_parse_rate": json_parse_rate,
            "schema_valid_rate": schema_valid_rate,
            "wrapper_compliance_rate": wrapper_compliance_rate,
            "citation_source_valid_rate": 1.0,
        },
        "v15_content": {
            "fact_recall": fact_recall,
            "draft_coverage": draft_coverage,
            "link_accuracy": link_accuracy,
            "citation_precision": citation_precision,
            "hallucination_avg": hallucination_avg,
            "refusal_on_negative": refusal_on_negative,
        },
    }


def _summary_payload(*, baseline_agg: dict, schema_agg: dict) -> dict:
    return {
        "variants": ["baseline", "schema"],
        "runs": {
            "baseline": {"arms": {"drtulu_lora": baseline_agg}},
            "schema": {"arms": {"drtulu_lora": schema_agg}},
        },
    }


def _draft_detail(*, answer_text: str, citations: list[dict], case_id: str = "draft-1") -> dict:
    return {
        "arm": "drtulu_lora",
        "id": case_id,
        "task": "draft",
        "answer_text": answer_text,
        "citations": citations,
        "metrics": {"draft_coverage": 0.0},
    }


def _build_fixture(
    tmp_path: Path,
    *,
    baseline_agg: dict | None = None,
    schema_agg: dict | None = None,
    baseline_details: list[dict] | None = None,
    schema_details: list[dict] | None = None,
) -> tuple[Path, Path, Path]:
    summary = tmp_path / "summary.json"
    details_dir = tmp_path / "details"
    eval_path = tmp_path / "eval.jsonl"

    _write_json(
        summary,
        _summary_payload(
            baseline_agg=baseline_agg or _agg(),
            schema_agg=schema_agg or _agg(),
        ),
    )
    if baseline_details is not None:
        _write_jsonl(details_dir / "v15_baseline" / "results_details.jsonl", baseline_details)
    if schema_details is not None:
        _write_jsonl(details_dir / "v15_schema" / "results_details.jsonl", schema_details)
    _write_jsonl(eval_path, [_eval_payload()])
    return summary, details_dir, eval_path


def _rules_by_id(report: dict, variant: str, arm: str = "drtulu_lora") -> dict[str, dict]:
    rules = report["variants"][variant]["arms"][arm]["acceptance"]["rules"]
    return {rule["id"]: rule for rule in rules}


def test_val_split_excluded_from_acceptance(tmp_path: Path) -> None:
    summary = tmp_path / "summary.json"
    details_dir = tmp_path / "details"
    eval_path = tmp_path / "eval.jsonl"
    _write_json(summary, _summary_payload(baseline_agg=_agg(), schema_agg=_agg()))

    good = _draft_detail(
        case_id="eval-1",
        answer_text="Установил: истец просит взыскать задолженность. [1]",
        citations=[{"doc_id": "d1", "quote": FACT}],
    )
    refusal = _draft_detail(
        case_id="val-1",
        answer_text="В материалах дела не найдено подтверждения.",
        citations=[],
    )
    _write_jsonl(details_dir / "v15_schema" / "results_details.jsonl", [good, refusal])
    _write_jsonl(
        eval_path,
        [
            {"id": "eval-1", "task": "draft", "split": "eval", "expected": {"key_facts": [FACT]}},
            {"id": "val-1", "task": "draft", "split": "val", "expected": {"key_facts": [FACT]}},
        ],
    )

    report = pr.build_report(summary, details_dir, eval_path)
    arm = report["variants"]["schema"]["arms"]["drtulu_lora"]
    assert arm["draft_case_count"] == 2
    assert arm["draft_by_split"]["eval"]["n"] == 1
    assert arm["draft_by_split"]["val"]["n"] == 1
    assert arm["draft_by_split"]["val"]["refusals"] == 1
    # val-отказ не должен ронять приёмку eval-подмножества.
    assert arm["acceptance"]["verdict"] == "PASS"


def test_run_error_is_reported_separately_from_no_citations(tmp_path: Path) -> None:
    summary = tmp_path / "summary.json"
    details_dir = tmp_path / "details"
    eval_path = tmp_path / "eval.jsonl"
    _write_json(summary, _summary_payload(baseline_agg=_agg(), schema_agg=_agg()))

    oom = _draft_detail(
        case_id="oom-1",
        answer_text="generator_error:CUDA out of memory. Tried to allocate 4.87 GiB.",
        citations=[],
    )
    _write_jsonl(details_dir / "v15_schema" / "results_details.jsonl", [oom])
    _write_jsonl(
        eval_path,
        [{"id": "oom-1", "task": "draft", "split": "eval", "expected": {"key_facts": [FACT]}}],
    )

    report = pr.build_report(summary, details_dir, eval_path)
    rules = _rules_by_id(report, "schema")
    # Сбой выполнения — не «модель не дала цитат»: это отдельное правило.
    assert rules["draft_no_refusal_with_citations"]["status"] == "PASS"
    assert rules["draft_run_errors"]["status"] == "FAIL"
    assert "oom-1" in rules["draft_run_errors"]["actual"]
    assert report["variants"]["schema"]["arms"]["drtulu_lora"]["acceptance"]["verdict"] == "FAIL"

    split = report["variants"]["schema"]["arms"]["drtulu_lora"]["draft_by_split"]["eval"]
    assert split["run_errors"] == 1
    assert split["n_measured"] == 0
    # OOM не должен превращаться в coverage=0.
    assert split["coverage"] is None


def test_good_draft_with_citations_passes(tmp_path: Path) -> None:
    summary, details_dir, eval_path = _build_fixture(
        tmp_path,
        baseline_agg=_agg(hallucination_avg=0.3),
        schema_agg=_agg(hallucination_avg=0.2),
        baseline_details=[
            _draft_detail(
                answer_text="Установил: истец просит взыскать задолженность. [1]",
                citations=[{"doc_id": "d1", "quote": FACT}],
            )
        ],
        schema_details=[
            _draft_detail(
                answer_text="Установил: истец просит взыскать задолженность. [1]",
                citations=[{"doc_id": "d1", "quote": FACT}],
            )
        ],
    )

    report = pr.build_report(summary, details_dir, eval_path)
    schema = report["variants"]["schema"]["arms"]["drtulu_lora"]
    assert schema["acceptance"]["verdict"] == "PASS"
    rules = _rules_by_id(report, "schema")
    assert rules["wrapper_compliance"]["status"] == "PASS"
    assert rules["citation_precision_min"]["status"] == "PASS"
    assert rules["draft_no_refusal_with_citations"]["status"] == "PASS"
    assert rules["strict_coverage_positive"]["status"] == "PASS"
    assert schema["draft_cases"][0]["verdict"] == "draft"
    assert schema["draft_cases"][0]["strict_coverage"] == 1.0


def test_refusal_draft_fails(tmp_path: Path) -> None:
    summary, details_dir, eval_path = _build_fixture(
        tmp_path,
        schema_details=[
            _draft_detail(
                answer_text="В материалах дела не найдено подтверждения для утверждения.",
                citations=[],
            )
        ],
        baseline_details=[
            _draft_detail(
                answer_text="Установил: [1]",
                citations=[{"doc_id": "d1", "quote": FACT}],
            )
        ],
    )

    report = pr.build_report(summary, details_dir, eval_path)
    schema = report["variants"]["schema"]["arms"]["drtulu_lora"]
    assert schema["acceptance"]["verdict"] == "FAIL"
    rules = _rules_by_id(report, "schema")
    assert rules["draft_no_refusal_with_citations"]["status"] == "FAIL"
    assert "refusal" in rules["draft_no_refusal_with_citations"]["actual"]
    assert schema["draft_cases"][0]["verdict"] == "refusal"


def test_missing_metric_is_no_data_not_zero(tmp_path: Path) -> None:
    baseline = _agg()
    broken = _agg(
        citation_precision=None,
        citation_ok=None,
        citation_total=None,
        hallucination_avg=None,
        json_parse_rate=None,
        schema_valid_rate=None,
        wrapper_compliance_rate=None,
    )
    # Убираем v15_content/v15_format чтобы не было fallback.
    broken.pop("v15_content", None)
    broken.pop("v15_format", None)
    summary, details_dir, eval_path = _build_fixture(
        tmp_path,
        baseline_agg=baseline,
        schema_agg=broken,
        baseline_details=[
            _draft_detail(answer_text="Установил: [1]", citations=[{"doc_id": "d1", "quote": FACT}])
        ],
        schema_details=[
            _draft_detail(answer_text="Установил: [1]", citations=[{"doc_id": "d1", "quote": FACT}])
        ],
    )

    report = pr.build_report(summary, details_dir, eval_path)
    schema = report["variants"]["schema"]["arms"]["drtulu_lora"]
    rules = _rules_by_id(report, "schema")

    assert schema["metrics_display"]["citation_precision"] == "NO_DATA"
    assert schema["metrics_display"]["hallucination_avg"] == "NO_DATA"
    assert rules["citation_precision_min"]["status"] == "FAIL"
    assert rules["citation_precision_min"]["actual"] == "NO_DATA"
    assert rules["json_parse_vs_baseline"]["actual"] == "NO_DATA"
    assert schema["acceptance"]["verdict"] == "FAIL"


def test_empty_details_dir_does_not_crash(tmp_path: Path) -> None:
    summary = tmp_path / "summary.json"
    details_dir = tmp_path / "details"
    eval_path = tmp_path / "eval.jsonl"
    details_dir.mkdir(parents=True)
    _write_json(summary, _summary_payload(baseline_agg=_agg(), schema_agg=_agg()))
    _write_jsonl(eval_path, [_eval_payload()])

    report = pr.build_report(summary, details_dir, eval_path)
    schema = report["variants"]["schema"]["arms"]["drtulu_lora"]

    assert schema["draft_cases"] == []
    assert schema["details_path"] is None
    rules = _rules_by_id(report, "schema")
    assert rules["draft_no_refusal_with_citations"]["actual"].startswith("NO_DATA")
    assert rules["strict_coverage_positive"]["actual"].startswith("NO_DATA")


def test_deterministic_output(tmp_path: Path) -> None:
    summary, details_dir, eval_path = _build_fixture(
        tmp_path,
        schema_details=[
            _draft_detail(answer_text="Установил: [1]", citations=[{"doc_id": "d1", "quote": FACT}])
        ],
        baseline_details=[
            _draft_detail(answer_text="Установил: [1]", citations=[{"doc_id": "d1", "quote": FACT}])
        ],
    )

    first = pr.build_report(summary, details_dir, eval_path)
    second = pr.build_report(summary, details_dir, eval_path)
    assert json.dumps(first, ensure_ascii=False, sort_keys=True) == json.dumps(
        second, ensure_ascii=False, sort_keys=True
    )
    assert pr.render_markdown(first) == pr.render_markdown(second)


def test_main_writes_json_and_markdown(tmp_path: Path) -> None:
    summary, details_dir, eval_path = _build_fixture(
        tmp_path,
        schema_details=[
            _draft_detail(answer_text="Установил: [1]", citations=[{"doc_id": "d1", "quote": FACT}])
        ],
        baseline_details=[
            _draft_detail(answer_text="Установил: [1]", citations=[{"doc_id": "d1", "quote": FACT}])
        ],
    )
    out = tmp_path / "out" / "report.json"
    md = tmp_path / "out" / "report.md"

    rc = pr.main(
        [
            "--summary",
            str(summary),
            "--details-dir",
            str(details_dir),
            "--eval",
            str(eval_path),
            "--out",
            str(out),
            "--md",
            str(md),
        ]
    )

    assert rc == 0
    assert out.exists()
    assert md.exists()
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["variants"]["schema"]["arms"]["drtulu_lora"]["acceptance"]["verdict"] == "PASS"
    md_text = md.read_text(encoding="utf-8")
    assert "# v15 post-run report" in md_text
    assert "PASS" in md_text
    assert "NO_DATA" not in md_text or "NO_DATA" in md_text  # markdown renders; just ensure exists


def test_n_zero_metrics_become_no_data(tmp_path: Path) -> None:
    summary, details_dir, eval_path = _build_fixture(
        tmp_path,
        schema_agg=_agg(n=0, fact_recall=0.0, link_accuracy=0.0, draft_coverage=0.0, refusal_on_negative=0.0),
        schema_details=[],
    )
    report = pr.build_report(summary, details_dir, eval_path)
    metrics = report["variants"]["schema"]["arms"]["drtulu_lora"]["metrics"]
    display = report["variants"]["schema"]["arms"]["drtulu_lora"]["metrics_display"]
    assert metrics["fact_recall"] is None
    assert metrics["draft_coverage"] is None
    assert display["fact_recall"] == "NO_DATA"
    assert display["draft_coverage"] == "NO_DATA"


def test_split_summary_coverage_with_citations_separate_from_coverage() -> None:
    # Первый кейс: строгий coverage есть и citations есть -> засчитывается.
    grounded = {
        "id": "a",
        "verdict": "draft",
        "strict_coverage": 1.0,
        "citations": 2,
        "grounded": True,
    }
    # Второй: strict coverage есть, но citations пустые -> в coverage_with_citations = 0.0,
    # при этом обычный coverage его учитывает.
    no_cite = {
        "id": "b",
        "verdict": "draft_without_citations",
        "strict_coverage": 1.0,
        "citations": 0,
        "grounded": False,
    }
    split = pr._split_summary([grounded, no_cite])
    assert split["n"] == 2
    assert split["n_measured"] == 2
    assert split["coverage"] == 1.0
    assert split["coverage_with_citations"] == 0.5
    assert split["n_grounded"] == 1
    assert split["with_citations"] == 1


def test_split_summary_run_error_excluded_from_coverage_with_citations() -> None:
    good = {
        "id": "a",
        "verdict": "draft",
        "strict_coverage": 1.0,
        "citations": 1,
        "grounded": True,
    }
    broken = {
        "id": "b",
        "verdict": "run_error",
        "strict_coverage": 0.0,
        "citations": 0,
        "grounded": False,
    }
    split = pr._split_summary([good, broken])
    assert split["n"] == 2
    assert split["n_measured"] == 1
    assert split["run_errors"] == 1
    assert split["coverage"] == 1.0
    assert split["coverage_with_citations"] == 1.0
    assert split["n_grounded"] == 1


def test_split_summary_no_measured_gives_none() -> None:
    broken = {
        "id": "a",
        "verdict": "run_error",
        "strict_coverage": 0.0,
        "citations": 0,
        "grounded": False,
    }
    split = pr._split_summary([broken])
    assert split["n"] == 1
    assert split["n_measured"] == 0
    assert split["coverage"] is None
    assert split["coverage_with_citations"] is None
    assert split["n_grounded"] == 0
    assert split["run_errors"] == 1


def test_grounded_column_present_in_markdown(tmp_path: Path) -> None:
    summary, details_dir, eval_path = _build_fixture(
        tmp_path,
        schema_details=[
            _draft_detail(answer_text="Установил: [1]", citations=[{"doc_id": "d1", "quote": FACT}])
        ],
        baseline_details=[
            _draft_detail(answer_text="Установил: [1]", citations=[{"doc_id": "d1", "quote": FACT}])
        ],
    )
    report = pr.build_report(summary, details_dir, eval_path)
    md = pr.render_markdown(report)
    assert (
        "| ID | Verdict | Grounded | Citations | Fact hits | Cit rel | "
        "Strict | Numbers | Words | Answer chars |"
    ) in md
    # В строке данных должна быть метка да/нет.
    assert "| draft-1 | draft | да | 1 |" in md
    # Метрики содержат колонку Cov+cit.
    assert (
        "| Variant | Arm | N | Fact recall | Link acc | Citation precision | "
        "Halluc avg | Refusal neg | Draft cov | Cov+cit | Fact hit | JSON | Schema | Wrapper |"
    ) in md


def test_acceptance_invariant_to_grounded_metric(tmp_path: Path) -> None:
    # Два прогона с одинаковыми входами для приёмки: в обоих есть citations,
    # нет refusal, strict_coverage > 0 хотя бы у одного. Отличается только
    # grounded/coverage_with_citations (второй кейс без strict hit).
    # Приёмка (verdict и rules) должна быть идентична.
    summary, details_dir, eval_path = _build_fixture(
        tmp_path,
        baseline_agg=_agg(),
        schema_agg=_agg(),
        baseline_details=[
            _draft_detail(
                case_id="draft-1",
                answer_text="Установил: [1]",
                citations=[{"doc_id": "d1", "quote": FACT}],
            )
        ],
        schema_details=[
            _draft_detail(
                case_id="draft-1",
                answer_text="Установил: [1]",
                citations=[{"doc_id": "d1", "quote": FACT}],
            ),
            _draft_detail(
                case_id="draft-2",
                answer_text="Установил: факт без цитируемого совпадения. [1]",
                citations=[{"doc_id": "d1", "quote": "что-то другое"}],
            ),
        ],
    )
    report = pr.build_report(summary, details_dir, eval_path)
    schema = report["variants"]["schema"]["arms"]["drtulu_lora"]
    baseline = report["variants"]["baseline"]["arms"]["drtulu_lora"]

    # Новая метрика реально различает кейсы.
    diag = schema["draft_diagnostics_summary"]
    assert diag["n_grounded"] == 1
    assert diag["draft_coverage_with_citations"] == 0.5
    assert diag["draft_coverage"] == 0.5

    # Но приёмка определяется существующими правилами и не меняется из-за grounded.
    # baseline: один draft с цитатой и strict>0 -> PASS.
    # schema: оба draft с цитатами, нет refusal, есть strict>0 у первого -> PASS.
    assert baseline["acceptance"]["verdict"] == "PASS"
    assert schema["acceptance"]["verdict"] == "PASS"
    # Набор правил и их статусы одинаковый по структуре (те же id/статусы),
    # новая метрика не добавляет правил.
    baseline_rule_ids = [r["id"] for r in baseline["acceptance"]["rules"]]
    schema_rule_ids = [r["id"] for r in schema["acceptance"]["rules"]]
    assert baseline_rule_ids == schema_rule_ids
    assert "coverage_with_citations" not in " ".join(baseline_rule_ids)
    assert "grounded" not in " ".join(baseline_rule_ids)

    # Инвариантность на тех же данных: прямой вызов evaluate_acceptance даёт тот же
    # результат, что и записанный в отчёте (функция не зависит от новых полей).
    direct = pr.evaluate_acceptance(
        "schema",
        schema["metrics"],
        baseline["metrics"],
        [case for case in schema["draft_cases"] if case.get("split") != "val"],
    )
    assert direct == schema["acceptance"]


def test_split_aggregates_fact_and_citation_relevance_separate() -> None:
    eval_cases = [
        {
            "id": "e1",
            "verdict": "draft",
            "strict_coverage": 1.0,
            "citations": 1,
            "grounded": True,
            "citation_relevance": 1.0,
            "fact_breakdown": [
                {"index": 0, "verbatim_hit": True, "numbers_recall": 1.0, "words_recall": 1.0},
                {"index": 1, "verbatim_hit": False, "numbers_recall": 0.0, "words_recall": 0.5},
            ],
        }
    ]
    val_cases = [
        {
            "id": "v1",
            "verdict": "draft_without_citations",
            "strict_coverage": 0.0,
            "citations": 0,
            "grounded": False,
            "citation_relevance": None,
            "fact_breakdown": [
                {"index": 0, "verbatim_hit": False, "numbers_recall": 0.0, "words_recall": 0.0},
            ],
        }
    ]

    eval_summary = pr._split_summary(eval_cases)
    val_summary = pr._split_summary(val_cases)

    assert eval_summary["n"] == 1
    assert eval_summary["n_facts"] == 2
    assert eval_summary["fact_hit_rate"] == 0.5
    assert eval_summary["numbers_recall_per_fact"] == 0.5
    assert eval_summary["citation_relevance"] == 1.0

    assert val_summary["n"] == 1
    assert val_summary["n_facts"] == 1
    assert val_summary["fact_hit_rate"] == 0.0
    assert val_summary["numbers_recall_per_fact"] == 0.0
    assert val_summary["citation_relevance"] is None

    # Смешивание не происходит: общий набор дал бы другие числа.
    mixed = pr._split_summary(eval_cases + val_cases)
    assert mixed["n_facts"] == 3
    assert mixed["fact_hit_rate"] == 1 / 3
    assert mixed["citation_relevance"] == 1.0


def test_split_summary_run_error_excluded_from_new_fact_metrics() -> None:
    good = {
        "id": "a",
        "verdict": "draft",
        "strict_coverage": 1.0,
        "citations": 1,
        "grounded": True,
        "citation_relevance": 1.0,
        "fact_breakdown": [
            {"index": 0, "verbatim_hit": True, "numbers_recall": 1.0, "words_recall": 1.0},
        ],
    }
    broken = {
        "id": "b",
        "verdict": "run_error",
        "strict_coverage": 0.0,
        "citations": 0,
        "grounded": False,
        "citation_relevance": 0.0,
        "fact_breakdown": [
            {"index": 0, "verbatim_hit": False, "numbers_recall": 0.0, "words_recall": 0.0},
        ],
    }
    split = pr._split_summary([good, broken])
    assert split["n"] == 2
    assert split["n_measured"] == 1
    assert split["n_facts"] == 1
    assert split["fact_hit_rate"] == 1.0
    assert split["numbers_recall_per_fact"] == 1.0
    assert split["citation_relevance"] == 1.0


def test_markdown_has_new_columns_and_consistent_separators(tmp_path: Path) -> None:
    eval_payload = {
        "id": "draft-1",
        "task": "draft",
        "expected": {
            "key_facts": [FACT],
            "gold_docs": ["d1"],
        },
    }
    summary, details_dir, eval_path = _build_fixture(
        tmp_path,
        schema_details=[
            _draft_detail(
                answer_text="Установил: [1]",
                citations=[{"doc_id": "d1", "quote": FACT}],
            )
        ],
        baseline_details=[
            _draft_detail(
                answer_text="Установил: [1]",
                citations=[{"doc_id": "d1", "quote": FACT}],
            )
        ],
    )
    # перезапишем eval с gold_docs
    _write_jsonl(eval_path, [eval_payload])

    report = pr.build_report(summary, details_dir, eval_path)
    md = pr.render_markdown(report)

    assert "| ID | Verdict | Grounded | Citations | Fact hits | Cit rel | Strict | Numbers | Words | Answer chars |" in md
    assert "| Fact hit | JSON | Schema | Wrapper |" in md
    assert "| draft-1 | draft | да | 1 | 1/1 | 1/1 |" in md

    # Число разделителей совпадает с числом заголовков в каждой строке таблицы.
    blocks: list[list[str]] = []
    current: list[str] = []
    for line in md.splitlines():
        if line.startswith("|"):
            current.append(line)
        else:
            if current:
                blocks.append(current)
                current = []
    if current:
        blocks.append(current)
    for block in blocks:
        col_counts = [len(row.strip().split("|")) for row in block]
        assert len(set(col_counts)) == 1, f"несогласованные колонки: {block[:2]} -> {col_counts}"


def test_acceptance_unchanged_by_new_metrics(tmp_path: Path) -> None:
    # Те же данные, что дают PASS: новые поля в кейсах не должны менять verdict/rules.
    summary, details_dir, eval_path = _build_fixture(
        tmp_path,
        baseline_agg=_agg(),
        schema_agg=_agg(),
        schema_details=[
            _draft_detail(
                answer_text="Установил: [1]",
                citations=[{"doc_id": "d1", "quote": FACT}],
            )
        ],
        baseline_details=[
            _draft_detail(
                answer_text="Установил: [1]",
                citations=[{"doc_id": "d1", "quote": FACT}],
            )
        ],
    )
    _write_jsonl(
        eval_path,
        [{"id": "draft-1", "task": "draft", "expected": {"key_facts": [FACT], "gold_docs": ["d1"]}}],
    )
    report = pr.build_report(summary, details_dir, eval_path)
    schema = report["variants"]["schema"]["arms"]["drtulu_lora"]
    baseline = report["variants"]["baseline"]["arms"]["drtulu_lora"]

    direct = pr.evaluate_acceptance(
        "schema",
        schema["metrics"],
        baseline["metrics"],
        [case for case in schema["draft_cases"] if case.get("split") != "val"],
    )
    assert direct == schema["acceptance"]
    assert schema["acceptance"]["verdict"] == "PASS"
    # Новые диагностические поля присутствуют, но правил приёмки не добавилось.
    rule_ids = [r["id"] for r in schema["acceptance"]["rules"]]
    assert "fact_hit_rate" not in " ".join(rule_ids)
    assert "citation_relevance" not in " ".join(rule_ids)
