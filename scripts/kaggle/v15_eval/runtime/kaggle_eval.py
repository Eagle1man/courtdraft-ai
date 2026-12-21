"""Kaggle entrypoint для eval DR Tulu 2.

Запускает eval_drtulu.py с генераторами drtulu_base и drtulu_lora,
пишет results.json/md в /kaggle/working (или --out-dir).
Без сети для данных/модели сверх Kaggle datasets; зависимости ставятся через pip.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "eval") not in sys.path:
    sys.path.insert(0, str(ROOT / "eval"))

from eval_drtulu import resolve_eval_path, run_eval, write_reports
from real_generator import DEFAULT_MODEL_ID, build_real_generators

DEFAULT_DATASET_SLUG = "courtdraft-drtulu-pilot"


def _pip_install(packages: list[str]) -> None:
    if not packages:
        return
    cmd = [sys.executable, "-m", "pip", "install", "-q", *packages]
    print("+", " ".join(cmd), flush=True)
    subprocess.check_call(cmd)


def ensure_deps(install: bool = True) -> None:
    if not install:
        return
    # Kaggle images often ship transformers 4.x, which cannot load Qwen3.5.
    # Install the 5.x stack unconditionally; pip is idempotent when satisfied.
    packages = [
        "transformers>=5.0.0",
        "accelerate>=1.0.0",
        "bitsandbytes>=0.45.0",
        "peft>=0.14.0",
        "sentencepiece",
    ]
    _pip_install(packages)


def find_dataset_root(dataset_slug: str = DEFAULT_DATASET_SLUG) -> Path:
    env = os.environ.get("DRTULU_DATASET_DIR")
    if env:
        p = Path(env)
        if p.exists():
            return p
    candidates = [
        Path("/kaggle/input") / dataset_slug,
        Path("/kaggle/input") / dataset_slug.replace("-", "_"),
        Path("/kaggle/input"),
        ROOT,
    ]
    for base in candidates:
        if not base.exists():
            continue
        if (base / "pilot_drtulu" / "eval.jsonl").exists() or (base / "pilot" / "cases").exists():
            return base
        # Kaggle иногда монтирует датасет как подпапку с другим именем.
        if base == Path("/kaggle/input"):
            for child in sorted(base.iterdir()):
                if (child / "pilot_drtulu" / "eval.jsonl").exists() or (child / "pilot" / "cases").exists():
                    return child
    return ROOT


def find_adapter_path(explicit: str | None = None) -> Path | None:
    if explicit:
        p = Path(explicit)
        return p if p.exists() else None
    env = os.environ.get("DRTULU_ADAPTER_DIR")
    if env:
        p = Path(env)
        if p.exists():
            return p
    candidates = [
        Path("/kaggle/input/adapter"),
        Path("/kaggle/input/drtulu-lora-adapter"),
        Path("/kaggle/input/courtdraft-drtulu-adapter"),
        Path("/kaggle/working/adapter"),
        ROOT / "adapter",
    ]
    for base in candidates:
        if not base.exists():
            continue
        if (base / "adapter_config.json").exists() or (base / "adapter_model.safetensors").exists():
            return base
        for child in sorted(base.iterdir()) if base.is_dir() else []:
            if (child / "adapter_config.json").exists() or (child / "adapter_model.safetensors").exists():
                return child
    return None


def default_out_dir() -> Path:
    if Path("/kaggle/working").exists():
        return Path("/kaggle/working")
    return ROOT / "eval"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Kaggle eval for DR Tulu 2")
    parser.add_argument("--dataset-dir", default=None, help="Корень датасета (pilot_drtulu/, pilot/cases/)")
    parser.add_argument("--eval-path", default=None, help="Путь к eval.jsonl")
    parser.add_argument("--cases-dir", default=None, help="Путь к pilot/cases")
    parser.add_argument("--model-id", default=os.environ.get("DRTULU_MODEL_ID", DEFAULT_MODEL_ID))
    parser.add_argument("--adapter", default=None, help="Путь к LoRA адаптеру")
    parser.add_argument("--out-dir", default=None, help="Куда писать results.json/md")
    parser.add_argument("--max-new-tokens", type=int, default=int(os.environ.get("DRTULU_MAX_NEW_TOKENS", "768")))
    parser.add_argument("--max-steps", type=int, default=int(os.environ.get("DRTULU_MAX_STEPS", "8")))
    parser.add_argument("--no-install", action="store_true", help="Не ставить зависимости pip")
    parser.add_argument("--arms", default="drtulu_base,drtulu_lora")
    parser.add_argument("--variant", default=os.environ.get("V15_VARIANT", ""), help="Один вариант A-E")
    parser.add_argument(
        "--variants",
        default=os.environ.get("V15_VARIANTS", ""),
        help="Список вариантов A-E через запятую; запускаются последовательно на одной модели",
    )
    args = parser.parse_args(argv)

    ensure_deps(install=not args.no_install)

    dataset_root = Path(args.dataset_dir) if args.dataset_dir else find_dataset_root()
    eval_path = Path(args.eval_path) if args.eval_path else resolve_eval_path(dataset_root)
    cases_dir = Path(args.cases_dir) if args.cases_dir else dataset_root / "pilot" / "cases"
    out_dir = Path(args.out_dir) if args.out_dir else default_out_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_json = out_dir / "results.json"
    out_md = out_dir / "results.md"

    adapter = find_adapter_path(args.adapter)
    if adapter is None:
        print("WARNING: LoRA adapter not found; drtulu_lora will run as base.", flush=True)
    else:
        print(f"Using LoRA adapter: {adapter}", flush=True)

    generators = build_real_generators(
        cases_dir=cases_dir,
        model_id=args.model_id,
        lora_adapter=adapter,
        load_in_4bit=True,
        max_new_tokens=args.max_new_tokens,
        max_steps=args.max_steps,
    )
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    # Оставляем только запрошенные руки, которые умеем строить.
    generators = {k: v for k, v in generators.items() if k in arms}
    if not generators:
        raise RuntimeError(f"No generators built for arms={arms}")

    variants = [v.strip() for v in (args.variants or args.variant or "").split(",") if v.strip()]
    if not variants:
        variants = [None]

    common_meta = {
        "model_id": args.model_id,
        "adapter_path": str(adapter) if adapter else None,
        "dataset_root": str(dataset_root),
        "max_new_tokens": args.max_new_tokens,
        "max_steps": args.max_steps,
        "lora_runs_as_base": adapter is None,
    }

    if len(variants) == 1 and variants[0] is None:
        report = run_eval(eval_path=eval_path, cases_dir=cases_dir, generators=generators, arms=list(generators.keys()))
        report["meta"] = dict(common_meta, variant=None)
        write_reports(report, out_json, out_md)

        summary = {
            "eval_path": str(eval_path),
            "cases_dir": str(cases_dir),
            "out_json": str(out_json),
            "out_md": str(out_md),
            "adapter_path": str(adapter) if adapter else None,
            "variant": None,
            "arms": report["arms"],
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
        return 0

    # Несколько вариантов на одном загруженном наборе генераторов: модель
    # загружается один раз, меняется только output-контракт промпта.
    runs: dict[str, Any] = {}
    for variant in variants:
        for generator in generators.values():
            setter = getattr(generator, "set_variant", None)
            if setter is None:
                raise RuntimeError(
                    "Generator does not support set_variant; cannot reuse one model for variants"
                )
            setter(variant)
        run_dir = out_dir / f"v15_{variant}"
        run_json = run_dir / "results.json"
        run_md = run_dir / "results.md"
        report = run_eval(
            eval_path=eval_path,
            cases_dir=cases_dir,
            generators=generators,
            arms=list(generators.keys()),
        )
        report["meta"] = dict(common_meta, variant=variant, variants=variants)
        write_reports(report, run_json, run_md)
        runs[variant] = {
            "out_json": str(run_json),
            "out_md": str(run_md),
            "arms": report["arms"],
        }

    summary_path = out_dir / "v15_summary.json"
    summary = {
        "eval_path": str(eval_path),
        "cases_dir": str(cases_dir),
        "adapter_path": str(adapter) if adapter else None,
        "variants": variants,
        "runs": runs,
    }
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
