"""Сравнение двух прогонов v15 по postrun.json и (опционально) results_details.jsonl.

Инструмент сравнивает base и candidate прогоны, считает дельты метрик,
классифицирует изменения draft-кейсов, проверяет split eval/val и
контрольные правила из V15_REGRESSION_GUARD.md.

Выход:
  - JSON-отчёт (--out)
  - Markdown-отчёт (--md)

Коды статуса правила: PASS | FAIL | NO_DATA.
Итоговый verdict:
  - FAIL, если есть хоть один FAIL;
  - PASS, если есть хотя бы один PASS и нет NO_DATA среди обязательных правил;
  - иначе NO_DATA.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

# Порог из docs/evaluation/V15_REGRESSION_GUARD.md (baseline A = 0.5263).
CITATION_PRECISION_MIN: float = 0.5263

# Метрики, по которым считаем относительную дельту (доли/средние в [0, +inf)).
RELATIVE_DELTA_METRICS: set[str] = {
    "fact_recall",
    "link_accuracy",
    "citation_precision",
    "hallucination_avg",
    "refusal_on_negative",
    "draft_coverage",
    "json_parse_rate",
    "schema_valid_rate",
    "wrapper_compliance_rate",
    "citation_source_valid_rate",
}

# Диагностические метрики draft (информационные, НЕ влияют на verdict/приёмку).
# Источник: arm["draft_diagnostics_summary"] из postrun.json.
# Старые прогоны этого поля не содержат => NO_DATA, не 0.
DRAFT_DIAGNOSTIC_METRICS: list[str] = [
    "draft_coverage",
    "draft_coverage_with_citations",
    "fact_hit_rate",
    "numbers_recall_per_fact",
    "citation_relevance",
    "n_facts",
    "n_grounded",
]

# Диагностика по split (arm["draft_by_split"][eval|val]).
# Имена coverage/coverage_with_citations отличаются от summary (draft_coverage/...).
DRAFT_SPLIT_DIAGNOSTIC_METRICS: list[str] = [
    "coverage",
    "coverage_with_citations",
    "fact_hit_rate",
    "numbers_recall_per_fact",
    "citation_relevance",
    "n_facts",
    "n_grounded",
]

# Порядок метрик в отчёте (остальные добавляются в хвост по алфавиту).
METRIC_ORDER: list[str] = [
    "n",
    "fact_recall",
    "link_accuracy",
    "citation_precision",
    "citation_precision_ok",
    "citation_precision_total",
    "hallucination_avg",
    "refusal_on_negative",
    "draft_coverage",
    "json_parse_rate",
    "schema_valid_rate",
    "wrapper_compliance_rate",
    "citation_source_valid_rate",
]


def _is_number(value: Any) -> bool:
    """Проверяет, что значение — число (но не bool)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _to_float(value: Any) -> float | None:
    """Преобразует числовое значение в float, иначе None."""
    if not _is_number(value):
        return None
    result = float(value)
    if math.isnan(result) or math.isinf(result):
        return None
    return result

