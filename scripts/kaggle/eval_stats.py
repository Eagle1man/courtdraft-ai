"""?????????? ????????? ???????? eval (???????? ReAPO).

?????? ????????? results.json, ??????? mean/std/min/max ?? ????????,
bootstrap 95% CI ??? ???????? ? ??? ??????, Wilson CI ??? ?????????.

???????:
    python scripts/kaggle/eval_stats.py artifacts/v7/eval_lora
    python scripts/kaggle/eval_stats.py run_a run_b run_c --baseline base_a base_b base_c
    python scripts/kaggle/eval_stats.py cand1 cand2 --baseline base1 base2 --out report.md
"""

from __future__ import annotations

import argparse
import json
import math
import random
from pathlib import Path
from typing import Any

METRICS: tuple[str, ...] = (
    "fact_recall",
    "citation_precision",
    "link_accuracy",
    "refusal_on_negative",
    "draft_coverage",
    "hallucination_count_avg",
)

# ???????, ??? "?????? = ?????". ??? hallucination_count_avg ????? ??????,
# ?? ???? ?????? ??????? ????????? (candidate - baseline) ? ?????? ??????????.
HIGHER_IS_BETTER: dict[str, bool] = {
    "fact_recall": True,
    "citation_precision": True,
    "link_accuracy": True,
    "refusal_on_negative": True,
    "draft_coverage": True,
    "hallucination_count_avg": False,
}


