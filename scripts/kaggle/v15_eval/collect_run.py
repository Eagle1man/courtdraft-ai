"""Collect Kaggle v15 run output, retry flaky download, then run analysis chain.

Stdlib-only CLI. Does not import sibling analysis scripts; calls them as subprocesses.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path

DEFAULT_KERNEL = "orel1986/courtdraft-drtulu-eval-v15"
DEFAULT_OUT_DIR = "artifacts/kaggle/v15_output_v6"
DEFAULT_EVAL = "artifacts/kaggle/v15_bundle/pilot_drtulu/eval.jsonl"
DEFAULT_BASE_POSTRUN = "artifacts/kaggle/v15_output_v5/postrun.json"
DEFAULT_BASE_DETAILS = "artifacts/kaggle/v15_output_v5/v15"
DEFAULT_ATTEMPTS = 20
DEFAULT_WAIT_SECONDS = 60
V15_VARIANTS = (
    "v15_baseline",
    "v15_schema",
    "v15_schema_example",
    "v15_constrained",
    "v15_evidence_pack",
)


def repo_root() -> Path:
    # scripts/kaggle/v15_eval/collect_run.py -> parents[3] == repo root
    return Path(__file__).resolve().parents[3]


def resolve_repo_path(path_str: str, root: Path) -> Path:
    path = Path(path_str)
    if not path.is_absolute():
        path = root / path
    return path


def find_v15_root(out_dir: Path) -> Path | None:
    """Return directory that looks like v15 root (has variant dirs or v15_summary.json)."""
    candidates = [out_dir / "v15", out_dir]
    for candidate in candidates:
        if not candidate.is_dir():
            continue
        has_summary = (candidate / "v15_summary.json").is_file()
        has_variant = any((candidate / name).is_dir() for name in V15_VARIANTS)
        if has_summary or has_variant:
            return candidate
    return None


def expected_outputs_present(v15_root: Path | None) -> tuple[bool, list[str]]:
    if v15_root is None:
        return False, ["v15 root not found"]
    missing: list[str] = []
    summary = v15_root / "v15_summary.json"
    if not summary.is_file():
        missing.append(str(summary))
    found_details = False
    for name in V15_VARIANTS:
        details = v15_root / name / "results_details.jsonl"
        if details.is_file():
            found_details = True
    if not found_details and v15_root.is_dir():
        # Also accept any v15_* dir with results_details.jsonl.
        for child in v15_root.iterdir():
            if (
                child.is_dir()
                and child.name.startswith("v15_")
                and (child / "results_details.jsonl").is_file()
            ):
                found_details = True
                break
    if not found_details:
        missing.append(str(v15_root / "v15_<variant>/results_details.jsonl"))
    return (len(missing) == 0), missing


def raw_results_present(v15_root: Path | None) -> bool:
    """Raw download present (results.json exists) so assemble_output can produce final files."""
    if v15_root is None or not v15_root.is_dir():
        return False
    for child in v15_root.iterdir():
        if child.is_dir() and child.name.startswith("v15_") and (child / "results.json").is_file():
            return True
    return False


def _open_log(log_path: Path):
    log_path.parent.mkdir(parents=True, exist_ok=True)
    return log_path.open("a", encoding="utf-8")


def log_line(log_path: Path, message: str) -> None:
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{stamp}] {message}"
    print(line, flush=True)
    with _open_log(log_path) as handle:
        handle.write(line + "\n")


def run_command(
    cmd: Sequence[str],
    *,
    cwd: Path,
    log_path: Path,
    step: str,
) -> int:
    log_line(log_path, f"{step}: running: {' '.join(cmd)}")
    with _open_log(log_path) as handle:
        handle.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {step}: command start\n")
        handle.flush()
        proc = subprocess.run(  # noqa: S603 - intentional fixed CLI invocation
            list(cmd),
            cwd=str(cwd),
            stdout=handle,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    log_line(log_path, f"{step}: exit_code={proc.returncode}")
    return proc.returncode


def download_outputs(
    *,
    kernel: str,
    out_dir: Path,
    attempts: int,
    wait_seconds: int,
    log_path: Path,
) -> bool:
    out_dir.mkdir(parents=True, exist_ok=True)
    for attempt in range(1, attempts + 1):
        # У kaggle-cli у `kernels output` нет --unzip: файлы вывода скачиваются
        # по отдельности, вложенные пути сохраняются. Поэтому find_v15_root
        # принимает и <out_dir>/v15/..., и плоский <out_dir>/... .
        cmd = ["kaggle", "kernels", "output", kernel, "-p", str(out_dir)]
        rc = run_command(
            cmd,
            cwd=repo_root(),
            log_path=log_path,
            step=f"download attempt {attempt}/{attempts}",
        )
        root = find_v15_root(out_dir)
        present, missing = expected_outputs_present(root)
        raw_present = raw_results_present(root)
        if rc == 0 and present:
            log_line(log_path, f"download: success, v15_root={root}")
            return True
        if rc == 0 and raw_present:
            log_line(
                log_path,
                "download: raw results present at "
                f"{root}; assemble step may be needed; missing expected: {missing}",
            )
            return True
        if rc == 0 and not present:
            log_line(
                log_path,
                f"download: command exited 0 but expected outputs missing: {missing}",
            )
        else:
            log_line(
                log_path,
                "download: failed "
                f"(rc={rc}); expected outputs present={present}; missing={missing}",
            )
        if attempt < attempts:
            log_line(log_path, f"download: waiting {wait_seconds}s before retry")
            time.sleep(wait_seconds)
    log_line(log_path, "download: exhausted all attempts")
    return False
def needs_assemble(v15_root: Path) -> bool:
    summary = v15_root / "v15_summary.json"
    if not summary.is_file():
        return any((v15_root / name / "results.json").is_file() for name in V15_VARIANTS)
    # If summary exists but some details missing while results.json exists, assemble can help.
    for name in V15_VARIANTS:
        variant_dir = v15_root / name
        has_results = (variant_dir / "results.json").is_file()
        has_details = (variant_dir / "results_details.jsonl").is_file()
        if has_results and not has_details:
            return True
    return False


def list_variants(v15_root: Path) -> list[str]:
    found: list[str] = []
    for name in V15_VARIANTS:
        details = v15_root / name / "results_details.jsonl"
        if details.is_file():
            found.append(name)
    # Also pick up any unexpected v15_* dirs with details.
    if v15_root.is_dir():
        for child in sorted(v15_root.iterdir()):
            if (
                child.is_dir()
                and child.name.startswith("v15_")
                and child.name not in found
                and (child / "results_details.jsonl").is_file()
            ):
                found.append(child.name)
    return found


def parse_acceptance_verdicts(postrun_path: Path) -> list[str]:
    if not postrun_path.is_file():
        return ["postrun.json not found"]
    try:
        data = json.loads(postrun_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:  # pragma: no cover - defensive
        return [f"postrun.json unreadable: {exc}"]
    verdicts: list[str] = []
    variants = data.get("variants")
    if not isinstance(variants, dict):
        return ["postrun.json: no variants"]
    for variant_name, variant_data in variants.items():
        if not isinstance(variant_data, dict):
            continue
        arms = variant_data.get("arms")
        if not isinstance(arms, dict):
            continue
        for arm_name, arm_data in arms.items():
            if not isinstance(arm_data, dict):
                continue
            acceptance = arm_data.get("acceptance")
            verdict = acceptance.get("verdict") if isinstance(acceptance, dict) else None
            verdicts.append(f"{variant_name}/{arm_name}={verdict}")
    return verdicts or ["no acceptance verdicts found"]


def parse_overall_verdict(compare_path: Path) -> str | None:
    if not compare_path.is_file():
        return None
    try:
        data = json.loads(compare_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return None
    value = data.get("overall_verdict")
    return str(value) if value is not None else None


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Download v15 Kaggle output and run analysis chain"
    )
    parser.add_argument("--kernel", default=DEFAULT_KERNEL)
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    parser.add_argument("--eval", dest="eval_path", default=DEFAULT_EVAL)
    parser.add_argument("--base-postrun", default=DEFAULT_BASE_POSTRUN)
    parser.add_argument("--attempts", type=int, default=DEFAULT_ATTEMPTS)
    parser.add_argument("--wait-seconds", type=int, default=DEFAULT_WAIT_SECONDS)
    parser.add_argument("--skip-download", action="store_true")
    parser.add_argument("--log", default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    root = repo_root()
    out_dir = resolve_repo_path(args.out_dir, root)
    eval_path = resolve_repo_path(args.eval_path, root)
    base_postrun = resolve_repo_path(args.base_postrun, root)
    base_details = resolve_repo_path(DEFAULT_BASE_DETAILS, root)
    log_path = resolve_repo_path(args.log, root) if args.log else (out_dir / "collect_run.log")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    # Start fresh log for this run.
    log_path.write_text("", encoding="utf-8")

    log_line(log_path, f"collect_run: kernel={args.kernel}")
    log_line(log_path, f"collect_run: out_dir={out_dir}")
    log_line(log_path, f"collect_run: eval={eval_path}")
    log_line(log_path, f"collect_run: base_postrun={base_postrun}")
    log_line(log_path, f"collect_run: skip_download={args.skip_download}")

    download_ok = False
    if args.skip_download:
        log_line(log_path, "download: skipped (--skip-download)")
    else:
        download_ok = download_outputs(
            kernel=args.kernel,
            out_dir=out_dir,
            attempts=args.attempts,
            wait_seconds=args.wait_seconds,
            log_path=log_path,
        )
        if not download_ok:
            log_line(log_path, "RESULT: FAIL (download did not succeed)")
            return 1

    v15_root = find_v15_root(out_dir)
    if v15_root is None:
        # Canonical location per runbook/task.
        v15_root = out_dir / "v15"
    log_line(log_path, f"collect_run: v15_root={v15_root}")

    present, missing = expected_outputs_present(v15_root)
    if args.skip_download:
        if present:
            download_ok = True
            log_line(log_path, "download: existing outputs are present")
        else:
            log_line(log_path, f"download: skipped but expected outputs missing: {missing}")
            log_line(log_path, "RESULT: FAIL (skip-download but outputs missing)")
            return 1
    elif not present:
        log_line(log_path, f"post-download check: expected outputs missing: {missing}")
        log_line(log_path, "RESULT: FAIL (expected outputs missing after download)")
        return 1

    # Step 2: assemble if needed.
    if needs_assemble(v15_root):
        assemble_cmd = [
            sys.executable,
            str(root / "scripts/kaggle/v15_eval/assemble_output.py"),
            "--root",
            str(v15_root),
        ]
        rc = run_command(assemble_cmd, cwd=root, log_path=log_path, step="assemble_output")
        if rc != 0:
            log_line(log_path, "RESULT: FAIL (assemble_output failed)")
            return 1
    else:
        log_line(log_path, "assemble_output: not needed")

    present, missing = expected_outputs_present(v15_root)
    if not present:
        log_line(log_path, f"post-download check: expected outputs missing: {missing}")
        log_line(log_path, "RESULT: FAIL (expected outputs missing after download/assemble)")
        return 1

    # Step 3: postrun_report.
    postrun_json = out_dir / "postrun.json"
    postrun_md = out_dir / "postrun.md"
    postrun_cmd = [
        sys.executable,
        str(root / "scripts/kaggle/v15_eval/postrun_report.py"),
        "--summary",
        str(v15_root / "v15_summary.json"),
        "--details-dir",
        str(v15_root),
        "--eval",
        str(eval_path),
        "--out",
        str(postrun_json),
        "--md",
        str(postrun_md),
    ]
    rc = run_command(postrun_cmd, cwd=root, log_path=log_path, step="postrun_report")
    if rc != 0:
        log_line(log_path, "RESULT: FAIL (postrun_report failed)")
        return 1

    # Step 4: compare_runs.
    compare_json = out_dir / "compare_v5_v6.json"
    compare_md = out_dir / "compare_v5_v6.md"
    compare_cmd = [
        sys.executable,
        str(root / "scripts/kaggle/v15_eval/compare_runs.py"),
        "--base",
        str(base_postrun),
        "--candidate",
        str(postrun_json),
        "--base-details",
        str(base_details),
        "--candidate-details",
        str(v15_root),
        "--eval",
        str(eval_path),
        "--out",
        str(compare_json),
        "--md",
        str(compare_md),
    ]
    rc = run_command(compare_cmd, cwd=root, log_path=log_path, step="compare_runs")
    if rc != 0:
        log_line(log_path, "RESULT: FAIL (compare_runs failed)")
        return 1

    # Step 5: draft_diagnostics per variant.
    variants = list_variants(v15_root)
    if not variants:
        log_line(log_path, "RESULT: FAIL (no variant details found for diagnostics)")
        return 1
    for variant in variants:
        details = v15_root / variant / "results_details.jsonl"
        diag_out = out_dir / f"draft_diagnostics_{variant}.json"
        diag_cmd = [
            sys.executable,
            str(root / "scripts/kaggle/v15_eval/draft_diagnostics.py"),
            "--details",
            str(details),
            "--eval",
            str(eval_path),
            "--out",
            str(diag_out),
        ]
        rc = run_command(diag_cmd, cwd=root, log_path=log_path, step=f"draft_diagnostics {variant}")
        if rc != 0:
            log_line(log_path, f"RESULT: FAIL (draft_diagnostics failed for {variant})")
            return 1

    # Final verdicts.
    acceptance_verdicts = parse_acceptance_verdicts(postrun_json)
    overall = parse_overall_verdict(compare_json)
    log_line(log_path, "acceptance_verdicts: " + "; ".join(acceptance_verdicts))
    log_line(log_path, f"compare_runs overall_verdict: {overall}")
    log_line(log_path, f"artifacts: postrun={postrun_json} compare={compare_json}")
    if not download_ok:
        log_line(log_path, "RESULT: FAIL (download did not succeed)")
        return 1
    log_line(log_path, "RESULT: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())