def load_json(path: Path) -> dict[str, Any]:
    """Читает JSON-объект из файла."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Ожидался JSON-объект: {path}")
    return data


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    """Читает JSONL-файл, пропуская пустые строки."""
    records: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        if isinstance(record, dict):
            records.append(record)
    return records


def load_eval_split_map(eval_path: Path) -> dict[str, str]:
    """Строит отображение id -> split для draft-записей из eval.jsonl."""
    split_map: dict[str, str] = {}
    for record in load_jsonl(eval_path):
        if record.get("task") != "draft":
            continue
        record_id = record.get("id")
        split = record.get("split")
        if isinstance(record_id, str) and isinstance(split, str):
            split_map[record_id] = split
    return split_map


def find_details_file(details_dir: Path, variant: str) -> Path | None:
    """Ищет results_details.jsonl для варианта в каталоге деталей.

    Поддерживаемые раскладки:
      <dir>/v15_<variant>/results_details.jsonl
      <dir>/<variant>/results_details.jsonl
      <dir>/results_details.jsonl (если вариант один/имя совпадает)
    """
    candidates = [
        details_dir / f"v15_{variant}" / "results_details.jsonl",
        details_dir / variant / "results_details.jsonl",
        details_dir / "results_details.jsonl",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def load_details_by_id(details_dir: Path, variant: str) -> dict[str, dict[str, Any]] | None:
    """Загружает details-записи варианта, индексированные по id."""
    path = find_details_file(details_dir, variant)
    if path is None:
        return None
    records: dict[str, dict[str, Any]] = {}
    for record in load_jsonl(path):
        record_id = record.get("id")
        if isinstance(record_id, str):
            records[record_id] = record
    return records


def get_arm_entry(postrun: dict[str, Any], variant: str, arm: str) -> dict[str, Any] | None:
    """Возвращает запись arm из postrun для заданного variant/arm."""
    variants = postrun.get("variants")
    if not isinstance(variants, dict):
        return None
    variant_entry = variants.get(variant)
    if not isinstance(variant_entry, dict):
        return None
    arms = variant_entry.get("arms")
    if not isinstance(arms, dict):
        return None
    arm_entry = arms.get(arm)
    if not isinstance(arm_entry, dict):
        return None
    return arm_entry

def collect_metric_names(*metric_dicts: dict[str, Any] | None) -> list[str]:
    """Собирает упорядоченный список имён метрик из нескольких словарей."""
    seen: set[str] = set()
    names: list[str] = []
    for name in METRIC_ORDER:
        present = any(isinstance(m, dict) and name in m for m in metric_dicts)
        if present:
            names.append(name)
            seen.add(name)
    extras: list[str] = []
    for metrics in metric_dicts:
        if not isinstance(metrics, dict):
            continue
        for name in metrics:
            if name not in seen:
                extras.append(name)
                seen.add(name)
    names.extend(sorted(extras))
    return names


def compute_metric_delta(base_value: Any, candidate_value: Any) -> dict[str, Any]:
    """Считает дельту метрики. Отсутствие/нечисло -> NO_DATA для значения."""
    base_num = _to_float(base_value)
    cand_num = _to_float(candidate_value)
    base_present = _is_number(base_value)
    cand_present = _is_number(candidate_value)

    delta_abs: float | None = None
    delta_rel: float | None = None
    if base_num is not None and cand_num is not None:
        delta_abs = cand_num - base_num
        if base_num != 0.0:
            delta_rel = delta_abs / abs(base_num)

    status = "OK"
    if not base_present or not cand_present:
        status = "NO_DATA"

    return {
        "base": base_num if base_present else None,
        "candidate": cand_num if cand_present else None,
        "delta_abs": delta_abs,
        "delta_rel": delta_rel,
        "status": status,
        "base_raw_present": base_present,
        "candidate_raw_present": cand_present,
    }


def compare_metrics(
    base_metrics: dict[str, Any] | None,
    candidate_metrics: dict[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    """Сравнивает словари метрик base/candidate."""
    names = collect_metric_names(base_metrics, candidate_metrics)
    result: dict[str, dict[str, Any]] = {}
    for name in names:
        base_value = base_metrics.get(name) if isinstance(base_metrics, dict) else None
        cand_value = candidate_metrics.get(name) if isinstance(candidate_metrics, dict) else None
        result[name] = compute_metric_delta(base_value, cand_value)
    return result


def _get_dict(value: Any) -> dict[str, Any] | None:
    """Возвращает dict, если значение — словарь, иначе None."""
    return value if isinstance(value, dict) else None


def compare_draft_diagnostics(
    base_arm: dict[str, Any] | None,
    cand_arm: dict[str, Any] | None,
) -> dict[str, Any]:
    """Сравнивает draft_diagnostics_summary base/candidate.

    Информационная секция: НЕ влияет на verdict и контрольные правила.
    Отсутствующая сторона/метрика => NO_DATA (не 0), чтобы не маскировать
    отсутствие данных.
    """
    base_summary = (
        _get_dict(base_arm.get("draft_diagnostics_summary"))
        if isinstance(base_arm, dict)
        else None
    )
    cand_summary = (
        _get_dict(cand_arm.get("draft_diagnostics_summary"))
        if isinstance(cand_arm, dict)
        else None
    )

    base_present = base_summary is not None
    cand_present = cand_summary is not None

    metrics: dict[str, dict[str, Any]] = {}
    for name in DRAFT_DIAGNOSTIC_METRICS:
        base_value = base_summary.get(name) if isinstance(base_summary, dict) else None
        cand_value = cand_summary.get(name) if isinstance(cand_summary, dict) else None
        metrics[name] = compute_metric_delta(base_value, cand_value)

    if not base_present and not cand_present:
        status = "NO_DATA"
        reason = "draft_diagnostics_summary отсутствует в base и candidate (старый postrun)"
    elif not base_present:
        status = "NO_DATA"
        reason = "draft_diagnostics_summary отсутствует в base (старый postrun)"
    elif not cand_present:
        status = "NO_DATA"
        reason = "draft_diagnostics_summary отсутствует в candidate (старый postrun)"
    else:
        # Секция есть с обеих сторон; отдельные метрики могут быть NO_DATA.
        has_any_no_data = any(m.get("status") == "NO_DATA" for m in metrics.values())
        status = "NO_DATA" if has_any_no_data else "OK"
        reason = None

    return {
        "status": status,
        "reason": reason,
        "base_present": base_present,
        "candidate_present": cand_present,
        "metrics": metrics,
    }


def compare_draft_diagnostics_by_split(
    base_arm: dict[str, Any] | None,
    cand_arm: dict[str, Any] | None,
) -> dict[str, Any]:
    """Сравнивает draft_by_split (eval/val) по диагностическим метрикам.

    Информационная секция: НЕ влияет на verdict и контрольные правила.
    Сплиты не смешиваются: eval и val считаются и отображаются раздельно.
    """
    base_by_split = (
        _get_dict(base_arm.get("draft_by_split")) if isinstance(base_arm, dict) else None
    )
    cand_by_split = (
        _get_dict(cand_arm.get("draft_by_split")) if isinstance(cand_arm, dict) else None
    )

    base_present = base_by_split is not None
    cand_present = cand_by_split is not None

    # Стабильный порядок: eval, val, затем остальные (на будущее).
    split_names: list[str] = []
    seen: set[str] = set()
    for name in ("eval", "val"):
        if (isinstance(base_by_split, dict) and name in base_by_split) or (
            isinstance(cand_by_split, dict) and name in cand_by_split
        ):
            split_names.append(name)
            seen.add(name)
    for source in (base_by_split, cand_by_split):
        if not isinstance(source, dict):
            continue
        for name in source:
            if isinstance(name, str) and name not in seen:
                split_names.append(name)
                seen.add(name)
    for name in ("eval", "val"):
        if name not in seen:
            split_names.append(name)
            seen.add(name)

    splits: dict[str, Any] = {}
    for split_name in split_names:
        base_split = (
            _get_dict(base_by_split.get(split_name))
            if isinstance(base_by_split, dict)
            else None
        )
        cand_split = (
            _get_dict(cand_by_split.get(split_name))
            if isinstance(cand_by_split, dict)
            else None
        )
        split_base_present = base_split is not None
        split_cand_present = cand_split is not None

        metrics: dict[str, dict[str, Any]] = {}
        for name in DRAFT_SPLIT_DIAGNOSTIC_METRICS:
            base_value = base_split.get(name) if isinstance(base_split, dict) else None
            cand_value = cand_split.get(name) if isinstance(cand_split, dict) else None
            metrics[name] = compute_metric_delta(base_value, cand_value)

        if not split_base_present and not split_cand_present:
            split_status = "NO_DATA"
            split_reason = f"split '{split_name}' отсутствует в base и candidate"
        elif not split_base_present:
            split_status = "NO_DATA"
            split_reason = f"split '{split_name}' отсутствует в base"
        elif not split_cand_present:
            split_status = "NO_DATA"
            split_reason = f"split '{split_name}' отсутствует в candidate"
        else:
            has_any_no_data = any(m.get("status") == "NO_DATA" for m in metrics.values())
            # Нет ни одной числовой метрики => NO_DATA (старый postrun без новых полей).
            has_any_ok = any(m.get("status") == "OK" for m in metrics.values())
            if not has_any_ok:
                split_status = "NO_DATA"
                split_reason = "нет диагностических метрик в split (старый postrun)"
            elif has_any_no_data:
                split_status = "NO_DATA"
                split_reason = "часть диагностических метрик отсутствует"
            else:
                split_status = "OK"
                split_reason = None

        splits[split_name] = {
            "status": split_status,
            "reason": split_reason,
            "base_present": split_base_present,
            "candidate_present": split_cand_present,
            "metrics": metrics,
        }

    if not base_present and not cand_present:
        status = "NO_DATA"
        reason = "draft_by_split отсутствует в base и candidate (старый postrun)"
    elif not base_present:
        status = "NO_DATA"
        reason = "draft_by_split отсутствует в base (старый postrun)"
    elif not cand_present:
        status = "NO_DATA"
        reason = "draft_by_split отсутствует в candidate (старый postrun)"
    else:
        all_ok = bool(splits) and all(s.get("status") == "OK" for s in splits.values())
        status = "OK" if all_ok else "NO_DATA"
        reason = None if all_ok else "есть сплиты с NO_DATA/отсутствующими метриками"

    return {
        "status": status,
        "reason": reason,
        "base_present": base_present,
        "candidate_present": cand_present,
        "splits": splits,
    }


def index_draft_cases(arm_entry: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Индексирует draft_cases по id."""
    result: dict[str, dict[str, Any]] = {}
    if not isinstance(arm_entry, dict):
        return result
    cases = arm_entry.get("draft_cases")
    if not isinstance(cases, list):
        return result
    for case in cases:
        if not isinstance(case, dict):
            continue
        case_id = case.get("id")
        if isinstance(case_id, str):
            result[case_id] = case
    return result


