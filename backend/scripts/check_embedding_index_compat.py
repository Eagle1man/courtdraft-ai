"""Проверка совместимости embedding-индекса с текущими env-настройками.

Только проверка, без записи, без сети, без обращения к Qdrant.
Читает JSON manifest/report и сравнивает provider/model/dimension с текущими
значениями EMBEDDING_PROVIDER / EMBEDDING_MODEL / EMBEDDING_DIMENSION.

Коды выхода:
  0 - совместимо
  2 - несовместимо или в манифесте нет нужных полей
  1 - ошибка использования/чтения
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

_PROVIDER_KEYS = ("embedding_provider", "provider", "embed_provider")
_MODEL_KEYS = ("embedding_model", "model", "embed_model")
_DIM_KEYS = ("embedding_dimension", "embedding_dim", "dimension", "dim", "vector_size")


def _pick(mapping: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in mapping and mapping[key] not in (None, ""):
            return mapping[key]
    return None


def _extract(manifest: dict[str, Any]) -> dict[str, Any]:
    # Поддержка плоского формата и вложенного {"embedding": {...}} / {"settings": {...}}.
    sources: list[dict[str, Any]] = [manifest]
    for key in ("embedding", "embeddings", "settings", "config", "index", "meta"):
        value = manifest.get(key)
        if isinstance(value, dict):
            sources.insert(0, value)
    provider = None
    model = None
    dim = None
    for src in sources:
        if provider is None:
            provider = _pick(src, _PROVIDER_KEYS)
        if model is None:
            model = _pick(src, _MODEL_KEYS)
        if dim is None:
            dim = _pick(src, _DIM_KEYS)
    return {"embedding_provider": provider, "embedding_model": model, "embedding_dimension": dim}


def _normalize_dim(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _normalize_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _load_manifest(path: Path) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8-sig")
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("manifest must be a JSON object")
    return payload


def check(
    manifest_path: Path, *, provider: str, model: str, dimension: int
) -> tuple[bool, list[str], dict[str, Any]]:
    manifest = _load_manifest(manifest_path)
    found = _extract(manifest)
    problems: list[str] = []

    m_provider = _normalize_str(found["embedding_provider"])
    m_model = _normalize_str(found["embedding_model"])
    m_dim = _normalize_dim(found["embedding_dimension"])

    if m_provider is None or m_model is None or m_dim is None:
        missing = []
        if m_provider is None:
            missing.append("embedding_provider")
        if m_model is None:
            missing.append("embedding_model")
        if m_dim is None:
            missing.append("embedding_dimension")
        problems.append("missing_manifest_fields:" + ",".join(missing))
    else:
        if m_provider != provider:
            problems.append(f"provider_mismatch:manifest={m_provider}:env={provider}")
        if m_model != model:
            problems.append(f"model_mismatch:manifest={m_model}:env={model}")
        if m_dim != dimension:
            problems.append(f"dimension_mismatch:manifest={m_dim}:env={dimension}")

    details = {
        "manifest": {
            "embedding_provider": m_provider,
            "embedding_model": m_model,
            "embedding_dimension": m_dim,
        },
        "env": {
            "embedding_provider": provider,
            "embedding_model": model,
            "embedding_dimension": dimension,
        },
        "ok": not problems,
        "problems": problems,
    }
    return (not problems), problems, details


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="Путь к JSON manifest/report")
    parser.add_argument("--provider", default=os.getenv("EMBEDDING_PROVIDER", "mock"))
    parser.add_argument("--model", default=os.getenv("EMBEDDING_MODEL", "BAAI/bge-m3"))
    parser.add_argument(
        "--dimension",
        type=int,
        default=int(os.getenv("EMBEDDING_DIMENSION", "1024")),
    )
    parser.add_argument("--json", action="store_true", help="Печатать JSON-результат")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        ok, _problems, details = check(
            args.manifest,
            provider=str(args.provider),
            model=str(args.model),
            dimension=int(args.dimension),
        )
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(details, ensure_ascii=False, indent=2))
    else:
        status = "OK" if ok else "MISMATCH"
        print(f"[{status}] manifest={args.manifest}")
        print(
            "manifest provider={embedding_provider} model={embedding_model} "
            "dim={embedding_dimension}".format(**details["manifest"])
        )
        print(
            "env      provider={embedding_provider} model={embedding_model} "
            "dim={embedding_dimension}".format(**details["env"])
        )
        for problem in details["problems"]:
            print(f"- {problem}")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
