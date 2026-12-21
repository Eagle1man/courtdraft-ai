"""Детерминированный post-run отчёт по прогону v15 (A-E).

Объединяет v15_summary.json + results_details.jsonl + eval.jsonl в один
JSON/Markdown-отчёт с таблицей приёмки. Без сети, только stdlib.

Запуск:
    python scripts/kaggle/v15_eval/postrun_report.py \
        --summary artifacts/kaggle/v15_output/v15/v15_summary.json \
        --details-dir artifacts/kaggle/v15_output/v15 \
        --eval artifacts/eval_bundle/pilot_drtulu/eval.jsonl \
        --out artifacts/kaggle/v15_output/v15/postrun_report.json \
        --md  artifacts/kaggle/v15_output/v15/postrun_report.md
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

VARIANT_ORDER = ("baseline", "schema", "schema_example", "constrained", "evidence_pack")
CITATION_PRECISION_MIN = 0.5263


def _load_draft_diagnostics() -> Any:
    """Импорт draft_diagnostics.py по пути (без копирования логики)."""
    module_path = Path(__file__).resolve().parent / "draft_diagnostics.py"
    spec = importlib.util.spec_from_file_location("v15_draft_diagnostics", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Не удалось загрузить draft_diagnostics: {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _load_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise TypeError(f"Ожидался JSON-объект: {path}")
    return data


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line:
            continue
        value = json.loads(line)
        if isinstance(value, dict):
            rows.append(value)
    return rows


def _safe_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _safe_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _fmt_rate(value: float | None) -> str:
    if value is None:
        return "NO_DATA"
    return f"{value:.4f}"


def _fmt_pct(value: float | None) -> str:
    if value is None:
        return "NO_DATA"
    return f"{value * 100:.2f}%"


def _fmt_num(value: float | None) -> str:
    if value is None:
        return "NO_DATA"
    if value.is_integer():
        return str(int(value))
    return f"{value:.4f}"


def _get_nested(mapping: dict[str, Any], *keys: str) -> Any:
    current: Any = mapping
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _pick_metric(agg: dict[str, Any], content_key: str, *fallback_keys: str) -> float | None:
    # Сначала v15_content (новая схема), затем верхний уровень aggregate.
    value = _safe_float(_get_nested(agg, "v15_content", content_key))
    if value is not None:
        return value
    for key in (content_key, *fallback_keys):
        value = _safe_float(agg.get(key))
        if value is not None:
            return value
    return None


def _pick_format(agg: dict[str, Any], key: str) -> float | None:
    value = _safe_float(_get_nested(agg, "v15_format", key))
    if value is not None:
        return value
    return _safe_float(agg.get(key))


def extract_metrics(agg: dict[str, Any]) -> dict[str, Any]:
    """Нормализует метрики arm-агрегата из summary/results."""
    n = _safe_int(agg.get("n"))
    citation_ok = _safe_int(agg.get("citation_precision_ok"))
    citation_total = _safe_int(agg.get("citation_precision_total"))
    citation_rate = _pick_metric(agg, "citation_precision")
    if citation_rate is None and citation_ok is not None and citation_total:
        citation_rate = citation_ok / citation_total

    hallucination_avg = _pick_metric(agg, "hallucination_avg", "hallucination_count_avg")
    fact_recall = _pick_metric(agg, "fact_recall")
    link_accuracy = _pick_metric(agg, "link_accuracy")
    draft_coverage = _pick_metric(agg, "draft_coverage")
    refusal_on_negative = _pick_metric(agg, "refusal_on_negative")

    # При n=0 метрики считаем отсутствующими, а не нулевыми.
    if n == 0:
        fact_recall = None
        link_accuracy = None
        citation_rate = None
        hallucination_avg = None
        refusal_on_negative = None
        draft_coverage = None

    return {
        "n": n,
        "fact_recall": fact_recall,
        "link_accuracy": link_accuracy,
        "citation_precision": citation_rate,
        "citation_precision_ok": citation_ok,
        "citation_precision_total": citation_total,
        "hallucination_avg": hallucination_avg,
        "refusal_on_negative": refusal_on_negative,
        "draft_coverage": draft_coverage,
        "json_parse_rate": _pick_format(agg, "json_parse_rate"),
        "schema_valid_rate": _pick_format(agg, "schema_valid_rate"),
        "wrapper_compliance_rate": _pick_format(agg, "wrapper_compliance_rate"),
        "citation_source_valid_rate": _pick_format(agg, "citation_source_valid_rate"),
    }


def _metric_for_check(metrics: dict[str, Any], key: str) -> tuple[float | None, str]:
    value = _safe_float(metrics.get(key))
    return value, _fmt_rate(value)


def _metric_is_usable(metrics: dict[str, Any], key: str) -> bool:
    value = _safe_float(metrics.get(key))
    n = _safe_int(metrics.get("n"))
    if value is None:
        return False
    # Для rate-метрик n=0 означает отсутствие данных.
    if n == 0:
        return False
    # citation_precision без знаменателя не считаем валидной метрикой.
    if key == "citation_precision":
        total = _safe_int(metrics.get("citation_precision_total"))
        if total is None or total <= 0:
            return False
    # refusal_on_negative может быть None по смыслу; уже отсечено выше.
    return True


def _compare_rule(
    rule_id: str,
    title: str,
    *,
    passed: bool | None,
    actual: str,
    expected: str,
) -> dict[str, str]:
    status = "FAIL" if passed is None else "PASS" if passed else "FAIL"
    return {
        "id": rule_id,
        "title": title,
        "status": status,
        "actual": actual,
        "expected": expected,
    }


def evaluate_acceptance(
    variant: str,
    metrics: dict[str, Any],
    baseline_metrics: dict[str, Any] | None,
    draft_cases: list[dict[str, Any]],
) -> dict[str, Any]:
    rules: list[dict[str, str]] = []

    def add_numeric_rule(
        rule_id: str,
        title: str,
        key: str,
        *,
        comparator: str,
        threshold: float | None,
        threshold_label: str,
    ) -> None:
        value, actual = _metric_for_check(metrics, key)
        usable = _metric_is_usable(metrics, key) and value is not None
        if not usable or threshold is None:
            passed = None
            actual = "NO_DATA" if not usable else actual
        elif comparator == "==":
            passed = value == threshold
        elif comparator == ">=":
            passed = value >= threshold
        elif comparator == "<=":
            passed = value <= threshold
        else:
            raise ValueError(f"Неизвестный компаратор: {comparator}")
        rules.append(
            _compare_rule(
                rule_id,
                title,
                passed=passed,
                actual=actual,
                expected=f"{comparator} {threshold_label}",
            )
        )

    add_numeric_rule(
        "wrapper_compliance",
        "Wrapper compliance rate == 1.0",
        "wrapper_compliance_rate",
        comparator="==",
        threshold=1.0,
        threshold_label="1.0000",
    )

    baseline_parse = None
    baseline_schema = None
    baseline_halluc = None
    if baseline_metrics is not None:
        if _metric_is_usable(baseline_metrics, "json_parse_rate"):
            baseline_parse = _safe_float(baseline_metrics.get("json_parse_rate"))
        if _metric_is_usable(baseline_metrics, "schema_valid_rate"):
            baseline_schema = _safe_float(baseline_metrics.get("schema_valid_rate"))
        if _metric_is_usable(baseline_metrics, "hallucination_avg"):
            baseline_halluc = _safe_float(baseline_metrics.get("hallucination_avg"))

    add_numeric_rule(
        "json_parse_vs_baseline",
        "JSON parse rate >= baseline",
        "json_parse_rate",
        comparator=">=",
        threshold=baseline_parse,
        threshold_label=_fmt_rate(baseline_parse),
    )
    add_numeric_rule(
        "schema_valid_vs_baseline",
        "Schema valid rate >= baseline",
        "schema_valid_rate",
        comparator=">=",
        threshold=baseline_schema,
        threshold_label=_fmt_rate(baseline_schema),
    )
    add_numeric_rule(
        "citation_precision_min",
        "Citation precision >= 0.5263",
        "citation_precision",
        comparator=">=",
        threshold=CITATION_PRECISION_MIN,
        threshold_label=_fmt_rate(CITATION_PRECISION_MIN),
    )
    add_numeric_rule(
        "hallucination_vs_baseline",
        "Hallucination avg <= baseline",
        "hallucination_avg",
        comparator="<=",
        threshold=baseline_halluc,
        threshold_label=_fmt_rate(baseline_halluc),
    )

    # Draft-case rules.
    if not draft_cases:
        rules.append(
            _compare_rule(
                "draft_no_refusal_with_citations",
                "На draft нет refusal и есть citations",
                passed=None,
                actual="NO_DATA (draft-кейсы отсутствуют)",
                expected=">=1 draft-кейс, все draft, у каждого citations > 0",
            )
        )
        rules.append(
            _compare_rule(
                "strict_coverage_positive",
                "Strict coverage > 0 хотя бы на одном draft-кейсе",
                passed=None,
                actual="NO_DATA (draft-кейсы отсутствуют)",
                expected="> 0.0000",
            )
        )
    else:
        run_errors = [case for case in draft_cases if case.get("verdict") == "run_error"]
        measured = [case for case in draft_cases if case.get("verdict") != "run_error"]
        refusals = [case for case in measured if case.get("verdict") == "refusal"]
        no_citations = [case for case in measured if int(case.get("citations") or 0) <= 0]
        bad = []
        for case in refusals:
            bad.append(f"{case.get('id')}:refusal")
        for case in no_citations:
            marker = f"{case.get('id')}:no_citations"
            if marker not in bad:
                bad.append(marker)
        passed = not refusals and not no_citations
        actual = "ok" if passed else ", ".join(bad)
        rules.append(
            _compare_rule(
                "draft_no_refusal_with_citations",
                "На draft нет refusal и есть citations",
                passed=passed,
                actual=actual,
                expected="0 refusal и citations > 0 у каждого draft",
            )
        )

        # Сбой выполнения (OOM) делает кейс неизмеримым. Принимать такой прогон
        # нельзя: цифры по нему ничего не говорят о модели.
        run_error_ids = ", ".join(str(case.get("id")) for case in run_errors)
        rules.append(
            _compare_rule(
                "draft_run_errors",
                "Нет сбоев выполнения на draft",
                passed=not run_errors,
                actual="ok" if not run_errors else run_error_ids,
                expected="0 кейсов с generator_error",
            )
        )

        strict_values = [_safe_float(case.get("strict_coverage")) for case in draft_cases]
        known = [value for value in strict_values if value is not None]
        if not known:
            passed_cov = None
            actual_cov = "NO_DATA"
        else:
            passed_cov = any(value > 0.0 for value in known)
            actual_cov = _fmt_rate(max(known))
        rules.append(
            _compare_rule(
                "strict_coverage_positive",
                "Strict coverage > 0 хотя бы на одном draft-кейсе",
                passed=passed_cov,
                actual=actual_cov,
                expected="> 0.0000",
            )
        )

    verdict = "PASS" if rules and all(rule["status"] == "PASS" for rule in rules) else "FAIL"
    return {"verdict": verdict, "rules": rules}


def _iter_variant_arms(summary: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    """Возвращает (variant, arm, aggregate) в стабильном порядке."""
    runs = summary.get("runs")
    if not isinstance(runs, dict):
        return []
    items: list[tuple[str, str, dict[str, Any]]] = []
    seen: set[str] = set()

    def add_variant(variant: str) -> None:
        if variant in seen or variant not in runs:
            return
        seen.add(variant)
        run = runs.get(variant)
        if not isinstance(run, dict):
            return
        arms = run.get("arms")
        if not isinstance(arms, dict):
            return
        for arm_name, agg in arms.items():
            if isinstance(arm_name, str) and isinstance(agg, dict):
                items.append((variant, arm_name, agg))

    for variant in VARIANT_ORDER:
        add_variant(variant)
    for variant in sorted(name for name in runs if isinstance(name, str)):
        add_variant(variant)
    return items


def _resolve_details_path(details_dir: Path, variant: str) -> Path | None:
    candidates = [
        details_dir / f"v15_{variant}" / "results_details.jsonl",
        details_dir / variant / "results_details.jsonl",
    ]
    if details_dir.name in {f"v15_{variant}", variant}:
        candidates.append(details_dir / "results_details.jsonl")
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def _load_details_for_variant(
    details_dir: Path, variant: str
) -> tuple[list[dict[str, Any]], str | None]:
    path = _resolve_details_path(details_dir, variant)
    if path is None:
        return [], None
    return _load_jsonl(path), str(path)


def _collect_draft_cases(
    diagnostics: Any,
    details_rows: list[dict[str, Any]],
    eval_records: dict[str, dict[str, Any]],
    *,
    arm: str | None = None,
) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for record in details_rows:
        if record.get("task") != "draft":
            continue
        if arm is not None and record.get("arm") not in (None, arm):
            continue
        record_id = str(record.get("id") or "")
        eval_record = eval_records.get(record_id) or {}
        case = diagnostics.analyze_case(record, eval_records.get(record_id))
        case["split"] = str(eval_record.get("split") or "unknown")
        cases.append(case)
    cases.sort(key=lambda item: str(item.get("id") or ""))
    return cases


def _split_summary(cases: list[dict[str, Any]]) -> dict[str, Any]:
    """Покрытие и цитаты по подмножеству split. Пустое — NO_DATA, а не 0.

    Сбои выполнения (OOM и т.п.) исключаются из среднего: иначе инфраструктурный
    сбой засчитывается как «модель не нашла факт».
    """
    if not cases:
        return {
            "n": 0,
            "coverage": None,
            "coverage_with_citations": None,
            "with_citations": 0,
            "refusals": 0,
            "run_errors": 0,
            "n_grounded": 0,
            "fact_hit_rate": None,
            "numbers_recall_per_fact": None,
            "citation_relevance": None,
            "n_facts": 0,
        }
    measured = [case for case in cases if case.get("verdict") != "run_error"]
    measured_n = len(measured)
    values = [_safe_float(case.get("strict_coverage")) for case in measured]
    known = [value for value in values if value is not None]
    # coverage_with_citations: строгий coverage считается только когда есть
    # citations; без citations вклад 0.0. Знаменатель — измеримые (без run_error),
    # тот же, что у coverage/diagnostics.summarize.
    grounded_contributions = [
        (float(case.get("strict_coverage") or 0.0) if int(case.get("citations") or 0) > 0 else 0.0)
        for case in measured
    ]

    # Пофактовые агрегаты (F): только измеримые кейсы, run_error исключён.
    # Новые метрики НЕ участвуют в приёмке (acceptance) и не меняют PASS/FAIL.
    fact_rows: list[dict[str, Any]] = []
    for case in measured:
        breakdown = case.get("fact_breakdown")
        if isinstance(breakdown, list):
            for item in breakdown:
                if isinstance(item, dict):
                    fact_rows.append(item)
    n_facts = len(fact_rows)
    citation_relevance_values = [
        float(case["citation_relevance"])
        for case in measured
        if case.get("citation_relevance") is not None
    ]

    return {
        "n": len(cases),
        "n_measured": measured_n,
        "coverage": (sum(known) / len(known)) if known else None,
        "coverage_with_citations": (
            (sum(grounded_contributions) / measured_n) if measured_n else None
        ),
        "with_citations": sum(1 for case in measured if int(case.get("citations") or 0) > 0),
        "refusals": sum(1 for case in measured if case.get("verdict") == "refusal"),
        "run_errors": len(cases) - len(measured),
        "n_grounded": sum(1 for case in measured if bool(case.get("grounded"))),
        "fact_hit_rate": (
            sum(1 for row in fact_rows if bool(row.get("verbatim_hit"))) / n_facts
            if n_facts
            else None
        ),
        "numbers_recall_per_fact": (
            sum(float(row.get("numbers_recall") or 0.0) for row in fact_rows) / n_facts
            if n_facts
            else None
        ),
        "citation_relevance": (
            sum(citation_relevance_values) / len(citation_relevance_values)
            if citation_relevance_values
            else None
        ),
        "n_facts": n_facts,
    }


def _citation_precision_display(metrics: dict[str, Any]) -> str:
    ok = _safe_int(metrics.get("citation_precision_ok"))
    total = _safe_int(metrics.get("citation_precision_total"))
    rate = _safe_float(metrics.get("citation_precision"))
    if ok is None or total is None or total <= 0 or rate is None:
        return "NO_DATA"
    return f"{ok}/{total} ({_fmt_pct(rate)})"


def _metrics_display(metrics: dict[str, Any]) -> dict[str, str]:
    return {
        "n": "NO_DATA" if _safe_int(metrics.get("n")) is None else str(metrics["n"]),
        "fact_recall": _fmt_pct(_safe_float(metrics.get("fact_recall"))),
        "link_accuracy": _fmt_pct(_safe_float(metrics.get("link_accuracy"))),
        "citation_precision": _citation_precision_display(metrics),
        "hallucination_avg": _fmt_num(_safe_float(metrics.get("hallucination_avg"))),
        "refusal_on_negative": _fmt_pct(_safe_float(metrics.get("refusal_on_negative"))),
        "draft_coverage": _fmt_pct(_safe_float(metrics.get("draft_coverage"))),
        "json_parse_rate": _fmt_pct(_safe_float(metrics.get("json_parse_rate"))),
        "schema_valid_rate": _fmt_pct(_safe_float(metrics.get("schema_valid_rate"))),
        "wrapper_compliance_rate": _fmt_pct(_safe_float(metrics.get("wrapper_compliance_rate"))),
    }


def build_report(
    summary_path: Path,
    details_dir: Path,
    eval_path: Path,
) -> dict[str, Any]:
    diagnostics = _load_draft_diagnostics()
    summary = _load_json(summary_path)
    eval_records = diagnostics.load_eval_records(eval_path)
    variant_arms = _iter_variant_arms(summary)

    # Базовая метрика для сравнения: вариант baseline, тот же arm если есть.
    baseline_by_arm: dict[str, dict[str, Any]] = {}
    for variant, arm, agg in variant_arms:
        if variant == "baseline" and arm not in baseline_by_arm:
            baseline_by_arm[arm] = extract_metrics(agg)

    variants_out: dict[str, Any] = {}
    details_cache: dict[str, tuple[list[dict[str, Any]], str | None]] = {}
    acceptance_rows: list[dict[str, str]] = []

    for variant, arm, agg in variant_arms:
        if variant not in details_cache:
            details_cache[variant] = _load_details_for_variant(details_dir, variant)
        detail_rows, detail_path = details_cache[variant]
        metrics = extract_metrics(agg)
        draft_cases = _collect_draft_cases(diagnostics, detail_rows, eval_records, arm=arm)
        # Приёмка — только по eval-split. val-кейсы информативны, но их статус
        # относительно обучения не подтверждён, смешивать нельзя.
        eval_cases = [case for case in draft_cases if case.get("split") != "val"]
        val_cases = [case for case in draft_cases if case.get("split") == "val"]
        acceptance_cases = eval_cases or draft_cases
        baseline_metrics = baseline_by_arm.get(arm) or (
            next(iter(baseline_by_arm.values())) if baseline_by_arm else None
        )
        acceptance = evaluate_acceptance(variant, metrics, baseline_metrics, acceptance_cases)

        # Диагностическая сводка по draft-кейсам (в т.ч. coverage с опорой на
        # citations). Используется только для отображения в отчёте.
        # ВАЖНО: новые метрики НЕ добавляются в правила приёмки (acceptance) и
        # не меняют PASS/FAIL. Прогон v5/v6 фиксируется по исходной приёмке;
        # менять критерии задним числом нельзя.
        draft_diagnostics_summary = diagnostics.summarize(draft_cases)

        variants_out.setdefault(variant, {"arms": {}})
        variants_out[variant]["arms"][arm] = {
            "metrics": metrics,
            "metrics_display": _metrics_display(metrics),
            "draft_diagnostics_summary": draft_diagnostics_summary,
            "details_path": detail_path,
            "draft_cases": draft_cases,
            "draft_case_count": len(draft_cases),
            "draft_by_split": {
                "eval": _split_summary(eval_cases),
                "val": _split_summary(val_cases),
            },
            "acceptance": acceptance,
        }
        acceptance_rows.append(
            {
                "variant": variant,
                "arm": arm,
                "verdict": acceptance["verdict"],
                "draft_cases": str(len(draft_cases)),
            }
        )

    return {
        "summary_path": str(summary_path),
        "details_dir": str(details_dir),
        "eval_path": str(eval_path),
        "baseline_variant": "baseline",
        "citation_precision_min": CITATION_PRECISION_MIN,
        "variants": variants_out,
        "acceptance_table": acceptance_rows,
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = [
        "# v15 post-run report",
        "",
        f"- summary: `{report.get('summary_path', '')}`",
        f"- details_dir: `{report.get('details_dir', '')}`",
        f"- eval: `{report.get('eval_path', '')}`",
        "",
        "## Acceptance",
        "",
        "| Variant | Arm | Verdict | Draft cases |",
        "|---|---|---|---:|",
    ]

    acceptance_rows = report.get("acceptance_table")
    if isinstance(acceptance_rows, list) and acceptance_rows:
        for row in acceptance_rows:
            if not isinstance(row, dict):
                continue
            lines.append(
                f"| {row.get('variant', '')} | {row.get('arm', '')} | "
                f"{row.get('verdict', '')} | {row.get('draft_cases', '0')} |"
            )
    else:
        lines.append("| (none) | (none) | NO_DATA | 0 |")

    lines += [
        "",
        "## Metrics",
        "",
        "| Variant | Arm | N | Fact recall | Link acc | Citation precision "
        "| Halluc avg | Refusal neg | Draft cov | Cov+cit | Fact hit | JSON | Schema | Wrapper |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]

    variants = report.get("variants")
    if isinstance(variants, dict):
        for variant in VARIANT_ORDER + tuple(sorted(k for k in variants if k not in VARIANT_ORDER)):
            variant_data = variants.get(variant)
            if not isinstance(variant_data, dict):
                continue
            arms = variant_data.get("arms")
            if not isinstance(arms, dict):
                continue
            for arm, data in arms.items():
                if not isinstance(data, dict):
                    continue
                m = data.get("metrics_display")
                if not isinstance(m, dict):
                    m = _metrics_display({})
                diag = data.get("draft_diagnostics_summary")
                cov_cit = (
                    _safe_float(diag.get("draft_coverage_with_citations"))
                    if isinstance(diag, dict)
                    else None
                )
                fact_hit = (
                    _safe_float(diag.get("fact_hit_rate"))
                    if isinstance(diag, dict)
                    else None
                )
                lines.append(
                    "| "
                    + " | ".join(
                        [
                            str(variant),
                            str(arm),
                            str(m.get("n", "NO_DATA")),
                            str(m.get("fact_recall", "NO_DATA")),
                            str(m.get("link_accuracy", "NO_DATA")),
                            str(m.get("citation_precision", "NO_DATA")),
                            str(m.get("hallucination_avg", "NO_DATA")),
                            str(m.get("refusal_on_negative", "NO_DATA")),
                            str(m.get("draft_coverage", "NO_DATA")),
                            _fmt_pct(cov_cit),
                            _fmt_pct(fact_hit),
                            str(m.get("json_parse_rate", "NO_DATA")),
                            str(m.get("schema_valid_rate", "NO_DATA")),
                            str(m.get("wrapper_compliance_rate", "NO_DATA")),
                        ]
                    )
                    + " |"
                )

    lines += ["", "## Acceptance rules", ""]
    if isinstance(variants, dict):
        for variant in VARIANT_ORDER + tuple(sorted(k for k in variants if k not in VARIANT_ORDER)):
            variant_data = variants.get(variant)
            if not isinstance(variant_data, dict):
                continue
            arms = variant_data.get("arms")
            if not isinstance(arms, dict):
                continue
            for arm, data in arms.items():
                if not isinstance(data, dict):
                    continue
                acceptance = data.get("acceptance")
                if not isinstance(acceptance, dict):
                    continue
                lines.append(f"### {variant} / {arm}: {acceptance.get('verdict', 'FAIL')}")
                lines.append("")
                lines.append("| Rule | Status | Actual | Expected |")
                lines.append("|---|---|---|---|")
                rules = acceptance.get("rules")
                if isinstance(rules, list):
                    for rule in rules:
                        if not isinstance(rule, dict):
                            continue
                        lines.append(
                            f"| {rule.get('title', '')} | {rule.get('status', '')} | "
                            f"{rule.get('actual', '')} | {rule.get('expected', '')} |"
                        )
                lines.append("")

    lines += ["## Draft cases", ""]
    if isinstance(variants, dict):
        for variant in VARIANT_ORDER + tuple(sorted(k for k in variants if k not in VARIANT_ORDER)):
            variant_data = variants.get(variant)
            if not isinstance(variant_data, dict):
                continue
            arms = variant_data.get("arms")
            if not isinstance(arms, dict):
                continue
            for arm, data in arms.items():
                if not isinstance(data, dict):
                    continue
                lines.append(f"### {variant} / {arm}")
                lines.append("")
                cases = data.get("draft_cases")
                if not isinstance(cases, list) or not cases:
                    lines.append("NO_DATA (draft-кейсы отсутствуют)")
                    lines.append("")
                    continue
                lines.append(
                    "| ID | Verdict | Grounded | Citations | Fact hits | Cit rel "
                    "| Strict | Numbers | Words | Answer chars |"
                )
                lines.append("|---|---|---|---:|---:|---:|---:|---:|---:|---:|")
                for case in cases:
                    if not isinstance(case, dict):
                        continue
                    grounded_display = "да" if case.get("grounded") else "нет"
                    hits = _safe_int(case.get("key_fact_hits"))
                    facts_n = _safe_int(case.get("key_facts"))
                    fact_hits_display = (
                        f"{hits}/{facts_n}" if hits is not None and facts_n is not None else "-"
                    )
                    cit_hits = _safe_int(case.get("citation_doc_hits"))
                    cit_total = _safe_int(case.get("citation_doc_total"))
                    cit_rel = case.get("citation_relevance")
                    if cit_rel is None or cit_hits is None or cit_total is None:
                        cit_rel_display = "-"
                    else:
                        cit_rel_display = f"{cit_hits}/{cit_total}"
                    lines.append(
                        "| "
                        + " | ".join(
                            [
                                str(case.get("id", "")),
                                str(case.get("verdict", "")),
                                grounded_display,
                                str(case.get("citations", 0)),
                                fact_hits_display,
                                cit_rel_display,
                                _fmt_rate(_safe_float(case.get("strict_coverage"))),
                                _fmt_rate(_safe_float(case.get("numbers_recall"))),
                                _fmt_rate(_safe_float(case.get("words_recall"))),
                                str(case.get("answer_chars", 0)),
                            ]
                        )
                        + " |"
                    )
                lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Post-run отчёт по v15 A-E")
    parser.add_argument("--summary", required=True, help="Путь к v15_summary.json")
    parser.add_argument(
        "--details-dir",
        required=True,
        help="Каталог с v15_<variant>/results_details.jsonl",
    )
    parser.add_argument("--eval", required=True, help="Путь к eval.jsonl (expected.key_facts)")
    parser.add_argument("--out", default=None, help="Куда записать JSON-отчёт")
    parser.add_argument("--md", default=None, help="Куда записать Markdown-отчёт")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    report = build_report(Path(args.summary), Path(args.details_dir), Path(args.eval))

    json_payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    md_payload = render_markdown(report)

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json_payload, encoding="utf-8")
    if args.md:
        md_path = Path(args.md)
        md_path.parent.mkdir(parents=True, exist_ok=True)
        md_path.write_text(md_payload, encoding="utf-8")

    print(json_payload, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