def _case_field(case: dict[str, Any] | None, name: str) -> Any:
    if case is None:
        return None
    return case.get(name)


def _case_is_run_error(case: dict[str, Any] | None) -> bool:
    if case is None:
        return False
    return case.get("verdict") == "run_error" or case.get("run_error") is True


def _case_is_refusal(case: dict[str, Any] | None) -> bool:
    if case is None:
        return False
    return case.get("verdict") == "refusal" or case.get("refusal") is True


def _case_has_citations(case: dict[str, Any] | None) -> bool:
    if case is None:
        return False
    citations = case.get("citations")
    return isinstance(citations, int) and citations > 0


def _case_coverage(case: dict[str, Any] | None) -> float | None:
    if case is None:
        return None
    return _to_float(case.get("strict_coverage"))


def classify_draft_change(
    base_case: dict[str, Any] | None,
    cand_case: dict[str, Any] | None,
) -> str:
    """Классифицирует изменение draft-кейса: improved/regressed/unchanged/added/removed."""
    if base_case is None and cand_case is not None:
        return "added"
    if base_case is not None and cand_case is None:
        return "removed"

    base_cov = _case_coverage(base_case)
    cand_cov = _case_coverage(cand_case)
    base_cit = _case_field(base_case, "citations")
    cand_cit = _case_field(cand_case, "citations")
    cand_cit_int = cand_cit if isinstance(cand_cit, int) and not isinstance(cand_cit, bool) else 0

    # Регресс: покрытие упало или появился refusal/run_error.
    coverage_fell = (
        base_cov is not None and cand_cov is not None and cand_cov < base_cov
    )
    became_refusal = (not _case_is_refusal(base_case)) and _case_is_refusal(cand_case)
    became_run_error = (not _case_is_run_error(base_case)) and _case_is_run_error(cand_case)
    # Явный регресс из правила: было coverage>0 и citations>0,
    # стало refusal/run_error/no_citations.
    base_good = (base_cov is not None and base_cov > 0.0) and _case_has_citations(base_case)
    cand_bad = (
        _case_is_refusal(cand_case)
        or _case_is_run_error(cand_case)
        or not _case_has_citations(cand_case)
    )
    lost_good = base_good and cand_bad

    if coverage_fell or became_refusal or became_run_error or lost_good:
        return "regressed"

    # Улучшение: покрытие выросло и citations > 0.
    coverage_grew = (
        base_cov is not None and cand_cov is not None and cand_cov > base_cov
    )
    if coverage_grew and cand_cit_int > 0:
        return "improved"

    # Также считаем улучшением исчезновение refusal/run_error при неухудшении покрытия.
    was_bad = _case_is_refusal(base_case) or _case_is_run_error(base_case)
    now_ok = not _case_is_refusal(cand_case) and not _case_is_run_error(cand_case)
    if was_bad and now_ok:
        return "improved"

    # Если покрытие выросло, но citations == 0 — это не улучшение по критерию,
    # но и не регресс; помечаем как changed-but-not-improved через unchanged bucket
    # только если реально ничего не поменялось. Иначе оставляем unchanged.
    same_verdict = _case_field(base_case, "verdict") == _case_field(cand_case, "verdict")
    same_cov = base_cov == cand_cov
    same_cit = base_cit == cand_cit
    if same_verdict and same_cov and same_cit:
        return "unchanged"

    # Иное изменение без явного улучшения/регресса — не маскируем, относим к unchanged
    # только по смыслу "не регресс и не улучшение по критерию"; для прозрачности
    # сохраняем как unchanged_with_diff.
    return "unchanged"

def compare_draft_cases(
    base_arm: dict[str, Any] | None,
    cand_arm: dict[str, Any] | None,
    split_map: dict[str, str] | None,
) -> dict[str, Any]:
    """Сравнивает draft-кейсы по id и строит агрегаты."""
    base_cases = index_draft_cases(base_arm)
    cand_cases = index_draft_cases(cand_arm)
    all_ids = sorted(set(base_cases) | set(cand_cases))

    changes: list[dict[str, Any]] = []
    improved: list[str] = []
    regressed: list[str] = []
    unchanged: list[str] = []

    for case_id in all_ids:
        base_case = base_cases.get(case_id)
        cand_case = cand_cases.get(case_id)
        split = None
        if split_map is not None:
            split = split_map.get(case_id)
        # Если split не из eval, пробуем взять из самих кейсов.
        if split is None:
            split = _case_field(cand_case, "split") or _case_field(base_case, "split")
            if not isinstance(split, str):
                split = None

        status = classify_draft_change(base_case, cand_case)
        entry = {
            "id": case_id,
            "split": split,
            "status": status,
            "base": {
                "verdict": _case_field(base_case, "verdict"),
                "strict_coverage": _case_coverage(base_case),
                "citations": _case_field(base_case, "citations"),
            },
            "candidate": {
                "verdict": _case_field(cand_case, "verdict"),
                "strict_coverage": _case_coverage(cand_case),
                "citations": _case_field(cand_case, "citations"),
            },
        }
        changes.append(entry)
        if status in ("improved", "added"):
            # added без регресса не считаем improved по смыслу "coverage вырос";
            # но отдельно не теряем. Классифицируем added как improved только если
            # он не refusal/run_error и имеет citations>0 и coverage>0.
            if status == "added":
                cand_cov = _case_coverage(cand_case)
                if cand_cov is not None and cand_cov > 0 and _case_has_citations(cand_case):
                    improved.append(case_id)
                elif _case_is_refusal(cand_case) or _case_is_run_error(cand_case):
                    regressed.append(case_id)
                else:
                    unchanged.append(case_id)
            else:
                improved.append(case_id)
        elif status in ("regressed", "removed"):
            regressed.append(case_id)
        else:
            unchanged.append(case_id)

    split_aggregates = build_split_aggregates(changes)

    return {
        "changes": changes,
        "improved": improved,
        "regressed": regressed,
        "unchanged": unchanged,
        "counts": {
            "total": len(changes),
            "improved": len(improved),
            "regressed": len(regressed),
            "unchanged": len(unchanged),
        },
        "split_aggregates": split_aggregates,
    }

