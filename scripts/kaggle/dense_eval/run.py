"""Kaggle GPU runner for CourtDraft dense retrieval eval.

Runs scripts/eval_law_retrieval_dense_gpu.py against the laws.jsonl corpus
from the attached private dataset. Prints GPU info, installs missing deps,
then runs the honest GPU measurement and saves JSON/report to /kaggle/working.
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
import zipfile

WORK = pathlib.Path("/kaggle/working")
REPO = WORK / "repo"
INPUT_ROOT = pathlib.Path("/kaggle/input")
OUTPUT_JSON = WORK / "retrieval_eval_dense_gpu.json"
OUTPUT_REPORT = WORK / "retrieval_eval_dense_gpu_report.md"


def say(msg: str) -> None:
    print(msg, flush=True)


def run(
    cmd: list[str],
    *,
    cwd: pathlib.Path | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    shown = " ".join(cmd)
    say(f"+ {shown}")
    started = time.monotonic()
    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, text=True, check=False)
    say(f"  -> exit {proc.returncode}, {time.monotonic() - started:.1f}s")
    if check and proc.returncode != 0:
        raise SystemExit(f"command failed ({proc.returncode}): {shown}")
    return proc


def pip_install(*packages: str) -> None:
    cmd = [sys.executable, "-m", "pip", "install", "-q", *packages]
    say(f"+ {' '.join(cmd)}")
    proc = subprocess.run(cmd, text=True, capture_output=True, check=False)
    if proc.returncode != 0:
        if proc.stdout:
            print(proc.stdout, flush=True)
        if proc.stderr:
            print(proc.stderr, file=sys.stderr, flush=True)
        raise SystemExit(f"pip install failed for: {' '.join(packages)}")
    say("  -> pip ok")


def ensure_deps() -> None:
    # torch is usually preinstalled on Kaggle GPU images; do not upgrade it.
    try:
        import torch

        say(f"torch already installed: {torch.__version__}")
    except Exception as exc:  # noqa: BLE001 - diagnostic boundary for Kaggle runner
        raise SystemExit(f"torch is required on Kaggle GPU image but import failed: {exc}")

    missing: list[str] = []
    for mod, pkg in (
        ("sentence_transformers", "sentence-transformers"),
        ("pydantic_settings", "pydantic-settings"),
        ("httpx", "httpx"),
    ):
        try:
            __import__(mod)
        except ImportError:
            missing.append(pkg)
    if missing:
        say(f"installing missing deps: {missing}")
        pip_install(*missing)
    else:
        say("python deps already present (sentence_transformers/pydantic_settings/httpx)")


def show_gpu() -> dict[str, object]:
    info: dict[str, object] = {}
    try:
        import torch

        info["torch_version"] = torch.__version__
        info["cuda_available"] = torch.cuda.is_available()
        info["torch_cuda_version"] = getattr(torch.version, "cuda", None)
        info["device_count"] = torch.cuda.device_count() if torch.cuda.is_available() else 0
        if torch.cuda.is_available() and torch.cuda.device_count() > 0:
            name = torch.cuda.get_device_name(0)
            props = torch.cuda.get_device_properties(0)
            total_gb = round(props.total_memory / (1024 ** 3), 2)
            info["gpu_name"] = name
            info["gpu_total_gb"] = total_gb
            say(f"GPU: {name} ({total_gb} GB)")
        else:
            say("GPU: not available")
        say(
            f"torch={info['torch_version']} cuda_available={info['cuda_available']} "
            f"torch_cuda={info['torch_cuda_version']}"
        )
    except Exception as exc:  # noqa: BLE001 - diagnostic probe must not crash the run
        info["gpu_probe_error"] = f"{type(exc).__name__}: {exc}"
        say(f"GPU probe error: {info['gpu_probe_error']}")
    run(["nvidia-smi"], check=False)
    return info


def _extract_zip_archives(root: pathlib.Path) -> None:
    # Kaggle may mount dataset files as-is; if a zip is present, extract it.
    for zpath in sorted(root.rglob("*.zip")):
        if WORK in zpath.parents:
            continue
        dest = zpath.parent / (zpath.stem + "_extracted")
        marker = dest / ".extracted_ok"
        if marker.exists():
            continue
        say(f"extracting zip: {zpath} -> {dest}")
        dest.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zpath) as zf:
            zf.extractall(dest)
        marker.write_text("ok", encoding="utf-8")


def _find_file(root: pathlib.Path, name: str) -> pathlib.Path | None:
    matches = sorted(root.rglob(name))
    for m in matches:
        if "repo" in m.parts:
            return m
    return matches[0] if matches else None


def _find_corpus(root: pathlib.Path) -> pathlib.Path | None:
    # Prefer the exact expected corpus name/location.
    preferred = sorted(root.rglob("laws.jsonl"))
    for m in preferred:
        s = str(m).replace("\\", "/")
        if s.endswith("artifacts/corpus/official-unverified/rag/laws.jsonl"):
            return m
    # fallback: any laws.jsonl that is large enough to be the real corpus
    for m in preferred:
        try:
            if m.stat().st_size > 1_000_000:
                return m
        except OSError:
            continue
    return preferred[0] if preferred else None


def stage_repo() -> tuple[pathlib.Path, pathlib.Path]:
    if not INPUT_ROOT.exists():
        raise SystemExit(f"input root not found: {INPUT_ROOT}")
    say(f"input root: {INPUT_ROOT}")
    for p in sorted(INPUT_ROOT.glob("*"))[:20]:
        say(f"  input: {p}")

    _extract_zip_archives(INPUT_ROOT)

    script = _find_file(INPUT_ROOT, "eval_law_retrieval_dense_gpu.py")
    dense = _find_file(INPUT_ROOT, "eval_law_retrieval_dense.py")
    corpus = _find_corpus(INPUT_ROOT)
    config = _find_file(INPUT_ROOT, "config.py")
    law_corpus = _find_file(INPUT_ROOT, "law_corpus.py")

    say(f"found script: {script}")
    say(f"found dense base: {dense}")
    say(f"found corpus: {corpus}")
    say(f"found config.py: {config}")
    say(f"found law_corpus.py: {law_corpus}")

    missing = []
    if script is None:
        missing.append("eval_law_retrieval_dense_gpu.py")
    if dense is None:
        missing.append("eval_law_retrieval_dense.py")
    if corpus is None:
        missing.append("laws.jsonl")
    if config is None:
        missing.append("backend/app/config.py")
    if law_corpus is None:
        missing.append("backend/app/datasets/law_corpus.py")
    if missing:
        for p in sorted(INPUT_ROOT.rglob("*"))[:120]:
            if p.is_file():
                say(f"  file: {p}")
        raise SystemExit(f"dataset is missing required files: {missing}")

    # script is expected at <root>/scripts/...
    src_root = script.parents[1]
    say(f"detected source root: {src_root}")

    # Rebuild target repo cleanly.
    if REPO.exists():
        shutil.rmtree(REPO)
    (REPO / "scripts").mkdir(parents=True, exist_ok=True)
    (REPO / "backend" / "app" / "datasets").mkdir(parents=True, exist_ok=True)
    (REPO / "backend" / "app" / "embeddings").mkdir(parents=True, exist_ok=True)
    (REPO / "artifacts" / "corpus" / "official-unverified" / "rag").mkdir(
        parents=True, exist_ok=True
    )

    def copy_if_exists(rel: str) -> None:
        src = src_root / rel
        dst = REPO / rel
        if src.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            say(f"copied: {rel}")
        else:
            name = pathlib.Path(rel).name
            found = _find_file(INPUT_ROOT, name)
            if found and found.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(found, dst)
                say(f"copied (fallback): {found} -> {rel}")
            else:
                raise SystemExit(f"required file not found in dataset: {rel}")

    for rel in [
        "backend/app/__init__.py",
        "backend/app/config.py",
        "backend/app/datasets/__init__.py",
        "backend/app/datasets/law_corpus.py",
        "backend/app/embeddings/__init__.py",
        "backend/app/embeddings/base.py",
        "backend/app/embeddings/local.py",
        "backend/app/embeddings/mock.py",
        "scripts/eval_law_retrieval_dense.py",
        "scripts/eval_law_retrieval_dense_gpu.py",
    ]:
        copy_if_exists(rel)

    # Corpus: copy to canonical path.
    corpus_dst = REPO / "artifacts/corpus/official-unverified/rag/laws.jsonl"
    shutil.copy2(corpus, corpus_dst)
    say(f"copied corpus: {corpus} -> {corpus_dst} ({corpus_dst.stat().st_size} bytes)")

    # Sanity check: imports work in staged tree.
    check = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys, pathlib; p=pathlib.Path(r'"
                + str(REPO)
                + "'); "
                "sys.path.insert(0,str(p/'scripts')); sys.path.insert(0,str(p/'backend')); "
                "from eval_law_retrieval_dense import build_chunk_index, load_corpus, _sample_pool; "
                "rows=load_corpus(p/'artifacts/corpus/official-unverified/rag/laws.jsonl'); "
                "chunk_ids,texts,meta,indexed=build_chunk_index(rows); "
                "pool=_sample_pool(rows,indexed); "
                "print(f'staged import ok: rows={len(rows)} chunks={len(chunk_ids)} pool={len(pool)}')"
            ),
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    print(check.stdout, flush=True)
    if check.returncode != 0:
        print(check.stderr, file=sys.stderr, flush=True)
        raise SystemExit(f"staged import sanity check failed: {check.returncode}")

    return REPO / "scripts" / "eval_law_retrieval_dense_gpu.py", corpus_dst


def run_eval(script: pathlib.Path, corpus: pathlib.Path) -> None:
    cmd = [
        sys.executable,
        str(script),
        "--corpus",
        str(corpus),
        "--sample-size",
        "300",
        "--seed",
        "42",
        "--model",
        "BAAI/bge-m3",
        "--device",
        "auto",
        "--batch-size",
        "64",
        "--output",
        str(OUTPUT_JSON),
        "--report",
        str(OUTPUT_REPORT),
    ]
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONPATH"] = os.pathsep.join(
        [
            str(REPO / "scripts"),
            str(REPO / "backend"),
            env.get("PYTHONPATH", ""),
        ]
    ).strip(os.pathsep)
    say(f"PYTHONPATH={env['PYTHONPATH']}")
    say("=== running dense eval ===")
    started = time.monotonic()
    proc = subprocess.run(cmd, cwd=str(REPO), env=env, text=True, check=False)
    elapsed = round(time.monotonic() - started, 2)
    say(f"=== eval finished: exit={proc.returncode} elapsed={elapsed}s ===")
    if proc.returncode != 0:
        if OUTPUT_JSON.exists():
            say("output JSON exists despite non-zero exit (unexpected)")
        else:
            say("output JSON was NOT produced (expected on failure)")
        raise SystemExit(proc.returncode)


def print_summary() -> None:
    if not OUTPUT_JSON.exists():
        raise SystemExit(f"result JSON not found: {OUTPUT_JSON}")
    data = json.loads(OUTPUT_JSON.read_text(encoding="utf-8"))
    summary = {
        "status": "ok",
        "provider": data.get("provider"),
        "embedding_model": data.get("embedding_model"),
        "device": data.get("device"),
        "indexed_chunks": data.get("indexed_chunks"),
        "corpus_rows": data.get("corpus_rows"),
        "sample_size": data.get("sample_size"),
        "seed": data.get("seed"),
        "recall_at_1": data.get("recall_at_1"),
        "recall_at_5": data.get("recall_at_5"),
        "recall_at_10": data.get("recall_at_10"),
        "mrr": data.get("mrr"),
        "duration_sec": data.get("duration_sec"),
        "warning": data.get("warning"),
        "output_json": str(OUTPUT_JSON),
        "output_report": str(OUTPUT_REPORT),
    }
    say("=== RESULT SUMMARY ===")
    say(json.dumps(summary, ensure_ascii=False, indent=2))
    # Hard sanity checks for the report.
    if data.get("provider") != "sentence_transformers":
        raise SystemExit(f"unexpected provider: {data.get('provider')}")
    if data.get("device") == "cpu":
        raise SystemExit("run used CPU; GPU measurement required")
    if int(data.get("indexed_chunks", 0)) <= 0:
        raise SystemExit("indexed_chunks is empty")
    if int(data.get("sample_size", 0)) != 300:
        raise SystemExit(f"unexpected sample_size: {data.get('sample_size')}")


def main() -> int:
    say("=== CourtDraft dense retrieval GPU eval ===")
    say(f"python: {sys.version}")
    gpu_info = show_gpu()
    ensure_deps()
    script, corpus = stage_repo()
    run_eval(script, corpus)
    print_summary()
    # Save GPU info alongside result for convenience.
    meta_path = WORK / "retrieval_eval_dense_gpu_meta.json"
    meta = {
        "gpu_info": gpu_info,
        "script": str(script),
        "corpus": str(corpus),
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    say(f"meta: {meta_path}")
    say("=== DONE ===")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        print(f"FATAL: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        raise
