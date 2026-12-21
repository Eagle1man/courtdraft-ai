"""Сравнить гражданский и уголовный контуры на облачной модели.

Оба контура получают одинаковую задачу: вернуть тезисы с дословными
цитатами из предоставленных материалов. Метрика — quote-gate:
`thesis` должна быть подстрокой `quote`, а `quote` — подстрокой источника.
Никаких придуманных норм, дат и сумм в отчёт не попадает.

Ключ DeepSeek читается из файла по пути в `DEEPSEEK_KEY_FILE`, в выводе
и в отчёте не появляется. Лимит — `CLOUD_BUDGET_RUB` (по умолчанию 10 ₽),
проверяется провайдером до каждого вызова.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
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
from app.llm.openai_provider import OpenAIProvider  # noqa: E402

SYSTEM = (
    "Работаешь только с предоставленными материалами. Не выдумывай факты, "
    "нормы, даты и суммы. Верни JSON сitems: каждый thesis обязан быть "
    "дословной подстрокой quote, а quote — дословной выдержкой источника. "
    "Это проект аналитической записки, а не готовый судебный акт."
)

def _case(profile: str, number: int, text: str) -> dict[str, str]:
    return {"profile": profile, "document_id": f"{profile}-{number}", "text": text}


BASE_CASES: list[dict[str, str]] = [
    _case("civil", 1,
          "Судебный акт. Ответчик не исполнил обязательство по договору. "
          "Истец просит взыскать задолженность. Суд считает требование "
          "установленным. Решил: требование удовлетворить частично."),
    _case("civil", 2,
          "Судебный акт. Истец заявил требование о возврате суммы. Материалы "
          "содержат объяснения сторон. Суд установил, что срок давности не "
          "пропущен. Решил: требование удовлетворить."),
    _case("civil", 3,
          "Судебный акт. Истец ссылается на расписку. Расписка в материалах "
          "отсутствует. Ответчик отрицает получение суммы. Суд отмечает "
          "недостаточность доказательств. Решил: отказать."),
    _case("civil", 4,
          "Судебный акт. Истец утверждает о передаче суммы. Ответчик "
          "утверждает о возврате суммы. Документы подтверждают только "
          "передачу. Суд оценил объяснения сторон. Решил: взыскать сумму."),
    _case("civil", 5,
          "Судебный акт. Истец просит компенсацию морального вреда. Материалы "
          "не содержат сведений о причинении вреда. Суд не находит оснований. "
          "Решил: отказать."),
    _case("civil", 6,
          "Судебный акт. Наниматель отказался от договора найма. Истец просит "
          "взыскать неустойку. Договор содержит условие о неустойке. Суд "
          "проверил расчёт. Решил: взыскать неустойку."),
    _case("civil", 7,
          "Судебный акт. Истец заявляет о принятии наследства. Другой участник "
          "спора возражает. Сведения о принятии наследства в материалах "
          "отсутствуют. Суд отказал в удовлетворении требования."),
    _case("civil", 8,
          "Судебный акт. Покупатель заявил о недостатке товара. Ответчик "
          "признал недостаток. Гарантийный срок не истёк. Суд взыскал "
          "стоимость устранения недостатка."),
    _case("civil", 9,
          "Судебный акт. Работник оспаривает увольнение. Приказ об увольнении "
          "в материалах отсутствует. Суд не может проверить законность. "
          "Решил: восстановить работника на прежней работе."),
    _case("civil", 10,
          "Судебный акт. Истец просит взыскать средства на содержание ребёнка. "
          "Ответчик не представил доказательства дохода. Суд определил "
          "размер взыскания. Решил: удовлетворить требование частично."),
    _case("civil", 11,
          "Судебный акт. Истец требует возврата займа. Договор займа "
          "представлен без подписи ответчика. Суд не признал требование "
          "доказанным. Решил: отказать."),
    _case("civil", 12,
          "Судебный акт. Исполнитель представил акт приёмки работ. Заказчик "
          "возражает против качества. Экспертиза не проводилась. Суд "
          "удовлетворил требование об оплате."),
    _case("criminal", 1,
          "Материалы защиты. Указано на отсутствие защитника при ознакомлении "
          "с делом. Показания <ФИО1> не подтверждены другими источниками. "
          "Процессуальное событие в протоколе отсутствует."),
    _case("criminal", 2,
          "Материалы защиты. Изъятие документа произошло без протокола. "
          "Понятые не участвовали. Указано ст. 75 УПК РФ. Ходатайство "
          "заявлено защитой."),
    _case("criminal", 3,
          "Материалы защиты. Алиби проверке не подвергалось. Свидетель "
          "<ФИО1> не допрашивался. Сведения в протоколе отсутствуют. "
          "Защита просит проверить доводы."),
    _case("criminal", 4,
          "Материалы защиты. Доказательство получено с нарушением порядка. "
          "Указано ст. 75 УПК РФ. Иных доказательств вины в материалах "
          "не содержится."),
    _case("criminal", 5,
          "Материалы защиты. Показания <ФИО1> противоречат объяснениям "
          "<ФИО2>. Противоречия не устранены. Защита заявляет о "
          "неполноте проверки."),
    _case("criminal", 6,
          "Материалы защиты. Указано на презумпцию невиновности. Обвинение "
          "основано на предположении. Доказательств, подтверждающих вывод, "
          "в материалах нет."),
    _case("criminal", 7,
          "Материалы защиты. Экспертное заключение в материалах отсутствует. "
          "Вывод о размере ущерба не подтверждён. Защита просит назначить "
          "проверку."),
    _case("criminal", 8,
          "Материалы защиты. Обыск проведён без понятых. Протокол обыска "
          "составлен после окончания действия. Указано на процессуальное "
          "нарушение."),
    _case("criminal", 9,
          "Материалы защиты. В протоколе нет сведений о разъяснении прав. "
          "Защитник не участвовал. Процедура не подтверждена источником."),
    _case("criminal", 10,
          "Материалы защиты. Защита заявляет о пропуске срока давности. "
          "Материалы не содержат сведений о приостановлении течения срока. "
          "Требуется проверка специалистом."),
    _case("criminal", 11,
          "Материалы защиты. Указано на принуждение при даче объяснений. "
          "Протокол не отражает обстоятельства. Иных подтверждений в "
          "материалах нет."),
    _case("criminal", 12,
          "Материалы защиты. Обвинительный вывод не основан на доказательствах. "
          "Указание на норму не подтверждено текстом источника. "
          "Требуется проверка."),
]


MODIFIERS: tuple[str, ...] = (
    "Материалы проверены.",
    "Документ не представлен.",
    "Объяснения сторон противоречат друг другу.",
    "Сведения в источнике отсутствуют.",
    "Требуется проверка специалистом.",
    "Довод заявлен защитой.",
    "Суд оценил представленные доказательства.",
    "Иной источник не назван.",
    "Процедура не подтверждена.",
    "Обстоятельство установлено.",
    "Обстоятельство не установлено.",
    "Ссылка на норму не подтверждена текстом.",
    "Ходатайство заявлено участником.",
    "Доказательство не оценено.",
    "Противоречие не устранено.",
    "Срок не назван.",
    "Сумма не подтверждена источником.",
    "Событие в протоколе отсутствует.",
    "Показания не подтверждены.",
    "Заключение не представлено.",
    "Решение мотивировано.",
    "Решение не мотивировано.",
    "Обязательство признано.",
    "Обязательство оспаривается.",
    "Возражение заявлено.",
    "Возражение не доказано.",
    "Источник указан.",
    "Источник не указан.",
    "Проверка проведена.",
    "Проверка не проведена.",
)


def build_cases(per_profile: int) -> list[dict[str, str]]:
    """Сгенерировать по N кейсов на профиль из базовых шаблонов.

    Это не 360 новых юридических сюжетов: 12 базовых ситуаций × 30 нейтральных
    уточнений. Это увеличивает объём выборки, но не разнообразие сюжетов.
    """
    n = max(1, int(per_profile))
    cases: list[dict[str, str]] = []
    for profile in ("civil", "criminal"):
        bases = [item for item in BASE_CASES if item["profile"] == profile]
        for index in range(n):
            base = bases[index % len(bases)]
            modifier = MODIFIERS[(index // len(bases)) % len(MODIFIERS)]
            cases.append(
                _case(profile, index + 1, f"{base['text']} {modifier}")
            )
    return cases


def _build_provider() -> OpenAIProvider:
    key_file = os.environ.get("DEEPSEEK_KEY_FILE", "")
    if not key_file:
        raise SystemExit("не задан DEEPSEEK_KEY_FILE")
    key = Path(key_file).read_text(encoding="utf-8-sig").strip()
    if not key:
        raise SystemExit("файл ключа пуст")

    cfg = Settings(
        llm_provider=LLMProviderName.OPENAI,
        allow_cloud_llm=True,
        openai_api_key=key,
        openai_base_url=os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
        openai_model=os.environ.get("DEEPSEEK_MODEL", "deepseek-chat"),
        openai_model_auto=False,
        cloud_budget_rub=float(os.environ.get("CLOUD_BUDGET_RUB", "10")),
    )
    provider = build_llm_provider(cfg)
    if not isinstance(provider, OpenAIProvider):
        raise SystemExit("провайдер не OpenAI-совместимый")
    return provider


async def _one_case(provider: OpenAIProvider, case: dict[str, str]) -> dict[str, Any]:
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
        payload = json.loads(response.text)
        items = payload.get("items", [])
    except (ValueError, AttributeError):
        items = []
    valid = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        thesis = str(item.get("thesis", ""))
        quote = str(item.get("quote", ""))
        document_id = str(item.get("document_id", ""))
        if (
            thesis
            and quote
            and document_id == case["document_id"]
            and thesis in quote
            and quote in case["text"]
        ):
            valid += 1
    return {
        "profile": case["profile"],
        "document_id": case["document_id"],
        "claims": len(items) if isinstance(items, list) else 0,
        "valid": valid,
        "usage": {
            "prompt_tokens": response.usage.prompt_tokens,
            "completion_tokens": response.usage.completion_tokens,
        },
        "spent_rub": round(provider.spent_rub, 4),
        "model": response.model,
    }


def _wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Доверительный интервал 95% для доли (без внешних зависимостей)."""
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (round(max(0.0, centre - margin), 4), round(min(1.0, centre + margin), 4))