def _empty_split_agg() -> dict[str, Any]:
    return {
        "n": 0,
        "base_coverage_avg": None,
        "candidate_coverage_avg": None,
        "base_with_citations": 0,
        "candidate_with_citations": 0,
        "base_refusals": 0,
        "candidate_refusals": 0,
        "base_run_errors": 0,
        "candidate_run_errors": 0,
        "improved": 0,
        "regressed": 0,
        "unchanged": 0,
    }


def _finalize_split_agg(
    agg: dict[str, Any],
    cov_base: list[float],
    cov_cand: list[float],
) -> dict[str, Any]:
    agg["base_coverage_avg"] = (sum(cov_base) / len(cov_base)) if cov_base else None
    agg["candidate_coverage_avg"] = (sum(cov_cand) / len(cov_cand)) if cov_cand else None
    return agg


def build_split_aggregates(changes: list[dict[str, Any]]) -> dict[str, Any]:
    """Строит агрегаты по split (eval/val/unknown), не смешивая их."""
    buckets: dict[str, dict[str, Any]] = {}
    cov_base: dict[str, list[float]] = {}
    cov_cand: dict[str, list[float]] = {}

    for change in changes:
        split = change.get("split")
        key = split if isinstance(split, str) and split else "unknown"
        if key not in buckets:
            buckets[key] = _empty_split_agg()
            cov_base[key] = []
            cov_cand[key] = []
        agg = buckets[key]
        agg["n"] += 1

        base = change.get("base")
        cand = change.get("candidate")
        base = base if isinstance(base, dict) else {}
        cand = cand if isinstance(cand, dict) else {}

        b_cov = _to_float(base.get("strict_coverage"))
        c_cov = _to_float(cand.get("strict_coverage"))
        if b_cov is not None:
            cov_base[key].append(b_cov)
        if c_cov is not None:
            cov_cand[key].append(c_cov)

        b_cit = base.get("citations")
        c_cit = cand.get("citations")
        if isinstance(b_cit, int) and b_cit > 0:
            agg["base_with_citations"] += 1
        if isinstance(c_cit, int) and c_cit > 0:
            agg["candidate_with_citations"] += 1

        if base.get("verdict") == "refusal":
            agg["base_refusals"] += 1
        if cand.get("verdict") == "refusal":
            agg["candidate_refusals"] += 1
        if base.get("verdict") == "run_error":
            agg["base_run_errors"] += 1
        if cand.get("verdict") == "run_error":
            agg["candidate_run_errors"] += 1

        status = change.get("status")
        if status in ("improved",):
            agg["improved"] += 1
        elif status in ("regressed", "removed"):
            agg["regressed"] += 1
        else:
            agg["unchanged"] += 1

    # Финализируем средние.
    for key, agg in buckets.items():
        _finalize_split_agg(agg, cov_base.get(key, []), cov_cand.get(key, []))

    # Стабильный порядок: eval, val, затем остальные.
    ordered: dict[str, Any] = {}
    for key in ("eval", "val"):
        if key in buckets:
            ordered[key] = buckets[key]
    for key in sorted(buckets):
        if key not in ordered:
            ordered[key] = buckets[key]
    return ordered

def compare_non_draft_details(
    base_details: dict[str, dict[str, Any]] | None,
    cand_details: dict[str, dict[str, Any]] | None,
) -> dict[str, Any]:
    """Сравнивает non-draft записи по answer_text.

    Если details не переданы (None) — статус NO_DATA.
    """
    if base_details is None or cand_details is None:
        return {
            "status": "NO_DATA",
            "reason": "details not provided",
            "base_count": None,
            "candidate_count": None,
            "common_count": None,
            "changed_count": None,
            "changed_ids": [],
            "missing_in_candidate": [],
            "missing_in_base": [],
        }

    # Фильтруем только non-draft.
    base_non_draft = {
        k: v for k, v in base_details.items() if v.get("task") != "draft"
    }
    cand_non_draft = {
        k: v for k, v in cand_details.items() if v.get("task") != "draft"
    }

    base_ids = set(base_non_draft)
    cand_ids = set(cand_non_draft)
    common = sorted(base_ids & cand_ids)

    changed_ids: list[str] = []
    for record_id in common:
        base_answer = base_non_draft[record_id].get("answer_text")
        cand_answer = cand_non_draft[record_id].get("answer_text")
        # Сравниваем как строки; None != None только если реально разные типы/значения.
        if base_answer != cand_answer:
            changed_ids.append(record_id)

    missing_in_candidate = sorted(base_ids - cand_ids)
    missing_in_base = sorted(cand_ids - base_ids)

    changed_count = len(changed_ids) + len(missing_in_candidate) + len(missing_in_base)
    status = "PASS" if changed_count == 0 else "FAIL"
    return {
        "status": status,
        "reason": None,
        "base_count": len(base_non_draft),
        "candidate_count": len(cand_non_draft),
        "common_count": len(common),
        "changed_count": changed_count,
        "changed_ids": changed_ids,
        "missing_in_candidate": missing_in_candidate,
        "missing_in_base": missing_in_base,
    }

def _rule(
    rule_id: str,
    title: str,
    status: str,
    actual: Any,
    expected: Any,
    mandatory: bool = True,
) -> dict[str, Any]:
    """Создаёт запись правила контроля."""
    return {
        "id": rule_id,
        "title": title,
        "status": status,
        "actual": actual,
        "expected": expected,
        "mandatory": mandatory,
    }


def _fmt_num(value: float | None) -> str:
    if value is None:
        return "NO_DATA"
    # Компактное, но стабильное представление.
    if value == 0.0:
        return "0"
    formatted = f"{value:.6f}".rstrip("0").rstrip(".")
    return formatted


