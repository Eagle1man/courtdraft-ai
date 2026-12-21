"""Сырой ответ Ollama на промпт раздела: что именно пришло в JSON.

Нужен, когда провайдер видит пустой текст, а непонятно почему: пустой
`content` бывает от отказа модели, от обрезки по контексту, от ухода
ответа в поле `thinking` и от зацикливания при высоком repeat_penalty.
Это разные причины, и лечатся они по-разному.

Запуск:

    python scripts/ollama_raw_probe.py descriptive --num-ctx 4096 \
        --temperature 0.1 --repeat-penalty 1.05 --system-format system
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.agents.draft_agent import (  # noqa: E402
    NEEDS_REVIEW,
    NO_LAW_FOUND,
    SYSTEM_PROMPT,
    build_section_prompt,
)
from app.agents.evidence_pack import load_template  # noqa: E402
from app.config import Settings  # noqa: E402
from app.db.session import create_engine_and_session  # noqa: E402
from app.models.entities import Case  # noqa: E402
from app.services.draft_service import DraftService  # noqa: E402


async def load_prompt(section_key: str, settings: Settings) -> str:
    async with (
        create_engine_and_session(settings) as (_engine, factory),
        factory() as session,
    ):
        case = (
            await session.execute(select(Case).order_by(Case.created_at).limit(1))
        ).scalars().first()
        assert case is not None
        pack = await DraftService(session).build_pack(case.id)
        template = load_template(name="civil_judgment")
        section = next(
            item for item in template["sections"] if item["key"] == section_key
        )
        prompt, _citations = build_section_prompt(section, pack)
        return prompt


def build_probe_payload(
    *,
    prompt: str,
    model: str,
    num_ctx: int,
    temperature: float,
    repeat_penalty: float,
    max_tokens: int,
    system_format: str,
    reasoning: bool,
) -> dict[str, Any]:
    """Собрать точный JSON для /api/chat, чтобы его можно было перепроверить."""

    system_text = SYSTEM_PROMPT.format(review=NEEDS_REVIEW, no_law=NO_LAW_FOUND)
    if system_format == "system":
        messages = [
            {"role": "system", "content": system_text},
            {"role": "user", "content": prompt},
        ]
    elif system_format == "user-only":
        messages = [{"role": "user", "content": f"{system_text}\n\n{prompt}"}]
    elif system_format == "none":
        messages = [{"role": "user", "content": prompt}]
    else:
        raise ValueError(f"неизвестный формат системного промпта: {system_format}")

    return {
        "model": model,
        "messages": messages,
        "stream": False,
        "think": reasoning,
        "options": {
            "num_ctx": num_ctx,
            "temperature": temperature,
            "repeat_penalty": repeat_penalty,
            "num_predict": max_tokens,
            "keep_alive": "30m",
        },
    }


async def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser()
    parser.add_argument("section")
    parser.add_argument("--num-ctx", type=int, default=4096)
    parser.add_argument("--temperature", type=float, default=0.1)
    parser.add_argument("--repeat-penalty", type=float, default=1.0)
    parser.add_argument(
        "--system-format",
        choices=("system", "user-only", "none"),
        default="system",
        help="как передавать системный промпт в /api/chat",
    )
    parser.add_argument("--max-tokens", type=int, default=420)
    parser.add_argument("--reasoning", action="store_true")
    parser.add_argument("--suffix", default="", help="добавить текст в конец промпта")
    parser.add_argument(
        "--prompt-file",
        default=None,
        help="готовый текст промпта; позволяет проверять Ollama без БД и пайплайна",
    )
    parser.add_argument("--db", default=None, help="путь к SQLite-базе (по умолчанию real-run.db)")
    args = parser.parse_args()

    db_path = Path(args.db) if args.db else ROOT / "data" / "demo" / "output" / "real-run.db"
    settings = Settings().model_copy(
        update={
            "ollama_num_ctx": args.num_ctx,
            "database_url": f"sqlite+aiosqlite:///{db_path.as_posix()}",
        }
    )
    if args.prompt_file:
        prompt = await asyncio.to_thread(
            Path(args.prompt_file).read_text, encoding="utf-8"
        )
    else:
        prompt = await load_prompt(args.section, settings)
    if args.suffix:
        prompt = f"{prompt}\n\n{args.suffix}"

    payload = build_probe_payload(
        prompt=prompt,
        model=settings.ollama_model,
        num_ctx=args.num_ctx,
        temperature=args.temperature,
        repeat_penalty=args.repeat_penalty,
        max_tokens=args.max_tokens,
        system_format=args.system_format,
        reasoning=args.reasoning,
    )
    url = f"{settings.ollama_base_url.rstrip('/')}/api/chat"
    try:
        async with httpx.AsyncClient(timeout=1800) as client:
            response = await client.post(url, json=payload)
            response.raise_for_status()
            data = response.json()
    except httpx.HTTPError as exc:
        print(f"OLLAMA_UNAVAILABLE: {url}: {type(exc).__name__}: {exc}")
        print("Проверьте, что ollama serve запущен и OLLAMA_BASE_URL указывает на него.")
        return 2

    message = data.get("message") or {}
    print(f"model={payload['model']}, system_format={args.system_format}")
    print(f"options={payload['options']}")
    print(f"roles={[m['role'] for m in payload['messages']]}")
    print(f"ключи ответа: {sorted(data)}")
    print(f"ключи message: {sorted(message)}")
    print(f"done_reason={data.get('done_reason')}, eval_count={data.get('eval_count')}")
    print(f"content: {len(message.get('content') or '')} символов")
    print(f"thinking: {len(message.get('thinking') or '')} символов")
    print("--- content ---")
    print((message.get("content") or "")[:300])
    print("--- thinking ---")
    print((message.get("thinking") or "")[:300])

    out = ROOT / "artifacts" / f"ollama-raw-{args.section}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps({"request": payload, "response": data}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"сырой JSON (запрос + ответ): {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