def load_results(path: Path) -> dict[str, Any]:
    """????????? results.json ?? ????? ??? ????????."""
    results_path = path / "results.json" if path.is_dir() else path
    if not results_path.exists():
        raise FileNotFoundError(f"results.json not found: {results_path}")
    data = json.loads(results_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError(f"results.json must be an object: {results_path}")
    return data


def select_arm(results: dict[str, Any], arm: str | None = None) -> dict[str, Any]:
    """?????????? ??????? ?????????? arm (??? ?????????????)."""
    arms = results.get("arms")
    if not isinstance(arms, dict) or not arms:
        raise ValueError("results.json has no arms")
    if arm is not None:
        if arm not in arms:
            available = ", ".join(arms.keys())
            raise ValueError(f"arm '{arm}' not found, available: {available}")
        metrics = arms[arm]
    else:
        if len(arms) == 1:
            metrics = next(iter(arms.values()))
        else:
            # ????????????????? ?????: ?????? ?? ?????.
            first = min(arms.keys())
            metrics = arms[first]
    if not isinstance(metrics, dict):
        raise TypeError("arm metrics must be an object")
    return metrics


def collect_metric_values(
    paths: list[Path], metrics: tuple[str, ...] = METRICS, arm: str | None = None
) -> dict[str, list[float]]:
    """???????? ???????? ?????? ?? ?????? ????????."""
    collected: dict[str, list[float]] = {name: [] for name in metrics}
    for path in paths:
        arm_metrics = select_arm(load_results(path), arm=arm)
        for name in metrics:
            value = arm_metrics.get(name)
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            if not math.isfinite(float(value)):
                continue
            collected[name].append(float(value))
    return collected


def summarize(values: list[float]) -> dict[str, float | int | None]:
    """mean/std/min/max ??? ?????? ????????."""
    if not values:
        return {"n": 0, "mean": None, "std": None, "min": None, "max": None}
    n = len(values)
    mean = sum(values) / n
    variance = sum((x - mean) ** 2 for x in values) / n  # population std, ????????? ??? ????? n
    return {
        "n": n,
        "mean": mean,
        "std": math.sqrt(variance),
        "min": min(values),
        "max": max(values),
    }


def bootstrap_ci_mean(
    values: list[float],
    *,
    n_boot: int = 10000,
    seed: int = 0,
    alpha: float = 0.05,
) -> tuple[float, float] | None:
    """Bootstrap 95% CI ??? ????????. None ???? n < 2."""
    if len(values) < 2:
        return None
    rng = random.Random(seed)
    n = len(values)
    means: list[float] = []
    for _ in range(n_boot):
        sample = [values[rng.randrange(n)] for _ in range(n)]
        means.append(sum(sample) / n)
    means.sort()
    lo_idx = max(0, math.floor((alpha / 2) * n_boot) - 1)
    hi_idx = min(n_boot - 1, math.ceil((1 - alpha / 2) * n_boot) - 1)
    return means[lo_idx], means[hi_idx]


def bootstrap_ci_delta(
    baseline: list[float],
    candidate: list[float],
    *,
    n_boot: int = 10000,
    seed: int = 0,
    alpha: float = 0.05,
) -> tuple[float, float] | None:
    """Bootstrap CI ??? ?????? (candidate - baseline).

    Paired bootstrap, ???? ????? ?????????; ????? ??????????? bootstrap.
    None ???? ? ????? ?????? n < 2.
    """
    if len(baseline) < 2 or len(candidate) < 2:
        return None
    rng = random.Random(seed)
    deltas: list[float] = []

    if len(baseline) == len(candidate):
        n = len(baseline)
        for _ in range(n_boot):
            indices = [rng.randrange(n) for _ in range(n)]
            b_mean = sum(baseline[i] for i in indices) / n
            c_mean = sum(candidate[i] for i in indices) / n
            deltas.append(c_mean - b_mean)
    else:
        nb = len(baseline)
        nc = len(candidate)
        for _ in range(n_boot):
            b_mean = sum(baseline[rng.randrange(nb)] for _ in range(nb)) / nb
            c_mean = sum(candidate[rng.randrange(nc)] for _ in range(nc)) / nc
            deltas.append(c_mean - b_mean)

    deltas.sort()
    lo_idx = max(0, math.floor((alpha / 2) * n_boot) - 1)
    hi_idx = min(n_boot - 1, math.ceil((1 - alpha / 2) * n_boot) - 1)
    return deltas[lo_idx], deltas[hi_idx]


def wilson_ci(successes: int, n: int, *, alpha: float = 0.05) -> tuple[float, float] | None:
    """Wilson 95% CI ??? ?????????. None ??? n == 0."""
    if n <= 0:
        return None
    if successes < 0 or successes > n:
        raise ValueError(f"successes must be in [0, n], got {successes}/{n}")
    # z for 95% = 1.959963984540054; compute via inverse-erf-free approximation
    # using rational approximation of probit for common alpha=0.05.
    z = _z_value(alpha)
    phat = successes / n
    denom = 1 + (z * z) / n
    center = (phat + (z * z) / (2 * n)) / denom
    margin = (z / denom) * math.sqrt((phat * (1 - phat) / n) + (z * z) / (4 * n * n))
    lo = max(0.0, center - margin)
    hi = min(1.0, center + margin)
    return lo, hi


def _z_value(alpha: float) -> float:
    """z-value ??? ????????????? ?????????. ???????????? ??????? alpha."""
    # ??????/??????????? ???????? ??? ???????????????? ???????.
    common = {
        0.10: 1.6448536269514722,
        0.05: 1.959963984540054,
        0.01: 2.5758293035489004,
    }
    if alpha in common:
        return common[alpha]
    # Acklam approximation for probit(p), p = 1 - alpha/2.
    p = 1 - alpha / 2
    return _probit(p)


def _probit(p: float) -> float:
    """Approximated inverse normal CDF (Acklam)."""
    if not 0 < p < 1:
        raise ValueError("p must be in (0, 1)")
    # Coefficients from Peter Acklam's approximation.
    a = [-3.969683028665376e01, 2.209460984245205e02, -2.759285104469687e02,
         1.383577518672690e02, -3.066479806614716e01, 2.506628277459239e00]
    b = [-5.447609879822406e01, 1.615858368580409e02, -1.556989798598866e02,
         6.680131188771972e01, -1.328068155288572e01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e00,
         -2.549732539343734e00, 4.374664141464968e00, 2.938163982698783e00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e00,
         3.754408661907416e00]
    p_low = 0.02425
    p_high = 1 - p_low
    if p < p_low:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1
        )
    if p <= p_high:
        q = p - 0.5
        r = q * q
        return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (
            ((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1
        )
    q = math.sqrt(-2 * math.log(1 - p))
    return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
        (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1
    )


def fmt_num(value: float | None, digits: int = 4) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, int):
        return str(value)
    return f"{value:.{digits}f}"


def fmt_ci(ci: tuple[float, float] | None, digits: int = 4) -> str:
    if ci is None:
        return "????? n>=2"
    return f"[{ci[0]:.{digits}f}, {ci[1]:.{digits}f}]"


def significance(delta_ci: tuple[float, float] | None, *, higher_is_better: bool) -> str:
    """????? ?? CI ?????? (candidate - baseline)."""
    if delta_ci is None:
        return "????? n>=2"
    lo, hi = delta_ci
    if higher_is_better:
        if lo > 0:
            return "??????? ?????"
        if hi < 0:
            return "??????? ????"
        return "?????????"
    # ??? ?????? "?????? = ?????" (hallucination_count_avg): ????????? = delta < 0.
    if hi < 0:
        return "??????? ?????"
    if lo > 0:
        return "??????? ????"
    return "?????????"


def format_summary_table(
    stats_by_metric: dict[str, dict[str, float | int | None]],
    cis: dict[str, tuple[float, float] | None],
    *,
    title: str = "?????? ????????",
) -> str:
    lines = [f"## {title}", "", "| ??????? | n | mean | std | min | max | 95% CI mean |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for metric in METRICS:
        st = stats_by_metric.get(metric, summarize([]))
        ci = cis.get(metric)
        lines.append(
            f"| {metric} | {fmt_num(st['n'])} | {fmt_num(st['mean'])} | {fmt_num(st['std'])} | "
            f"{fmt_num(st['min'])} | {fmt_num(st['max'])} | {fmt_ci(ci)} |"
        )
    return "\n".join(lines) + "\n"


def format_comparison_table(
    base: dict[str, list[float]],
    cand: dict[str, list[float]],
    *,
    n_boot: int = 10000,
    seed: int = 0,
    alpha: float = 0.05,
) -> str:
    lines = [
        "## ????????? ? baseline",
        "",
        "| ??????? | baseline n | baseline mean | candidate n | candidate mean | delta | 95% CI delta | ????? |",
        "|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for metric in METRICS:
        b_vals = base.get(metric, [])
        c_vals = cand.get(metric, [])
        b_st = summarize(b_vals)
        c_st = summarize(c_vals)
        delta = None
        if b_st["mean"] is not None and c_st["mean"] is not None:
            delta = float(c_st["mean"]) - float(b_st["mean"])
        ci = bootstrap_ci_delta(b_vals, c_vals, n_boot=n_boot, seed=seed, alpha=alpha)
        verdict = significance(ci, higher_is_better=HIGHER_IS_BETTER.get(metric, True))
        lines.append(
            f"| {metric} | {fmt_num(b_st['n'])} | {fmt_num(b_st['mean'])} | "
            f"{fmt_num(c_st['n'])} | {fmt_num(c_st['mean'])} | {fmt_num(delta)} | {fmt_ci(ci)} | {verdict} |"
        )
    return "\n".join(lines) + "\n"


def build_report(
    run_paths: list[Path],
    *,
    baseline_paths: list[Path] | None = None,
    arm: str | None = None,
    n_boot: int = 10000,
    seed: int = 0,
    alpha: float = 0.05,
) -> str:
    """?????? markdown-????? ?? ????????."""
    sections: list[str] = ["# ?????????? eval-????????", ""]

    if baseline_paths:
        base = collect_metric_values(baseline_paths, arm=arm)
        cand = collect_metric_values(run_paths, arm=arm)
        sections.append(f"Baseline ????????: {len(baseline_paths)}")
        sections.append(f"Candidate ????????: {len(run_paths)}")
        sections.append("")

        # ?????? ?? ?????? ??????
        base_stats = {m: summarize(base.get(m, [])) for m in METRICS}
        cand_stats = {m: summarize(cand.get(m, [])) for m in METRICS}
        base_cis = {m: bootstrap_ci_mean(base.get(m, []), n_boot=n_boot, seed=seed, alpha=alpha) for m in METRICS}
        cand_cis = {m: bootstrap_ci_mean(cand.get(m, []), n_boot=n_boot, seed=seed, alpha=alpha) for m in METRICS}
        sections.append(format_summary_table(base_stats, base_cis, title="Baseline"))
        sections.append(format_summary_table(cand_stats, cand_cis, title="Candidate"))
        sections.append(
            format_comparison_table(base, cand, n_boot=n_boot, seed=seed, alpha=alpha)
        )
    else:
        values = collect_metric_values(run_paths, arm=arm)
        sections.append(f"????????: {len(run_paths)}")
        sections.append("")
        stats_map = {m: summarize(values.get(m, [])) for m in METRICS}
        cis = {m: bootstrap_ci_mean(values.get(m, []), n_boot=n_boot, seed=seed, alpha=alpha) for m in METRICS}
        sections.append(format_summary_table(stats_map, cis, title="??????"))
        if len(run_paths) < 2:
            sections.append("")
            sections.append("_CI ?? ?????????: ????? n>=2 ????????._")
            sections.append("")

    return "\n".join(sections).rstrip() + "\n"


def _resolve_paths(values: list[str]) -> list[Path]:
    paths: list[Path] = []
    for value in values:
        p = Path(value)
        results = p / "results.json" if p.is_dir() else p
        if not results.exists():
            raise FileNotFoundError(f"results.json not found for: {value}")
        paths.append(p)
    return paths


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="?????????? ????????? ???????? eval (ReAPO)")
    parser.add_argument("paths", nargs="+", help="???? ? ???????? (??????? ? results.json ??? ??? ????)")
    parser.add_argument("--baseline", nargs="+", default=None, help="???? ? baseline-???????? ??? ?????????")
    parser.add_argument("--out", default="", help="???? ??? ?????????? markdown-?????? (??? 'markdown')")
    parser.add_argument("--arm", default=None, help="??? arm ? results.json (?? ????????? ? ????????????)")
    parser.add_argument("--seed", type=int, default=0, help="Seed ??? bootstrap (?? ????????? 0)")
    parser.add_argument("--boot", type=int, default=10000, help="????? bootstrap-???????")
    parser.add_argument("--alpha", type=float, default=0.05, help="??????? ?????????? (?? ????????? 0.05)")
    args = parser.parse_args(argv)

    run_paths = _resolve_paths(args.paths)
    baseline_paths = _resolve_paths(args.baseline) if args.baseline else None

    report = build_report(
        run_paths,
        baseline_paths=baseline_paths,
        arm=args.arm,
        n_boot=args.boot,
        seed=args.seed,
        alpha=args.alpha,
    )
    print(report)

    out = args.out.strip()
    if out and out.lower() != "markdown":
        out_path = Path(out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(report, encoding="utf-8")
        print(f"saved: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