def build_control_rules(
    variant: str,
    base_arm: dict[str, Any] | None,
    cand_arm: dict[str, Any] | None,
    draft_cmp: dict[str, Any],
    non_draft_cmp: dict[str, Any],
) -> list[dict[str, Any]]:
    """Строит контрольные правила для одной пары variant/arm."""
    rules: list[dict[str, Any]] = []
    base_metrics = base_arm.get("metrics") if isinstance(base_arm, dict) else None
    cand_metrics = cand_arm.get("metrics") if isinstance(cand_arm, dict) else None
    base_metrics = base_metrics if isinstance(base_metrics, dict) else {}
    cand_metrics = cand_metrics if isinstance(cand_metrics, dict) else {}

    # 1) citation_precision >= 0.5263
    cp = _to_float(cand_metrics.get("citation_precision"))
    if cp is None:
        rules.append(_rule(
            f"{variant}.citation_precision_min",
            "citation_precision не ниже порога guard-документа",
            "NO_DATA",
            "NO_DATA",
            f">= {CITATION_PRECISION_MIN}",
        ))
    else:
        # Порог: минимум из guard-документа. Также не ниже baseline guard (тот же 0.5263).
        threshold = CITATION_PRECISION_MIN
        ok = cp >= threshold
        # Дополнительно фиксируем baseline из guard в expected.
        rules.append(_rule(
            f"{variant}.citation_precision_min",
            "citation_precision не ниже порога guard-документа",
            "PASS" if ok else "FAIL",
            _fmt_num(cp),
            f">= {_fmt_num(threshold)} (guard baseline A = {CITATION_PRECISION_MIN})",
        ))
    # Отдельно: не ниже baseline-значения из base-прогона (если есть) — это полезный сигнал.
    # Не добавляем как отдельное обязательное правило сверх формулировки, но учитываем через
    # порог guard. Информация о base уже видна в метриках.

    # 2) hallucination_avg не вырос относительно base (<=)
    h_base = _to_float(base_metrics.get("hallucination_avg"))
    h_cand = _to_float(cand_metrics.get("hallucination_avg"))
    if h_base is None or h_cand is None:
        rules.append(_rule(
            f"{variant}.hallucination_not_worse",
            "hallucination_avg не вырос относительно base",
            "NO_DATA",
            {"base": _fmt_num(h_base), "candidate": _fmt_num(h_cand)},
            "candidate <= base",
        ))
    else:
        ok = h_cand <= h_base
        rules.append(_rule(
            f"{variant}.hallucination_not_worse",
            "hallucination_avg не вырос относительно base",
            "PASS" if ok else "FAIL",
            {
                "base": _fmt_num(h_base),
                "candidate": _fmt_num(h_cand),
                "delta": _fmt_num(h_cand - h_base),
            },
            f"<= {_fmt_num(h_base)}",
        ))

    # 3) draft_run_errors у candidate == 0
    cand_cases = index_draft_cases(cand_arm)
    run_error_ids = [
        case_id for case_id, case in sorted(cand_cases.items())
        if _case_is_run_error(case)
    ]
    # Если draft_cases отсутствуют вовсе — NO_DATA (не можем подтвердить отсутствие).
    cand_arm_present = isinstance(cand_arm, dict)
    cand_has_draft_cases = cand_arm_present and isinstance(cand_arm.get("draft_cases"), list)
    if not cand_has_draft_cases:
        rules.append(_rule(
            f"{variant}.draft_run_errors",
            "draft_run_errors у candidate == 0",
            "NO_DATA",
            "NO_DATA",
            "0 run_error draft-кейсов",
        ))
    else:
        rules.append(_rule(
            f"{variant}.draft_run_errors",
            "draft_run_errors у candidate == 0",
            "PASS" if len(run_error_ids) == 0 else "FAIL",
            {"run_errors": len(run_error_ids), "ids": run_error_ids},
            "0 run_error draft-кейсов",
        ))

    # 4) нет draft-кейса, где было coverage>0 и citations>0, а стало refusal/run_error/no_citations
    regressions: list[dict[str, Any]] = []
    for change in draft_cmp.get("changes", []):
        if not isinstance(change, dict):
            continue
        base = change.get("base") if isinstance(change.get("base"), dict) else {}
        cand = change.get("candidate") if isinstance(change.get("candidate"), dict) else {}
        base_cov = _to_float(base.get("strict_coverage"))
        base_cit = base.get("citations")
        base_has_cit = isinstance(base_cit, int) and base_cit > 0
        base_good = base_cov is not None and base_cov > 0.0 and base_has_cit
        if not base_good:
            continue
        cand_verdict = cand.get("verdict")
        cand_cit = cand.get("citations")
        cand_has_cit = isinstance(cand_cit, int) and cand_cit > 0
        cand_bad = cand_verdict in ("refusal", "run_error") or not cand_has_cit
        if cand_bad:
            regressions.append({
                "id": change.get("id"),
                "base": {
                    "strict_coverage": base_cov,
                    "citations": base_cit,
                    "verdict": base.get("verdict"),
                },
                "candidate": {
                    "strict_coverage": _to_float(cand.get("strict_coverage")),
                    "citations": cand_cit,
                    "verdict": cand_verdict,
                },
            })
    base_has_draft_cases = isinstance(base_arm, dict) and isinstance(
        base_arm.get("draft_cases"), list
    )
    if not cand_has_draft_cases or not base_has_draft_cases:
        # Если нет данных для сравнения — NO_DATA.
        status = "NO_DATA"
    else:
        status = "PASS" if len(regressions) == 0 else "FAIL"
    rules.append(_rule(
        f"{variant}.no_good_to_bad_draft_regression",
        "Нет draft-регрессии из good (coverage>0,citations>0) в refusal/run_error/no_citations",
        status,
        {"regressions": regressions},
        "0 регрессий",
    ))

    # 5) non-draft записи не изменились (если переданы details), иначе NO_DATA.
    nd_status = non_draft_cmp.get("status")
    if nd_status not in ("PASS", "FAIL", "NO_DATA"):
        nd_status = "NO_DATA"
    rules.append(_rule(
        f"{variant}.non_draft_unchanged",
        "Не-draft записи не изменились",
        str(nd_status),
        {
            "changed_count": non_draft_cmp.get("changed_count"),
            "changed_ids": non_draft_cmp.get("changed_ids", []),
            "missing_in_candidate": non_draft_cmp.get("missing_in_candidate", []),
            "missing_in_base": non_draft_cmp.get("missing_in_base", []),
            "reason": non_draft_cmp.get("reason"),
        },
        "0 изменений answer_text по non-draft id",
    ))

    return rules

def compute_verdict(rules: list[dict[str, Any]]) -> str:
    """Считает итоговый verdict по набору правил.

    Логика (из ТЗ):
      - FAIL, если есть хоть один FAIL;
      - PASS, только если есть хотя бы один PASS и нет NO_DATA среди обязательных правил;
      - иначе NO_DATA.

    ВАЖНО: verdict определяется ТОЛЬКО контрольными правилами (rules).
    Диагностические секции draft_diagnostics/* намеренно не добавляются в rules
    и не влияют на приёмку — они информационные.
    """
    statuses = [str(rule.get("status")) for rule in rules]
    if any(status == "FAIL" for status in statuses):
        return "FAIL"

    has_pass = any(status == "PASS" for status in statuses)
    mandatory_no_data = any(
        str(rule.get("status")) == "NO_DATA" and bool(rule.get("mandatory", True))
        for rule in rules
    )
    if has_pass and not mandatory_no_data:
        return "PASS"
    return "NO_DATA"