def _compare(k1: int, n1: int, k2: int, n2: int) -> dict[str, float | str]:
    """Разница долей и приблизительный z-тест для двух независимых выборок."""
    if not n1 or not n2:
        return {"difference": 0.0, "z": 0.0, "p": 1.0, "method": "insufficient_data"}
    p1, p2 = k1 / n1, k2 / n2
    pooled = (k1 + k2) / (n1 + n2)
    se = math.sqrt(pooled * (1 - pooled) * (1 / n1 + 1 / n2))
    if se == 0:
        return {"difference": round(p1 - p2, 4), "z": 0.0, "p": 1.0, "method": "zero_variance"}
    z = (p1 - p2) / se
    return {
        "difference": round(p1 - p2, 4),
        "z": round(z, 3),
        "p": round(math.erfc(abs(z) / math.sqrt(2)), 4),
        "method": "two_proportion_z_approx",
    }


async def _run(per_profile: int) -> tuple[dict[str, Any], Path]:
    provider = _build_provider()
    cases = build_cases(per_profile)
    results: list[dict[str, Any]] = []
    stopped = ""
    for index, case in enumerate(cases, start=1):
        try:
            results.append(await _one_case(provider, case))
        except LLMError as error:
            stopped = str(error)
            break
        if index % 60 == 0:
            print(f"выполнено {index}/{len(cases)}", flush=True)

    summary: dict[str, Any] = {}
    for profile in ("civil", "criminal"):
        rows = [item for item in results if item["profile"] == profile]
        claims = sum(item["claims"] for item in rows)
        valid = sum(item["valid"] for item in rows)
        cases_ok = sum(1 for item in rows if item["valid"] > 0)
        summary[profile] = {
            "cases": len(rows),
            "claims": claims,
            "valid": valid,
            "rate": round(valid / claims, 4) if claims else 0.0,
            "ci95_claims": _wilson(valid, claims),
            "cases_with_valid": cases_ok,
            "case_rate": round(cases_ok / len(rows), 4) if rows else 0.0,
        }

    comparison = _compare(
        summary["civil"]["valid"], summary["civil"]["claims"],
        summary["criminal"]["valid"], summary["criminal"]["claims"],
    )

    report: dict[str, Any] = {
        "format": "courtdraft-cloud-quality/v1",
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "budget_rub": provider.budget_rub,
        "spent_rub": round(provider.spent_rub, 4),
        "cases_per_profile": per_profile,
        "generation": "12 базовых ситуаций × нейтральные уточнения",
        "stopped": stopped,
        "summary": summary,
        "comparison": comparison,
        "results": results,
        "note": (
            "Синтетические тексты без персональных данных. Метрика — доля "
            "тезисов, прошедших quote-gate. Интервалы и p-value приблизительные "
            "при маленьком объёме выборки."
        ),
    }
    out = Path(
        os.environ.get(
            "EVAL_OUT",
            str(_BACKEND_DIR.parent / "artifacts" / "eval" / "deepseek_quality.json"),
        )
    )
    for profile in ("civil", "criminal"):
        item = summary[profile]
        print(
            f"{profile}: дел {item['cases']}, тезисов {item['claims']}, "
            f"прошли quote-gate {item['valid']} ({item['rate']:.1%}), "
            f"ДИ95={item['ci95_claims']}"
        )
    print(
        f"разница долей: {comparison['difference']:+.3f}, "
        f"z={comparison['z']}, p≈{comparison['p']}"
    )
    print(f"расход: {provider.spent_rub:.2f} руб из {provider.budget_rub:.2f} руб")
    if stopped:
        print(f"остановлено: {stopped}")
    print(f"отчёт: {out}")
    return report, out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--per-profile",
        type=int,
        default=12,
        help="сколько кейсов на каждый профиль (по умолчанию 12)",
    )
    args = parser.parse_args()
    report, out = asyncio.run(_run(args.per_profile))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
