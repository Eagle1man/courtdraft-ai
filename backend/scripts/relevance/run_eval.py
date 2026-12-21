"""Прогон выбора выдержек через Ollama и оценка релевантности.

Скрипт повторяет боевой режим pick: модель получает нумерованные выдержки
из замаскированного текста и возвращает номера. Цитату берёт код из
источника, поэтому оценивается именно выбор, а не умение копировать текст.

Модель и адрес не зашиты в код: аргументы --model/--base-url переопределяют
значения из .env, а без аргументов используются OLLAMA_MODEL и
OLLAMA_BASE_URL. Облачные провайдеры здесь недопустимы (п.44).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.config import LLMProviderName, Settings  # noqa: E402
from app.criminal.excerpts import (  # noqa: E402
    EXCERPT_SCHEMA,
    MAX_ITEMS,
    SYSTEM,
    render,
    resolve_selection,
)
from app.llm import build_llm_provider  # noqa: E402
from app.llm.base import (  # noqa: E402
    LLMError,
    LLMMessage,
    LLMProvider,
    LLMRequest,
    LLMRole,
)
from scripts.relevance.score import (  # noqa: E402
    DEFAULT_BENCHMARK,
    DEFAULT_DATA_DIR,
    MODE_STRATIFIED,
    CaseMetrics,
    PreparedCase,
    ReferenceCase,
    Summary,
    average_summaries,
    first_baseline,
    grade,
    load_benchmark,
    prepare_case,
    random_baseline,
    summarize,
)

DEFAULT_REPORT = DEFAULT_DATA_DIR / "relevance-report.json"
#: Пул кандидатов: 8 частей по 6 выдержек. Больше модель всё равно не выберет.
POOL_LIMIT = 48
BASELINE_SEEDS = 10


@dataclass(frozen=True)
class EvalRow:
    """Результат одного дела: только числа и замечания, без текста выдержек."""

    case_id: str
    metrics: CaseMetrics
    problems: tuple[str, ...]


def _request(prepared: PreparedCase) -> LLMRequest:
    return LLMRequest(
        messages=[
            LLMMessage(role="system", content=SYSTEM),
            LLMMessage(
                role="user",
                content=(
                    f"Дословные выдержки:\n{render(prepared.excerpts)}\n\n"
                    f"Выбери до {MAX_ITEMS} наиболее значимых выдержек. thesis — "
                    "дословная часть выдержки; если выделить часть не можешь, "
                    "повтори выдержку целиком."
                ),
            ),
        ],
        role=LLMRole.REASONING,
        temperature=0.0,
        max_tokens=500,
        reasoning=False,
        json_mode=True,
        json_schema=EXCERPT_SCHEMA,
    )


async def evaluate_case(provider: LLMProvider, prepared: PreparedCase) -> EvalRow:
    """Один запрос к модели и разбор её выбора.

    Ответ модели может быть структурно неверным — resolve_selection тогда
    бросает ValueError. Это ошибка прогона, а не пустой результат: молча
    записать нули значило бы ухудшить метрику из-за формата ответа.
    """
    if not prepared.excerpts:
        return EvalRow(
            case_id=prepared.case.case_id,
            metrics=grade(prepared.case, [], pool=prepared.pool),
            problems=("нет пригодных выдержек",),
        )
    response = await provider.generate(_request(prepared))
    claims, problems = resolve_selection(response.text or "", prepared.excerpts)
    quotes: list[str] = []
    for claim in claims:
        restored, issues = prepared.vault.unmask(claim["quote"])
        if issues:
            problems.append("выбранная выдержка содержит неизвестный токен")
            continue
        quotes.append(restored)
    return EvalRow(
        case_id=prepared.case.case_id,
        metrics=grade(prepared.case, quotes, pool=prepared.pool),
        problems=tuple(problems),
    )


def _baseline_report(
    prepared: Sequence[PreparedCase], *, select: int, seeds: int
) -> dict[str, dict[str, float | int]]:
    """Базлайны на тех же пулах, которые видела модель."""
    first = summarize(
        [
            grade(item.case, first_baseline(item.pool, select), pool=item.pool)
            for item in prepared
        ]
    )
    random_runs = [
        summarize(
            [
                grade(
                    item.case,
                    random_baseline(item.pool, select, seed=seed),
                    pool=item.pool,
                )
                for item in prepared
            ]
        )
        for seed in range(seeds)
    ]
    return {
        "first": first.as_dict(),
        "random": average_summaries(random_runs).as_dict(),
    }


def _print_summary(label: str, summary: Summary) -> None:
    print(
        f"{label}: recall {summary.recall:.2%}, нормы {summary.norm_recall:.2%}, "
        f"точность {summary.precision:.2%}, "
        f"фактов {summary.facts_covered}/{summary.facts_reachable}"
    )


def _load_cases(path: Path, limit: int) -> list[ReferenceCase]:
    cases = load_benchmark(path)
    return cases[:limit] if limit > 0 else cases


def _provider(model: str, base_url: str, timeout: float) -> tuple[LLMProvider, Settings]:
    """Собрать Ollama-провайдера, сохранив остальные значения из .env."""
    defaults = Settings()
    settings = defaults.model_copy(
        update={
            "llm_provider": LLMProviderName.OLLAMA,
            "ollama_enabled": True,
            "ollama_model": model or defaults.ollama_model,
            "ollama_base_url": base_url or defaults.ollama_base_url,
            "ollama_timeout_sec": int(timeout),
        }
    )
    return build_llm_provider(settings), settings


async def _run(args: argparse.Namespace, cases: Sequence[ReferenceCase]) -> int:
    try:
        provider, settings = _provider(args.model, args.base_url, args.timeout)
    except (OSError, ValueError) as exc:
        print(f"ошибка конфигурации: {exc}", file=sys.stderr)
        return 2

    if not await provider.health():
        print(
            f"Ollama недоступна по адресу {settings.ollama_base_url}. "
            "Запустите ollama serve или укажите --base-url.",
            file=sys.stderr,
        )
        return 1

    rows: list[EvalRow] = []
    used: list[PreparedCase] = []
    skipped: list[dict[str, str]] = []
    for position, case in enumerate(cases, start=1):
        prepared = prepare_case(case, mode=MODE_STRATIFIED, limit=POOL_LIMIT)
        if prepared.leaks:
            skipped.append(
                {"case_id": case.case_id, "reason": "маскировка нашла остаточные PII"}
            )
            print(
                f"[{position}/{len(cases)}] {case.case_id}: пропущено, "
                "маскировка нашла остаточные PII",
                file=sys.stderr,
            )
            continue
        try:
            row = await evaluate_case(provider, prepared)
        except (LLMError, ValueError, OSError) as exc:
            # Один сбой модели не должен обнулять отчёт по остальным делам;
            # причина печатается, чтобы её нельзя было принять за пустой выбор.
            print(
                f"[{position}/{len(cases)}] {case.case_id}: ошибка "
                f"{type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
            skipped.append(
                {"case_id": case.case_id, "reason": f"{type(exc).__name__}: {exc}"}
            )
            continue
        rows.append(row)
        used.append(prepared)
        metrics = row.metrics
        print(
            f"[{position}/{len(cases)}] {case.case_id}: "
            f"recall {metrics.facts_covered}/{metrics.facts_reachable} "
            f"({metrics.recall:.0%}), нормы {metrics.norm_hit}/{metrics.norm_total}, "
            f"точность {metrics.precision:.0%}, выдержек {metrics.quotes}",
            flush=True,
        )
        if row.problems:
            print(
                f"  замечаний {len(row.problems)}: {row.problems[0]}",
                file=sys.stderr,
            )

    if not rows:
        print("ошибка: ни одного дела не оценено", file=sys.stderr)
        return 1

    summary = summarize([row.metrics for row in rows])
    baselines = _baseline_report(used, select=MAX_ITEMS, seeds=BASELINE_SEEDS)
    _print_summary("ИТОГО", summary)
    first = baselines["first"]
    random_row = baselines["random"]
    print(
        f"базлайн первые {MAX_ITEMS}: recall {float(first['recall']):.2%}, "
        f"нормы {float(first['norm_recall']):.2%}, "
        f"точность {float(first['precision']):.2%}"
    )
    print(
        f"базлайн случайные {MAX_ITEMS}: recall {float(random_row['recall']):.2%}, "
        f"нормы {float(random_row['norm_recall']):.2%}, "
        f"точность {float(random_row['precision']):.2%}"
    )

    payload = {
        "model": settings.ollama_model,
        "base_url": settings.ollama_base_url,
        "cases": len(rows),
        "summary": summary.as_dict(),
        "baselines": baselines,
        "skipped": skipped,
        "rows": [
            {"case_id": row.case_id, **row.metrics.as_dict(), "problems": list(row.problems)}
            for row in rows
        ],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print("отчёт:", args.out)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Прогнать выбор выдержек через Ollama и посчитать метрику."
    )
    parser.add_argument(
        "--benchmark",
        type=Path,
        default=DEFAULT_BENCHMARK,
        help="benchmark.json, собранный build_benchmark.py",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_REPORT,
        help="куда записать JSON-отчёт (в git не попадает)",
    )
    parser.add_argument(
        "--model",
        default="",
        help="модель Ollama; по умолчанию OLLAMA_MODEL из .env",
    )
    parser.add_argument(
        "--base-url",
        default="",
        help="адрес Ollama; по умолчанию OLLAMA_BASE_URL из .env",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="ограничить число дел; 0 — все",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=300.0,
        help="таймаут одного запроса к модели, секунд",
    )
    args = parser.parse_args(argv)

    try:
        cases = _load_cases(args.benchmark, args.limit)
    except ValueError as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 2
    return asyncio.run(_run(args, cases))


if __name__ == "__main__":
    raise SystemExit(main())