def compare_arms(
    variant: str,
    arm: str,
    base_postrun: dict[str, Any],
    cand_postrun: dict[str, Any],
    base_details: dict[str, dict[str, Any]] | None,
    cand_details: dict[str, dict[str, Any]] | None,
    split_map: dict[str, str] | None,
) -> dict[str, Any]:
    """Сравнивает одну пару variant/arm."""
    base_arm = get_arm_entry(base_postrun, variant, arm)
    cand_arm = get_arm_entry(cand_postrun, variant, arm)

    base_metrics = base_arm.get("metrics") if isinstance(base_arm, dict) else None
    cand_metrics = cand_arm.get("metrics") if isinstance(cand_arm, dict) else None
    base_metrics = base_metrics if isinstance(base_metrics, dict) else None
    cand_metrics = cand_metrics if isinstance(cand_metrics, dict) else None

    metrics_cmp = compare_metrics(base_metrics, cand_metrics)
    draft_cmp = compare_draft_cases(base_arm, cand_arm, split_map)
    non_draft_cmp = compare_non_draft_details(base_details, cand_details)
    # Диагностика draft — информационная секция. Не передаётся в build_control_rules
    # и не участвует в compute_verdict: приёмка определяется только существующими
    # контрольными правилами из V15_REGRESSION_GUARD.md.
    draft_diagnostics = compare_draft_diagnostics(base_arm, cand_arm)
    draft_diagnostics_by_split = compare_draft_diagnostics_by_split(base_arm, cand_arm)
    rules = build_control_rules(variant, base_arm, cand_arm, draft_cmp, non_draft_cmp)
    verdict = compute_verdict(rules)

    return {
        "variant": variant,
        "arm": arm,
        "base_present": base_arm is not None,
        "candidate_present": cand_arm is not None,
        "metrics": metrics_cmp,
        "draft": draft_cmp,
        "draft_diagnostics": draft_diagnostics,
        "draft_diagnostics_by_split": draft_diagnostics_by_split,
        "non_draft": non_draft_cmp,
        "rules": rules,
        "verdict": verdict,
    }


def collect_variant_arms(postrun: dict[str, Any]) -> list[tuple[str, str]]:
    """Собирает пары (variant, arm) из postrun."""
    pairs: list[tuple[str, str]] = []
    variants = postrun.get("variants")
    if not isinstance(variants, dict):
        return pairs
    for variant_name, variant_entry in variants.items():
        if not isinstance(variant_name, str) or not isinstance(variant_entry, dict):
            continue
        arms = variant_entry.get("arms")
        if not isinstance(arms, dict):
            continue
        for arm_name in arms:
            if isinstance(arm_name, str):
                pairs.append((variant_name, arm_name))
    return pairs


def compare_runs(
    base_postrun: dict[str, Any],
    cand_postrun: dict[str, Any],
    *,
    base_details_dir: Path | None = None,
    cand_details_dir: Path | None = None,
    eval_path: Path | None = None,
) -> dict[str, Any]:
    """Строит полный отчёт сравнения двух прогонов."""
    split_map: dict[str, str] | None = None
    if eval_path is not None:
        split_map = load_eval_split_map(eval_path)

    # Собираем union variant/arm пар.
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for pair in collect_variant_arms(base_postrun) + collect_variant_arms(cand_postrun):
        if pair not in seen:
            pairs.append(pair)
            seen.add(pair)

    comparisons: list[dict[str, Any]] = []
    for variant, arm in pairs:
        base_details = (
            load_details_by_id(base_details_dir, variant)
            if base_details_dir is not None
            else None
        )
        cand_details = (
            load_details_by_id(cand_details_dir, variant)
            if cand_details_dir is not None
            else None
        )
        comparisons.append(
            compare_arms(
                variant,
                arm,
                base_postrun,
                cand_postrun,
                base_details,
                cand_details,
                split_map,
            )
        )

    # Итоговый verdict по всем правилам всех сравнений.
    all_rules: list[dict[str, Any]] = []
    for cmp in comparisons:
        rules = cmp.get("rules")
        if isinstance(rules, list):
            all_rules.extend(rule for rule in rules if isinstance(rule, dict))
    overall_verdict = compute_verdict(all_rules)

    # Сводка по правилам.
    rule_summary = {
        "total": len(all_rules),
        "pass": sum(1 for r in all_rules if r.get("status") == "PASS"),
        "fail": sum(1 for r in all_rules if r.get("status") == "FAIL"),
        "no_data": sum(1 for r in all_rules if r.get("status") == "NO_DATA"),
    }

    return {
        "base_summary_path": base_postrun.get("summary_path"),
        "candidate_summary_path": cand_postrun.get("summary_path"),
        "eval_path": str(eval_path) if eval_path is not None else None,
        "base_details_dir": str(base_details_dir) if base_details_dir is not None else None,
        "candidate_details_dir": str(cand_details_dir) if cand_details_dir is not None else None,
        "citation_precision_min": CITATION_PRECISION_MIN,
        "overall_verdict": overall_verdict,
        "rule_summary": rule_summary,
        "comparisons": comparisons,
    }

def _md_escape(text: str) -> str:
    """Экранирует текст для ячейки markdown-таблицы."""
    return text.replace("|", "\\|").replace("\n", " ")


def _fmt_delta(value: float | None) -> str:
    if value is None:
        return "NO_DATA"
    sign = "+" if value > 0 else ""
    return f"{sign}{_fmt_num(value)}"


def _fmt_pct(value: float | None) -> str:
    if value is None:
        return "NO_DATA"
    sign = "+" if value > 0 else ""
    return f"{sign}{value * 100:.2f}%"


def _render_metric_rows(metrics: dict[str, Any], *, relative_for_all: bool = True) -> list[str]:
    """Рендерит строки таблицы метрик delta_abs/delta_rel."""
    lines: list[str] = []
    for name, entry in metrics.items():
        if not isinstance(entry, dict):
            continue
        base = _fmt_num(_to_float(entry.get("base")))
        cand = _fmt_num(_to_float(entry.get("candidate")))
        d_abs = _fmt_delta(_to_float(entry.get("delta_abs")))
        d_rel = _fmt_pct(_to_float(entry.get("delta_rel")))
        status = str(entry.get("status", ""))
        # Для целочисленных счётчиков относительная дельта обычно шумная.
        if not relative_for_all and name in ("n", "n_facts", "n_grounded"):
            d_rel = "-"
        elif name in ("n", "n_facts", "n_grounded"):
            # Оставляем delta_rel для единообразия, но это просто число.
            pass
        lines.append(
            f"| {_md_escape(str(name))} | {base} | {cand} | {d_abs} | {d_rel} | {status} |"
        )
    return lines


