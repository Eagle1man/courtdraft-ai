"""A/B промптов и режимов цитирования на одном наборе кейсов.

Запуск на ВМ:
    OLLAMA_MODEL=meno-lite-q4 OLLAMA_TIMEOUT_SEC=600 \
      python scripts/eval_prompt_variants.py --per-profile 6

Варианты:
    current — промпт из eval_local_models.py (свободная генерация цитаты);
    copy    — требование дословного копирования;
    select  — выбор готовой выдержки по номеру (тезис пишет модель);
    pick    — продовый режим: выбор выдержки, тезис берётся из источника.

Не меняет продовый код: `pick` вызывает те же функции, что и агент.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.config import LLMProviderName, Settings  # noqa: E402
from app.criminal.agent import _CLAIM_SCHEMA, _verify_claims  # noqa: E402
from app.criminal.excerpts import (  # noqa: E402  # noqa: E402
    EXCERPT_SCHEMA,
    build_excerpts,
    render,
    resolve_selection,
)
from app.criminal.excerpts import (  # noqa: E402
    SYSTEM as EXCERPT_SYSTEM,
)
from app.criminal.vault import CaseVault  # noqa: E402
from app.llm import build_llm_provider  # noqa: E402
from app.llm.base import LLMError, LLMMessage, LLMRequest, LLMRole  # noqa: E402
from scripts.eval_cloud_quality import build_cases  # noqa: E402
from scripts.eval_local_models import SYSTEM as CURRENT_SYSTEM  # noqa: E402

COPY_SYSTEM = (
    "Ты копировщик выдержек, а не автор текста. "
    "Работаешь только с предоставленным материалом.\n"
    "Правила: quote — непрерывный фрагмент материала, скопируй дословно без "
    "исправлений пунктуации, чисел и дат; thesis — короткая часть этого же "
    "quote, тоже дословно. Не пересказывай и не обобщай. "
    "Если не можешь скопировать дословно — верни пустой items. "
    "Не более 2 выдержек."
)

SELECT_SYSTEM = (
    "Ты выбираешь готовую выдержку по номеру, а не пишешь текст сам. "
    "Верни JSON items: quote_id — номер выдержки из списка, "
    "thesis — короткая дословная часть выбранной выдержки, "
    "document_id — из материала. Не придумывай новые выдержки. "
    "Не более 2 выдержек."
)

SELECT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["items"],
    "properties": {
        "items": {
            "type": "array",
            "maxItems": 2,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["quote_id", "thesis", "document_id"],
                "properties": {
                    "quote_id": {"type": "integer", "minimum": 1},
                    "thesis": {"type": "string", "minLength": 5},
                    "document_id": {"type": "string", "minLength": 1},
                },
            },
        }
    },
}

_SENTENCE = re.compile(r"[^.!?\n]{20,300}")


async def _one(provider: Any, case: dict[str, str], system: str) -> tuple[int, int]:
    request = LLMRequest(
        messages=[
            LLMMessage(role="system", content=system),
            LLMMessage(
                role="user",
                content=(
                    f"Материал [{case['document_id']}]:\n{case['text']}\n\n"
                    "Верни items с дословными выдержками."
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
            and thesis in quote
            and quote in case["text"]
        ):
            valid += 1
    return len(items) if isinstance(items, list) else 0, valid


def _candidates(text: str) -> list[str]:
    """Готовые дословные выдержки — модель только выбирает номер."""
    seen: set[str] = set()
    result: list[str] = []
    for match in _SENTENCE.finditer(text):
        piece = match.group(0).strip()
        if len(piece) < 20 or piece in seen:
            continue
        seen.add(piece)
        result.append(piece)
        if len(result) >= 12:
            break
    return result


async def _one_select(provider: Any, case: dict[str, str]) -> tuple[int, int, int]:
    candidates = _candidates(case["text"])
    if not candidates:
        return 0, 0, 0
    listing = "\n".join(f"{index}. {item}" for index, item in enumerate(candidates, 1))
    request = LLMRequest(
        messages=[
            LLMMessage(role="system", content=SELECT_SYSTEM),
            LLMMessage(
                role="user",
                content=(
                    f"Материал [{case['document_id']}]. Выдержки:\n{listing}\n\n"
                    "Верни items с номерами выдержек."
                ),
            ),
        ],
        role=LLMRole.REASONING,
        temperature=0.0,
        max_tokens=400,
        reasoning=False,
        json_mode=True,
        json_schema=SELECT_SCHEMA,
    )
    response = await provider.generate(request)
    try:
        items = json.loads(response.text).get("items", [])
    except (ValueError, AttributeError):
        items = []
    grounded = 0
    valid = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        quote_id = item.get("quote_id")
        if not isinstance(quote_id, int) or not 1 <= quote_id <= len(candidates):
            continue
        quote = candidates[quote_id - 1]
        grounded += 1
        thesis = str(item.get("thesis", ""))
        if (
            thesis
            and thesis in quote
            and str(item.get("document_id", "")) == case["document_id"]
        ):
            valid += 1
    return len(items) if isinstance(items, list) else 0, grounded, valid


async def _one_pick(provider: Any, case: dict[str, str]) -> tuple[int, int]:
    """Продовый режим: маска, готовые выдержки, выбор номера, полный гейт."""
    text = case["text"]
    vault = CaseVault.build(case["document_id"], [text])
    masked, report = vault.mask(text)
    if report.leaks:
        return 0, 0
    excerpts = build_excerpts({case["document_id"]: masked})
    if not excerpts:
        return 0, 0
    request = LLMRequest(
        messages=[
            LLMMessage(role="system", content=EXCERPT_SYSTEM),
            LLMMessage(
                role="user",
                content=(
                    f"Дословные выдержки:\n{render(excerpts)}\n\n"
                    "Выбери до 8 наиболее значимых выдержек."
                ),
            ),
        ],
        role=LLMRole.REASONING,
        temperature=0.0,
        max_tokens=400,
        reasoning=False,
        json_mode=True,
        json_schema=EXCERPT_SCHEMA,
    )
    response = await provider.generate(request)
    try:
        items = json.loads(response.text).get("items", [])
    except (ValueError, AttributeError):
        items = []
    claims, _ = resolve_selection(response.text or "", excerpts)
    verified, _ = _verify_claims(
        claims,
        texts={case["document_id"]: text},
        masked_texts={case["document_id"]: masked},
        vault=vault,
    )
    return len(items) if isinstance(items, list) else 0, len(verified)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--per-profile", type=int, default=6)
    parser.add_argument(
        "--variants",
        default="current,copy,select",
        help="через запятую: current, copy, select",
    )
    args = parser.parse_args()
    wanted = {item.strip() for item in args.variants.split(",") if item.strip()}

    cfg = Settings(
        llm_provider=LLMProviderName.OLLAMA,
        ollama_enabled=True,
        ollama_base_url=os.environ.get("OLLAMA_BASE_URL", "http://100.106.122.50:11434"),
        ollama_model=os.environ.get("OLLAMA_MODEL", "meno-lite-q4"),
        ollama_timeout_sec=int(os.environ.get("OLLAMA_TIMEOUT_SEC", "600")),
    )
    provider = build_llm_provider(cfg)
    cases = build_cases(args.per_profile)

    totals: dict[str, list[int]] = {
        "current": [0, 0], "copy": [0, 0], "select": [0, 0, 0], "pick": [0, 0],
    }
    covered: dict[str, int] = dict.fromkeys(totals, 0)
    failures = 0
    for index, case in enumerate(cases, start=1):
        for name, system in (("current", CURRENT_SYSTEM), ("copy", COPY_SYSTEM)):
            if name not in wanted:
                continue
            try:
                claims, valid = await _one(provider, case, system)
            except LLMError as error:
                failures += 1
                print(f"кейс {index} {name}: {type(error).__name__}", flush=True)
            else:
                totals[name][0] += claims
                totals[name][1] += valid
                covered[name] += 1 if valid else 0
        if "select" in wanted:
            try:
                claims, grounded, valid = await _one_select(provider, case)
            except LLMError as error:
                failures += 1
                print(f"кейс {index} select: {type(error).__name__}", flush=True)
            else:
                totals["select"][0] += claims
                totals["select"][1] += grounded
                totals["select"][2] += valid
                covered["select"] += 1 if valid else 0
        if "pick" in wanted:
            try:
                claims, valid = await _one_pick(provider, case)
            except LLMError as error:
                failures += 1
                print(f"кейс {index} pick: {type(error).__name__}", flush=True)
            else:
                totals["pick"][0] += claims
                totals["pick"][1] += valid
                covered["pick"] += 1 if valid else 0
        if index % 4 == 0:
            print(f"выполнено {index}/{len(cases)}", flush=True)

    if failures:
        print(f"вызовов с ошибкой модели: {failures}", flush=True)

    for name, values in totals.items():
        if name not in wanted:
            continue
        claims, valid = values[0], values[-1]
        rate = valid / claims if claims else 0.0
        extra = f", из источника: {values[1]}" if name == "select" else ""
        print(
            f"{name}: {valid}/{claims} quote-gate ({rate:.1%}){extra}; "
            f"кейсов с цитатой: {covered[name]}/{len(cases)}"
        )


if __name__ == "__main__":
    asyncio.run(main())
