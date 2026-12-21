"""A/B локальных моделей на том же наборе кейсов, что и облачный прогон.

Запуск на ВМ (через env задаётся модель):

    OLLAMA_MODEL=meno-lite-q4 python scripts/eval_local_models.py --per-profile 10

Ответы проверяются тем же quote-gate: thesis ⊑ quote ⊑ source.
Никаких внешних API-вызовов.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.config import LLMProviderName, Settings  # noqa: E402
from app.criminal.agent import _CLAIM_SCHEMA  # noqa: E402
from app.llm import build_llm_provider  # noqa: E402
from app.llm.base import LLMError, LLMMessage, LLMRequest, LLMRole  # noqa: E402
from scripts.eval_cloud_quality import build_cases  # noqa: E402

SYSTEM = (
    "Работаешь только с предоставленными материалами. Не выдумывай факты, "
    "нормы, даты и суммы. Верни JSON items: thesis обязан быть дословной "
    "подстрокой quote, quote — дословной выдержкой источника. "
    "Это проект аналитической записки, а не готовый судебный акт."
)


async def _one(provider: Any, case: dict[str, str]) -> dict[str, Any]:
    request = LLMRequest(
        messages=[
            LLMMessage(role="system", content=SYSTEM),
            LLMMessage(
                role="user",
                content=(
                    f"Материал [{case['document_id']}]:\n{case['text']}\n\n"
                    "Верни не более 3 тезисов в формате items."
                ),
            ),
        ],
        role=LLMRole.REASONING,
        temperature=0.0,
        max_tokens=600,
        reasoning=False,
        json_mode=True,
        json_schema=_CLAIM_SCHEMA,
    )
    response = await provider.generate(request)
    try:
        items = json.loads(response.text).get("items", [])
    except (ValueError, AttributeError):
        items = []
    valid = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        thesis, quote = str(item.get("thesis", "")), str(item.get("quote", ""))
        if (
            thesis
            and quote
            and str(item.get("document_id", "")) == case["document_id"]
            and thesis_in_quote(thesis, quote)
            and quote in case["text"]
        ):
            valid += 1
    return {
        "profile": case["profile"],
        "document_id": case["document_id"],
        "claims": len(items) if isinstance(items, list) else 0,
        "valid": valid,
        "model": response.model,
        "tokens": response.usage.total_tokens,
        "is_mock": response.is_mock,
    }


def thesis_in_quote(thesis: str, quote: str) -> bool:
    return thesis in quote


async def _run(per_profile: int) -> dict[str, Any]:
    cfg = Settings(
        llm_provider=LLMProviderName.OLLAMA,
        ollama_enabled=True,
        ollama_base_url=os.environ.get(
            "OLLAMA_BASE_URL", "http://100.106.122.50:11434"
        ),
        ollama_model=os.environ.get("OLLAMA_MODEL", "meno-lite-q4"),
        ollama_timeout_sec=int(os.environ.get("OLLAMA_TIMEOUT_SEC", "600")),
    )
    provider = build_llm_provider(cfg)
    cases = build_cases(per_profile)
    results: list[dict[str, Any]] = []
    for index, case in enumerate(cases, start=1):
        try:
            results.append(await _one(provider, case))
        except LLMError as error:
            print(f"остановлено на {index}: {error}", file=sys.stderr)
            break
        if index % 60 == 0:
            print(f"выполнено {index}/{len(cases)}", flush=True)

    summary: dict[str, Any] = {}
    for profile in ("civil", "criminal"):
        rows = [item for item in results if item["profile"] == profile]
        claims = sum(item["claims"] for item in rows)
        valid = sum(item["valid"] for item in rows)
        summary[profile] = {
            "cases": len(rows),
            "claims": claims,
            "valid": valid,
            "rate": round(valid / claims, 4) if claims else 0.0,
        }
    return {
        "format": "courtdraft-local-model-eval/v1",
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "model": os.environ.get("OLLAMA_MODEL", "meno-lite-q4"),
        "summary": summary,
        "results": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--per-profile", type=int, default=10)
    parser.add_argument(
        "--out",
        type=Path,
        default=_BACKEND_DIR.parent / "artifacts" / "eval" / "local_models.json",
    )
    args = parser.parse_args()
    report = asyncio.run(_run(args.per_profile))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    for profile, data in report["summary"].items():
        print(
            f"{profile}: {data['valid']}/{data['claims']} "
            f"quote-gate ({data['rate']:.1%})"
        )
    print(f"отчёт: {args.out}")


if __name__ == "__main__":
    main()