def _render_draft_diagnostics_markdown(cmp: dict[str, Any]) -> list[str]:
    """Рендерит информационные секции draft-диагностики (не влияют на приёмку)."""
    lines: list[str] = []
    diag = cmp.get("draft_diagnostics")
    if isinstance(diag, dict):
        lines.append("### Draft-диагностика (информационно, не влияет на приёмку)")
        lines.append("")
        lines.append(f"- status: **{diag.get('status')}**")
        lines.append(f"- base_present: `{diag.get('base_present')}`")
        lines.append(f"- candidate_present: `{diag.get('candidate_present')}`")
        reason = diag.get("reason")
        if reason:
            lines.append(f"- reason: `{_md_escape(str(reason))}`")
        lines.append("")
        lines.append("| metric | base | candidate | delta_abs | delta_rel | status |")
        lines.append("|---|---:|---:|---:|---:|---|")
        metrics = diag.get("metrics")
        if isinstance(metrics, dict):
            lines.extend(_render_metric_rows(metrics))
        lines.append("")

    by_split = cmp.get("draft_diagnostics_by_split")
    if isinstance(by_split, dict):
        lines.append("### Draft-диагностика по split (информационно, не влияет на приёмку)")
        lines.append("")
        lines.append(f"- status: **{by_split.get('status')}**")
        lines.append(f"- base_present: `{by_split.get('base_present')}`")
        lines.append(f"- candidate_present: `{by_split.get('candidate_present')}`")
        reason = by_split.get("reason")
        if reason:
            lines.append(f"- reason: `{_md_escape(str(reason))}`")
        lines.append("")
        splits = by_split.get("splits")
        if isinstance(splits, dict):
            for split_name, split_data in splits.items():
                if not isinstance(split_data, dict):
                    continue
                lines.append(f"#### split: {split_name}")
                lines.append("")
                lines.append(f"- status: **{split_data.get('status')}**")
                lines.append(f"- base_present: `{split_data.get('base_present')}`")
                lines.append(f"- candidate_present: `{split_data.get('candidate_present')}`")
                split_reason = split_data.get("reason")
                if split_reason:
                    lines.append(f"- reason: `{_md_escape(str(split_reason))}`")
                lines.append("")
                lines.append("| metric | base | candidate | delta_abs | delta_rel | status |")
                lines.append("|---|---:|---:|---:|---:|---|")
                metrics = split_data.get("metrics")
                if isinstance(metrics, dict):
                    lines.extend(_render_metric_rows(metrics))
                lines.append("")
    return lines


def render_markdown(report: dict[str, Any]) -> str:
    """Рендерит отчёт сравнения в Markdown."""
    lines: list[str] = []
    lines.append("# V15 Compare Runs")
    lines.append("")
    lines.append(f"- overall_verdict: **{report.get('overall_verdict')}**")
    lines.append(f"- base_summary_path: `{report.get('base_summary_path')}`")
    lines.append(f"- candidate_summary_path: `{report.get('candidate_summary_path')}`")
    lines.append(f"- eval_path: `{report.get('eval_path')}`")
    lines.append(f"- base_details_dir: `{report.get('base_details_dir')}`")
    lines.append(f"- candidate_details_dir: `{report.get('candidate_details_dir')}`")
    lines.append(f"- citation_precision_min: `{report.get('citation_precision_min')}`")
    summary = report.get("rule_summary")
    if isinstance(summary, dict):
        lines.append(
            f"- rules: total={summary.get('total')} pass={summary.get('pass')} "
            f"fail={summary.get('fail')} no_data={summary.get('no_data')}"
        )
    lines.append("")

    comparisons = report.get("comparisons")
    if not isinstance(comparisons, list):
        comparisons = []

    for cmp in comparisons:
        if not isinstance(cmp, dict):
            continue
        variant = cmp.get("variant")
        arm = cmp.get("arm")
        lines.append(f"## {variant} / {arm}")
        lines.append("")
        lines.append(f"- verdict: **{cmp.get('verdict')}**")
        lines.append(f"- base_present: `{cmp.get('base_present')}`")
        lines.append(f"- candidate_present: `{cmp.get('candidate_present')}`")
        lines.append("")

        # Метрики.
        lines.append("### Метрики")
        lines.append("")
        lines.append("| metric | base | candidate | delta_abs | delta_rel | status |")
        lines.append("|---|---:|---:|---:|---:|---|")
        metrics = cmp.get("metrics")
        if isinstance(metrics, dict):
            for name, entry in metrics.items():
                if not isinstance(entry, dict):
                    continue
                base = _fmt_num(_to_float(entry.get("base")))
                cand = _fmt_num(_to_float(entry.get("candidate")))
                d_abs = _fmt_delta(_to_float(entry.get("delta_abs")))
                d_rel = _fmt_pct(_to_float(entry.get("delta_rel")))
                status = str(entry.get("status", ""))
                # Для счётчиков относительная дельта малоинформативна, но оставляем единообразно.
                if name in ("n", "citation_precision_ok", "citation_precision_total"):
                    d_rel = "-"
                lines.append(
                    f"| {_md_escape(str(name))} | {base} | {cand} | {d_abs} | {d_rel} | {status} |"
                )
        lines.append("")

        # Правила.
        lines.append("### Контрольные правила")
        lines.append("")
        lines.append("| id | status | mandatory | actual | expected |")
        lines.append("|---|---|---:|---|---|")
        rules = cmp.get("rules")
        if isinstance(rules, list):
            for rule in rules:
                if not isinstance(rule, dict):
                    continue
                actual = rule.get("actual")
                if isinstance(actual, (dict, list)):
                    actual_str = json.dumps(actual, ensure_ascii=False)
                else:
                    actual_str = str(actual)
                lines.append(
                    f"| {_md_escape(str(rule.get('id')))} "
                    f"| {rule.get('status')} "
                    f"| {str(bool(rule.get('mandatory', True))).lower()} "
                    f"| {_md_escape(actual_str)} "
                    f"| {_md_escape(str(rule.get('expected')))} |"
                )
        lines.append("")

        # Draft-кейсы.
        draft = cmp.get("draft")
        if isinstance(draft, dict):
            counts = draft.get("counts")
            if isinstance(counts, dict):
                lines.append("### Draft-кейсы")
                lines.append("")
                lines.append(
                    f"- total={counts.get('total')} improved={counts.get('improved')} "
                    f"regressed={counts.get('regressed')} unchanged={counts.get('unchanged')}"
                )
                lines.append("")
                lines.append(
                    f"- improved: {json.dumps(draft.get('improved', []), ensure_ascii=False)}"
                )
                lines.append(
                    f"- regressed: {json.dumps(draft.get('regressed', []), ensure_ascii=False)}"
                )
                lines.append(
                    f"- unchanged: {json.dumps(draft.get('unchanged', []), ensure_ascii=False)}"
                )
                lines.append("")

            changes = draft.get("changes")
            if isinstance(changes, list) and changes:
                lines.append("#### Изменения draft-кейсов")
                lines.append("")
                lines.append(
                    "| id | split | status | base verdict | cand verdict "
                    "| base cov | cand cov | base cit | cand cit |"
                )
                lines.append("|---|---|---|---|---|---:|---:|---:|---:|")
                for change in changes:
                    if not isinstance(change, dict):
                        continue
                    base = change.get("base") if isinstance(change.get("base"), dict) else {}
                    cand = (
                        change.get("candidate")
                        if isinstance(change.get("candidate"), dict)
                        else {}
                    )
                    lines.append(
                        f"| {_md_escape(str(change.get('id')))} "
                        f"| {_md_escape(str(change.get('split')))} "
                        f"| {_md_escape(str(change.get('status')))} "
                        f"| {_md_escape(str(base.get('verdict')))} "
                        f"| {_md_escape(str(cand.get('verdict')))} "
                        f"| {_fmt_num(_to_float(base.get('strict_coverage')))} "
                        f"| {_fmt_num(_to_float(cand.get('strict_coverage')))} "
                        f"| {_md_escape(str(base.get('citations')))} "
                        f"| {_md_escape(str(cand.get('citations')))} |"
                    )
                lines.append("")

            split_aggs = draft.get("split_aggregates")
            if isinstance(split_aggs, dict) and split_aggs:
                lines.append("#### Агрегаты по split (не смешиваются)")
                lines.append("")
                lines.append(
                    "| split | n | base_cov_avg | cand_cov_avg | base_cit | cand_cit "
                    "| base_ref | cand_ref | base_err | cand_err "
                    "| improved | regressed | unchanged |"
                )
                lines.append(
                    "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"
                )
                for split_name, agg in split_aggs.items():
                    if not isinstance(agg, dict):
                        continue
                    lines.append(
                        f"| {_md_escape(str(split_name))} "
                        f"| {agg.get('n')} "
                        f"| {_fmt_num(_to_float(agg.get('base_coverage_avg')))} "
                        f"| {_fmt_num(_to_float(agg.get('candidate_coverage_avg')))} "
                        f"| {agg.get('base_with_citations')} "
                        f"| {agg.get('candidate_with_citations')} "
                        f"| {agg.get('base_refusals')} "
                        f"| {agg.get('candidate_refusals')} "
                        f"| {agg.get('base_run_errors')} "
                        f"| {agg.get('candidate_run_errors')} "
                        f"| {agg.get('improved')} "
                        f"| {agg.get('regressed')} "
                        f"| {agg.get('unchanged')} |"
                    )
                lines.append("")

        # Draft-диагностика (информационная, не влияет на приёмку/verdict).
        lines.extend(_render_draft_diagnostics_markdown(cmp))

        # Non-draft.
        non_draft = cmp.get("non_draft")
        if isinstance(non_draft, dict):
            lines.append("### Non-draft сравнение")
            lines.append("")
            lines.append(f"- status: **{non_draft.get('status')}**")
            lines.append(f"- reason: `{non_draft.get('reason')}`")
            lines.append(f"- base_count: `{non_draft.get('base_count')}`")
            lines.append(f"- candidate_count: `{non_draft.get('candidate_count')}`")
            lines.append(f"- changed_count: `{non_draft.get('changed_count')}`")
            changed_ids = non_draft.get("changed_ids")
            if isinstance(changed_ids, list) and changed_ids:
                lines.append(f"- changed_ids: {json.dumps(changed_ids, ensure_ascii=False)}")
            missing_cand = non_draft.get("missing_in_candidate")
            if isinstance(missing_cand, list) and missing_cand:
                lines.append(
                    "- missing_in_candidate: "
                    + json.dumps(missing_cand, ensure_ascii=False)
                )
            missing_base = non_draft.get("missing_in_base")
            if isinstance(missing_base, list) and missing_base:
                lines.append(
                    "- missing_in_base: " + json.dumps(missing_base, ensure_ascii=False)
                )
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"

def build_arg_parser() -> argparse.ArgumentParser:
    """Создаёт парсер аргументов CLI."""
    parser = argparse.ArgumentParser(
        description="Сравнение двух прогонов v15 (postrun.json + опционально details/eval)."
    )
    parser.add_argument("--base", required=True, help="Путь к base postrun.json")
    parser.add_argument("--candidate", required=True, help="Путь к candidate postrun.json")
    parser.add_argument(
        "--base-details",
        default=None,
        help="Каталог с деталями base (содержит v15_<variant>/results_details.jsonl)",
    )
    parser.add_argument(
        "--candidate-details",
        default=None,
        help="Каталог с деталями candidate (содержит v15_<variant>/results_details.jsonl)",
    )
    parser.add_argument(
        "--eval",
        default=None,
        help="Путь к eval.jsonl (для разбиения draft по split)",
    )
    parser.add_argument("--out", required=True, help="Путь к JSON-отчёту")
    parser.add_argument("--md", required=True, help="Путь к Markdown-отчёту")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Точка входа CLI."""
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    base_path = Path(args.base)
    cand_path = Path(args.candidate)
    base_details_dir = Path(args.base_details) if args.base_details else None
    cand_details_dir = Path(args.candidate_details) if args.candidate_details else None
    eval_path = Path(args.eval) if args.eval else None
    out_path = Path(args.out)
    md_path = Path(args.md)

    base_postrun = load_json(base_path)
    cand_postrun = load_json(cand_path)

    report = compare_runs(
        base_postrun,
        cand_postrun,
        base_details_dir=base_details_dir,
        cand_details_dir=cand_details_dir,
        eval_path=eval_path,
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")

    # Короткая сводка в stdout для удобства запуска.
    print(f"overall_verdict={report.get('overall_verdict')}")
    summary = report.get("rule_summary")
    if isinstance(summary, dict):
        print(
            f"rules total={summary.get('total')} pass={summary.get('pass')} "
            f"fail={summary.get('fail')} no_data={summary.get('no_data')}"
        )
    comparisons = report.get("comparisons")
    if isinstance(comparisons, list):
        for cmp in comparisons:
            if not isinstance(cmp, dict):
                continue
            print(f"[{cmp.get('variant')}] verdict={cmp.get('verdict')}")
    print(f"json={out_path}")
    print(f"md={md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
