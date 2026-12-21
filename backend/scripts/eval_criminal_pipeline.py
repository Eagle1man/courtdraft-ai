"""Стенд замера уголовного пайплайна P0+P1: приёмка, ремонт, best-of-N.

Что измеряется
--------------
Скрипт прогоняет **весь** `run_analysis` (шесть шагов оркестратора), подставляя
провайдера инъекцией. Нас интересует не детерминированная часть, а внешний шаг:

* сколько пунктов quote-gate принял и сколько отклонил;
* сколько вызовов модели сделал ремонт и сколько отклонённых пунктов он
  действительно исправил (добавил новый принятый пункт);
* какой из вариантов best-of-N победил;
* gate pass rate на кейс и агрегат;
* время на кейс.

Метрики ремонта и best-of вычисляются по перехваченным запросам/ответам:
агент не публикует счётчик вызовов, поэтому провайдер оборачивается
`RecordingProvider`, а ответы повторно прогоняются через тот же
`_evaluate_selection`, что и в проде. Цитаты при этом не переписываются.

Почему в настройках `LLM_PROVIDER=openai`
-----------------------------------------
Политика уголовного контура (`app/criminal/policy.py`) пропускает внешний шаг
только при `ALLOW_CLOUD_LLM=true` и `LLM_PROVIDER=openai`. Стенд проверяет не
политику, а пайплайн выбора/ремонта, поэтому на время замера выставляет эти
флаги. Провайдер передаётся напрямую: по умолчанию fake, для live — локальная
Ollama. Это не меняет `.env` и не является обходом политики в проде.

Запуск (из `backend/`)
----------------------
Fake, встроенные синтетические кейсы::

    python scripts/eval_criminal_pipeline.py --provider fake --cases builtin

Live на 24 кейсах на ВМ (Ollama поднята рядом; JSON готовит главный агент
из синтетического корпуса, см. формат ниже)::

    python scripts/eval_criminal_pipeline.py \
        --provider ollama \
        --cases /path/to/criminal_24.json \
        --limit 24 --best-of 2 --repair-attempts 2 \
        --model meno-lite-q4 --base-url http://127.0.0.1:11434 \
        --out /path/to/reports/criminal_p0p1.json

Формат JSON-кейсов::

    {"cases": [
      {"id": "synthetic-01",
       "expected_codes": ["..."],          # опционально
       "expected_facts": ["ходатайство"],  # опционально
       "documents": [
         {"id": "doc-1", "text": "...", "type": "EVIDENCE", "label": "материал"}
       ]}
    ]}

`documents` можно передать и словарём `{"doc-1": "текст"}`. `type` по
умолчанию `EVIDENCE`: политика не отправляет модели протоколы и медицину.
Реальные тексты дел и ПД в стенд не кладутся — только синтетика.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.config import (  # noqa: E402
    CriminalClaimMode,
    LLMProviderName,
    Settings,
)
from app.criminal.agent import (  # noqa: E402
    AnalysisResult,
    _attempt_score,
    _AttemptOutcome,
    _evaluate_selection,
    _external_documents,
    run_analysis,
)
from app.criminal.excerpts import (  # noqa: E402
    Excerpt,
    build_excerpts,
    render,
)
from app.criminal.policy import Consent  # noqa: E402
from app.criminal.vault import CaseVault  # noqa: E402
from app.llm.base import (  # noqa: E402
    LLMProvider,
    LLMRequest,
    LLMResponse,
)
from app.verification.laws import LawRegistry  # noqa: E402

#: Маркер промпта ремонта из `agent._repair_instruction`. По нему стенд
#: отличает вызов ремонта от первичной генерации, не заглядывая в приватное
#: состояние агента.
REPAIR_MARKER = "Отклонённые пункты и причина"
#: Маркер списка допустимых номеров в промпте ремонта.
_ALLOWED_IDS = re.compile(r"Допустимые номера выдержек:\s*([0-9,\s]+)")
#: Строка каталога выдержек в первичном промпте: «1. [doc-1] текст».
_EXCERPT_LINE = re.compile(r"^(\d+)\.\s*\[", re.MULTILINE)
#: Ответ модели больше этого не бывает в проде (`excerpts.MAX_RESPONSE_CHARS`).
_MAX_CASE_ID = 128


class EvalError(RuntimeError):
    """Понятная ошибка стенда: печатается без стектрейса."""


# ── Описание кейса ──────────────────────────────────────────────────────────


@dataclass(frozen=True)
class DocumentSpec:
    """Один документ кейса. Только синтетический текст."""

    document_id: str
    text: str
    source_type: str = "EVIDENCE"
    label: str = ""


@dataclass(frozen=True)
class FakeScript:
    """Сценарий fake-провайдера: варианты best-of и ответы ремонта.

    Строки — готовые ответы модели в формате `select` (`{"items": [...]}`).
    Если сценарий не задан, fake-провайдер собирает ответ по номерам выдержек
    из промпта: первый вариант — два хороших пункта и один несуществующий
    номер, второй — три хороших, ремонт — три хороших.
    """

    initial: tuple[str, ...] = ()
    repairs: tuple[str, ...] = ()


@dataclass(frozen=True)
class CaseSpec:
    """Кейс стенда: документы, ожидания и (опционально) сценарий fake."""

    case_id: str
    documents: tuple[DocumentSpec, ...]
    expected_codes: tuple[str, ...] = ()
    expected_facts: tuple[str, ...] = ()
    fake: FakeScript | None = None


@dataclass(frozen=True)
class EvalOptions:
    """Параметры прогона, общие для всех кейсов."""

    provider: str = "fake"
    model: str = ""
    base_url: str = ""
    repair_attempts: int = 2
    best_of: int = 1
    timeout_sec: int = 600


# ── Ответы fake-провайдера ──────────────────────────────────────────────────


def selection_response(*quote_ids: int) -> str:
    """Ответ режима `select`: только номера выдержек, цитату берёт код."""
    return json.dumps(
        {
            "items": [
                {"quote_id": quote_id, "thesis": "дословная выдержка"}
                for quote_id in quote_ids
            ]
        },
        ensure_ascii=False,
    )


def _ids_from_initial(user_content: str) -> list[int]:
    numbers = [int(match.group(1)) for match in _EXCERPT_LINE.finditer(user_content)]
    # Сохраняем порядок появления и убираем дубли: номера выдержек сквозные.
    return list(dict.fromkeys(numbers))


def _ids_from_repair(user_content: str) -> list[int]:
    match = _ALLOWED_IDS.search(user_content)
    if match is None:
        return []
    return [int(item) for item in re.findall(r"\d+", match.group(1))]


def _heuristic_initial(user_content: str, variant: int) -> str:
    numbers = _ids_from_initial(user_content)
    if not numbers:
        return selection_response()
    if variant == 0:
        # Валидный JSON: два хороших пункта и один номер вне списка. Именно
        # такой ответ включает частичную приёмку и повод для ремонта.
        return selection_response(*numbers[:2], 999)
    return selection_response(*numbers[:3])


def _heuristic_repair(user_content: str) -> str:
    numbers = _ids_from_repair(user_content)
    return selection_response(*numbers[:3])


class ScriptedProvider:
    """Детерминированный провайдер без сети.

    Сценарий задаётся на кейс. Если его нет — ответ строится по номерам
    выдержек, которые уже есть в промпте, поэтому сеть не нужна ни при каком
    наборе кейсов.
    """

    name = "fake"

    def __init__(self, script: FakeScript | None = None) -> None:
        self._script = script
        self._initial_calls = 0
        self._repair_calls = 0

    async def generate(self, request: LLMRequest) -> LLMResponse:
        user_content = request.messages[-1].content if request.messages else ""
        if REPAIR_MARKER in user_content:
            text = self._repair_text(user_content, self._repair_calls)
            self._repair_calls += 1
        else:
            text = self._initial_text(user_content, self._initial_calls)
            self._initial_calls += 1
        return LLMResponse(
            text=text,
            model="fake-scenario",
            provider=self.name,
            is_mock=True,
        )

    async def generate_json(
        self,
        request: LLMRequest,
        *,
        default: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        del request
        return dict(default or {})

    async def health(self) -> bool:
        return True

    def _initial_text(self, user_content: str, index: int) -> str:
        if self._script is not None and self._script.initial:
            return self._script.initial[min(index, len(self._script.initial) - 1)]
        return _heuristic_initial(user_content, index)

    def _repair_text(self, user_content: str, index: int) -> str:
        if self._script is not None and self._script.repairs:
            return self._script.repairs[min(index, len(self._script.repairs) - 1)]
        return _heuristic_repair(user_content)


class RecordingProvider:
    """Обёртка, запоминающая каждый запрос и ответ модели.

    Нужна для метрик ремонта и best-of: сам агент счётчики не публикует.
    """

    def __init__(self, inner: LLMProvider) -> None:
        self._inner = inner
        self.name = inner.name
        self.records: list[tuple[LLMRequest, LLMResponse]] = []
        self.attempts = 0

    async def generate(self, request: LLMRequest) -> LLMResponse:
        self.attempts += 1
        response = await self._inner.generate(request)
        self.records.append((request, response))
        return response

    async def generate_json(
        self,
        request: LLMRequest,
        *,
        default: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self._inner.generate_json(request, default=default)

    async def health(self) -> bool:
        return await self._inner.health()


# ── Подготовка кейса ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _Prepared:
    """Ровно то, что агент отправляет модели в режиме `select`."""

    texts: dict[str, str]
    masked: dict[str, str]
    vault: CaseVault
    excerpts: list[Excerpt]
    payload: str
    labels: dict[str, str]
    types: dict[str, str]


def _prepare(case: CaseSpec) -> _Prepared:
    texts = {document.document_id: document.text for document in case.documents}
    labels = {document.document_id: document.label for document in case.documents}
    types = {document.document_id: document.source_type for document in case.documents}
    vault = CaseVault.build(case.case_id, list(texts.values()))
    masked: dict[str, str] = {}
    for document_id, text in texts.items():
        masked[document_id], _ = vault.mask(text)
    excerpts = build_excerpts(
        _external_documents(masked, source_labels=labels, source_types=types)
    )
    return _Prepared(
        texts=texts,
        masked=masked,
        vault=vault,
        excerpts=excerpts,
        payload=render(excerpts),
        labels=labels,
        types=types,
    )


def _eval_settings(options: EvalOptions) -> Settings:
    # Политика пропускает внешний шаг только для «облачного» провайдера;
    # стенд замера выставляет флаги и подставляет провайдера напрямую.
    return Settings(
        allow_cloud_llm=True,
        llm_provider=LLMProviderName.OPENAI,
        criminal_claim_mode=CriminalClaimMode.SELECT,
        criminal_claim_repair_attempts=options.repair_attempts,
        criminal_claim_best_of=options.best_of,
        criminal_claim_best_of_temperature=0.7,
    )


def _consent(case_id: str) -> Consent:
    return Consent(
        case_id=case_id,
        granted_by="eval-criminal-pipeline",
        granted_at=datetime.now(UTC),
        tasks=("abstract_legal_reasoning",),
        client_informed=True,
    )


# ── Метрики по перехваченным ответам ────────────────────────────────────────


def _outcome(
    text: str,
    prepared: _Prepared,
) -> _AttemptOutcome | None:
    try:
        return _evaluate_selection(
            text or "",
            prepared.excerpts,
            texts=prepared.texts,
            masked_texts=prepared.masked,
            vault=prepared.vault,
        )
    except ValueError:
        return None


def _best_winner(
    initial: Sequence[str],
    prepared: _Prepared,
) -> tuple[int | None, set[str]]:
    """Первый вариант с максимальным score; None — все ответы негодные."""
    winner_index: int | None = None
    winner_keys: set[str] = set()
    best_score: tuple[int, int, int, int] | None = None
    for index, text in enumerate(initial, 1):
        outcome = _outcome(text, prepared)
        if outcome is None:
            continue
        score = _attempt_score(outcome)
        if best_score is None or score > best_score:
            best_score = score
            winner_index = index
            winner_keys = set(outcome.accepted_keys)
    return winner_index, winner_keys


def _repaired_count(
    repairs: Sequence[str],
    winner_keys: set[str],
    prepared: _Prepared,
) -> int:
    """Сколько новых принятых пунктов добавил ремонт (без дублей)."""
    seen = set(winner_keys)
    repaired = 0
    for text in repairs:
        outcome = _outcome(text, prepared)
        if outcome is None:
            continue
        for key in outcome.accepted_keys:
            if key not in seen:
                seen.add(key)
                repaired += 1
    return repaired


def _case_status(result: AnalysisResult) -> str:
    if not result.cloud_used_view():
        return "SKIPPED"
    codes = {finding.code for finding in result.findings_view()}
    if "CLOUD_FAILED" in codes:
        return "ERROR"
    if "CLOUD_INVALID_RESPONSE" in codes:
        return "INVALID"
    if "CLOUD_QUOTE_GATE_PARTIAL" in codes:
        return "PARTIAL"
    if "CLOUD_QUOTE_GATE_FAILED" in codes:
        return "FAILED"
    if result.cloud_claims_view():
        return "ACCEPTED"
    return "EMPTY"


def _finding_reason(result: AnalysisResult, code: str) -> str:
    for finding in result.findings_view():
        if finding.code == code:
            return finding.reason
    return ""


# ── Отчёт ───────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class CaseReport:
    """Результат одного кейса. Ключи совпадают с ТЗ на стенд."""

    case_id: str
    status: str
    accepted: int
    rejected: int
    problems: list[str]
    calls: int
    repair_calls: int
    repaired: int
    best_of_winner: int | None
    pass_rate: float
    duration: float
    finding_codes: list[str]
    cloud_decision: str
    error: str
    expected_code_hits: int
    expected_codes_total: int
    expected_fact_hits: int
    expected_facts_total: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "status": self.status,
            "accepted": self.accepted,
            "rejected": self.rejected,
            "problems": list(self.problems),
            "calls": self.calls,
            "repair_calls": self.repair_calls,
            "repaired": self.repaired,
            "best_of_winner": self.best_of_winner,
            "pass_rate": self.pass_rate,
            "duration": self.duration,
            "finding_codes": list(self.finding_codes),
            "cloud_decision": self.cloud_decision,
            "error": self.error,
            "expected_code_hits": self.expected_code_hits,
            "expected_codes_total": self.expected_codes_total,
            "expected_fact_hits": self.expected_fact_hits,
            "expected_facts_total": self.expected_facts_total,
        }


@dataclass(frozen=True)
class EvalReport:
    """Агрегат по всем кейсам."""

    provider: str
    model: str
    best_of: int
    repair_attempts: int
    cases: list[CaseReport]
    duration: float

    def aggregate(self) -> dict[str, Any]:
        accepted = sum(case.accepted for case in self.cases)
        rejected = sum(case.rejected for case in self.cases)
        denominator = accepted + rejected
        statuses = Counter(case.status for case in self.cases)
        winners = Counter(
            str(case.best_of_winner)
            for case in self.cases
            if case.best_of_winner is not None
        )
        return {
            "cases": len(self.cases),
            "status_counts": dict(sorted(statuses.items())),
            "accepted": accepted,
            "rejected": rejected,
            "pass_rate": accepted / denominator if denominator else 0.0,
            "calls": sum(case.calls for case in self.cases),
            "repair_calls": sum(case.repair_calls for case in self.cases),
            "repaired": sum(case.repaired for case in self.cases),
            "best_of_winners": dict(sorted(winners.items())),
            "expected_code_hits": sum(case.expected_code_hits for case in self.cases),
            "expected_codes_total": sum(
                case.expected_codes_total for case in self.cases
            ),
            "expected_fact_hits": sum(case.expected_fact_hits for case in self.cases),
            "expected_facts_total": sum(
                case.expected_facts_total for case in self.cases
            ),
            "duration": self.duration,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "config": {
                "best_of": self.best_of,
                "repair_attempts": self.repair_attempts,
            },
            "aggregate": self.aggregate(),
            "cases": [case.to_dict() for case in self.cases],
        }


async def evaluate_case(
    case: CaseSpec,
    *,
    provider: LLMProvider,
    options: EvalOptions,
) -> CaseReport:
    """Прогнать один кейс через `run_analysis` и посчитать метрики."""
    started = time.perf_counter()
    prepared = _prepare(case)
    recording = RecordingProvider(provider)
    result: AnalysisResult | None = None
    error = ""
    try:
        result = await run_analysis(
            case_id=case.case_id,
            texts=prepared.texts,
            vault=prepared.vault,
            settings=_eval_settings(options),
            registry=LawRegistry(),
            source_labels=prepared.labels,
            source_types=prepared.types,
            cloud_provider=recording,
            consent=_consent(case.case_id),
        )
    except Exception as exc:  # noqa: BLE001 - стенд не должен падать на кейсе
        error = f"{type(exc).__name__}: {exc}"[:300]

    if result is None:
        return CaseReport(
            case_id=case.case_id,
            status="ERROR",
            accepted=0,
            rejected=0,
            problems=[],
            calls=recording.attempts,
            repair_calls=0,
            repaired=0,
            best_of_winner=None,
            pass_rate=0.0,
            duration=time.perf_counter() - started,
            finding_codes=[],
            cloud_decision="",
            error=error or "агент не вернул результат",
            expected_code_hits=0,
            expected_codes_total=len(case.expected_codes),
            expected_fact_hits=0,
            expected_facts_total=len(case.expected_facts),
        )

    expected_initial = min(8, max(1, options.best_of))
    initial_records = recording.records[:expected_initial]
    repair_records = recording.records[expected_initial:]
    initial_texts = [
        response.text or ""
        for request, response in initial_records
        if REPAIR_MARKER not in (request.messages[-1].content if request.messages else "")
    ]
    # Если ремонт почему-то начался раньше (не должно), не считаем его
    # первичным вариантом: best-of относится только к генерациям без маркера.
    repair_texts = [
        response.text or ""
        for request, response in repair_records
        if REPAIR_MARKER in (request.messages[-1].content if request.messages else "")
    ]
    winner, winner_keys = _best_winner(initial_texts, prepared)
    claims = result.cloud_claims_view()
    problems = list(result.unmask_problems_view())
    finding_codes = [finding.code for finding in result.findings_view()]
    accepted = len(claims)
    rejected = len(problems)
    status = _case_status(result)
    error = _finding_reason(result, "CLOUD_FAILED") if status == "ERROR" else ""
    facts_hit = sum(
        1
        for fact in case.expected_facts
        if any(fact.casefold() in claim.quote.casefold() for claim in claims)
    )
    return CaseReport(
        case_id=case.case_id,
        status=status,
        accepted=accepted,
        rejected=rejected,
        problems=problems,
        calls=recording.attempts,
        repair_calls=len(repair_texts),
        repaired=_repaired_count(repair_texts, winner_keys, prepared),
        best_of_winner=winner,
        pass_rate=accepted / (accepted + rejected) if accepted + rejected else 0.0,
        duration=time.perf_counter() - started,
        finding_codes=finding_codes,
        cloud_decision=result.cloud_decision_view(),
        error=error,
        expected_code_hits=sum(
            1 for code in case.expected_codes if code in finding_codes
        ),
        expected_codes_total=len(case.expected_codes),
        expected_fact_hits=facts_hit,
        expected_facts_total=len(case.expected_facts),
    )


def _ollama_provider(options: EvalOptions) -> LLMProvider:
    # Импорт внутри функции: fake-прогон не должен даже загружать httpx-путь.
    from app.llm.ollama_provider import OllamaProvider

    if not options.model:
        raise EvalError(
            "не задана модель Ollama: передайте --model или задайте OLLAMA_MODEL"
        )
    base_url = options.base_url or "http://127.0.0.1:11434"
    return OllamaProvider(
        base_url=base_url,
        model=options.model,
        timeout_sec=options.timeout_sec,
    )


async def run_benchmark(
    cases: Sequence[CaseSpec],
    options: EvalOptions,
) -> EvalReport:
    """Прогнать все кейсы. Один упавший кейс не роняет отчёт."""
    if not cases:
        raise EvalError("нет кейсов для замера")
    if options.provider not in {"fake", "ollama"}:
        raise EvalError(f"неизвестный провайдер: {options.provider}")
    started = time.perf_counter()
    shared = _ollama_provider(options) if options.provider == "ollama" else None
    reports: list[CaseReport] = []
    for case in cases:
        provider = shared if shared is not None else ScriptedProvider(case.fake)
        reports.append(await evaluate_case(case, provider=provider, options=options))
    return EvalReport(
        provider=options.provider,
        model=options.model,
        best_of=options.best_of,
        repair_attempts=options.repair_attempts,
        cases=reports,
        duration=time.perf_counter() - started,
    )


# ── Встроенные синтетические кейсы ──────────────────────────────────────────

_BUILTIN_DOCS: tuple[DocumentSpec, ...] = (
    DocumentSpec(
        "doc-motion",
        "Защитник заявил ходатайство о допуске специалиста. "
        "Суд отказал в удовлетворении ходатайства. "
        "Обвинение не представило доказательств вины.",
        source_type="MOTION",
        label="ходатайство защиты",
    ),
    DocumentSpec(
        "doc-evidence",
        "Материалы содержат расхождения в описании события. "
        "Защита просит учесть эти расхождения. "
        "Сторона обвинения возражений не представила.",
        source_type="EVIDENCE",
        label="материал защиты",
    ),
    DocumentSpec(
        "doc-claim",
        "Заявлено о нарушении права на защиту. "
        "Ходатайство заявлено повторно. "
        "Решение по ходатайству в материалах отсутствует.",
        source_type="CLAIM",
        label="заявление стороны",
    ),
)


def builtin_cases() -> list[CaseSpec]:
    """Маленькие синтетические кейсы: без реальных текстов и ПД.

    Первый кейс специально даёт частичную приёмку (два хороших пункта и один
    номер вне списка), второй — смешанный набор для best-of: при `--best-of 2`
    побеждает вариант с тремя принятыми пунктами.
    """
    return [
        CaseSpec(
            case_id="builtin-partial",
            documents=_BUILTIN_DOCS,
            expected_facts=("ходатайство",),
            fake=FakeScript(
                initial=(selection_response(1, 2, 999),),
                repairs=(selection_response(3),),
            ),
        ),
        CaseSpec(
            case_id="builtin-best-of",
            documents=_BUILTIN_DOCS,
            expected_facts=("расхождения",),
            fake=FakeScript(
                initial=(
                    selection_response(1, 2, 999),
                    selection_response(1, 2, 3),
                ),
                repairs=(selection_response(3),),
            ),
        ),
    ]


# ── Загрузка кейсов из JSON ─────────────────────────────────────────────────


def _parse_documents(raw: Any, case_index: int) -> tuple[DocumentSpec, ...]:
    documents: list[DocumentSpec] = []
    if isinstance(raw, dict):
        for document_id, text in raw.items():
            if not isinstance(document_id, str) or not isinstance(text, str):
                raise EvalError(
                    f"кейс {case_index}: documents должен быть словарём строк"
                )
            documents.append(DocumentSpec(document_id, text))
    elif isinstance(raw, list):
        for position, item in enumerate(raw, 1):
            if not isinstance(item, dict):
                raise EvalError(
                    f"кейс {case_index}: документ {position} должен быть объектом"
                )
            document_id = item.get("id")
            text = item.get("text")
            if not isinstance(document_id, str) or not document_id.strip():
                raise EvalError(f"кейс {case_index}: у документа {position} нет id")
            if not isinstance(text, str) or not text.strip():
                raise EvalError(
                    f"кейс {case_index}: у документа {document_id} нет текста"
                )
            source_type = item.get("type", "EVIDENCE")
            label = item.get("label", "")
            if not isinstance(source_type, str) or not isinstance(label, str):
                raise EvalError(
                    f"кейс {case_index}: type/label документа {document_id} — строки"
                )
            documents.append(DocumentSpec(document_id, text, source_type, label))
    else:
        raise EvalError(f"кейс {case_index}: documents обязателен (список или словарь)")
    if not documents:
        raise EvalError(f"кейс {case_index}: нет документов")
    return tuple(documents)


def _str_tuple(raw: Any, field_name: str, case_index: int) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise EvalError(f"кейс {case_index}: {field_name} должен быть списком строк")
    return tuple(raw)


def _parse_fake(raw: Any, case_index: int) -> FakeScript | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise EvalError(f"кейс {case_index}: fake должен быть объектом")
    initial = _str_tuple(raw.get("initial"), "fake.initial", case_index)
    repairs = _str_tuple(raw.get("repairs"), "fake.repairs", case_index)
    if not initial and not repairs:
        return None
    return FakeScript(initial=initial, repairs=repairs)


def _parse_case(payload: Any, index: int) -> CaseSpec:
    if not isinstance(payload, dict):
        raise EvalError(f"кейс {index}: ожидается объект")
    case_id = payload.get("id")
    if not isinstance(case_id, str) or not case_id:
        raise EvalError(f"кейс {index}: нет id")
    if len(case_id) > _MAX_CASE_ID or not re.fullmatch(r"[A-Za-z0-9_-]+", case_id):
        raise EvalError(
            f"кейс {index}: id должен содержать только латиницу, цифры, _ и -"
        )
    if "documents" not in payload:
        raise EvalError(f"кейс {case_id}: нет documents")
    return CaseSpec(
        case_id=case_id,
        documents=_parse_documents(payload["documents"], index),
        expected_codes=_str_tuple(
            payload.get("expected_codes"), "expected_codes", index
        ),
        expected_facts=_str_tuple(
            payload.get("expected_facts"), "expected_facts", index
        ),
        fake=_parse_fake(payload.get("fake"), index),
    )


def load_cases(source: str) -> list[CaseSpec]:
    """Загрузить кейсы из JSON или вернуть встроенные синтетические."""
    if source == "builtin":
        return builtin_cases()
    path = Path(source)
    if not path.exists():
        raise EvalError(f"файл кейсов не найден: {path}")
    if not path.is_file():
        raise EvalError(f"путь к кейсам не является файлом: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        detail = exc.msg if isinstance(exc, json.JSONDecodeError) else str(exc)
        line = getattr(exc, "lineno", None)
        suffix = f" (строка {line})" if line is not None else ""
        raise EvalError(f"невалидный JSON в {path}{suffix}: {detail}") from exc
    raw_cases = payload.get("cases") if isinstance(payload, dict) else payload
    if not isinstance(raw_cases, list):
        raise EvalError("JSON должен содержать список кейсов или объект с cases")
    if not raw_cases:
        raise EvalError("в файле нет кейсов")
    return [_parse_case(item, index) for index, item in enumerate(raw_cases, 1)]


# ── CLI ─────────────────────────────────────────────────────────────────────


def _default_model() -> str:
    if os.environ.get("OLLAMA_MODEL"):
        return os.environ["OLLAMA_MODEL"]
    try:
        return Settings().ollama_model
    except Exception:  # noqa: BLE001 - конфиг не должен ронять справку CLI
        return ""


def _default_base_url() -> str:
    if os.environ.get("OLLAMA_BASE_URL"):
        return os.environ["OLLAMA_BASE_URL"]
    try:
        return Settings().ollama_base_url
    except Exception:  # noqa: BLE001
        return "http://127.0.0.1:11434"


def _print_report(report: EvalReport) -> None:
    print(
        "Уголовный пайплайн: "
        f"provider={report.provider} model={report.model or '-'} "
        f"best_of={report.best_of} repair={report.repair_attempts}"
    )
    for position, case in enumerate(report.cases, 1):
        winner = "-" if case.best_of_winner is None else str(case.best_of_winner)
        print(
            f"[{position:03d}] {case.case_id:<20} {case.status:<8} "
            f"accepted={case.accepted} rejected={case.rejected} "
            f"calls={case.calls} repair_calls={case.repair_calls} "
            f"repaired={case.repaired} winner={winner} "
            f"pass={case.pass_rate:.1%} {case.duration:.3f}s"
        )
        for problem in case.problems:
            print(f"        - {problem}")
        if case.status == "SKIPPED" and case.cloud_decision:
            print(f"        ! пропущено: {case.cloud_decision}")
        if case.error:
            print(f"        ! {case.error}")
    aggregate = report.aggregate()
    print(
        "Агрегат: "
        f"cases={aggregate['cases']} accepted={aggregate['accepted']} "
        f"rejected={aggregate['rejected']} pass_rate={aggregate['pass_rate']:.1%} "
        f"calls={aggregate['calls']} repair_calls={aggregate['repair_calls']} "
        f"repaired={aggregate['repaired']} "
        f"winners={aggregate['best_of_winners']} "
        f"duration={aggregate['duration']:.3f}s"
    )
    if aggregate["expected_facts_total"]:
        print(
            "Ожидаемые факты: "
            f"{aggregate['expected_fact_hits']}/{aggregate['expected_facts_total']}"
        )


def _write_report(report: EvalReport, destination: str) -> Path:
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Замер уголовного пайплайна: приёмка, ремонт, best-of-N"
    )
    parser.add_argument("--provider", choices=("fake", "ollama"), default="fake")
    parser.add_argument(
        "--cases",
        default="builtin",
        help="путь к JSON с кейсами или builtin",
    )
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--out", default="", help="куда сохранить JSON-отчёт")
    parser.add_argument(
        "--model",
        default=None,
        help="модель Ollama; по умолчанию OLLAMA_MODEL из окружения/.env",
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help="адрес Ollama; по умолчанию OLLAMA_BASE_URL из окружения/.env",
    )
    parser.add_argument("--repair-attempts", type=int, default=2)
    parser.add_argument("--best-of", type=int, default=1)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        cases = load_cases(args.cases)
        if args.limit is not None:
            if args.limit <= 0:
                raise EvalError("--limit должен быть больше нуля")
            cases = cases[: args.limit]
        if not cases:
            raise EvalError("после --limit не осталось кейсов")
        options = EvalOptions(
            provider=args.provider,
            model=(args.model or _default_model()) if args.provider == "ollama" else "",
            base_url=(
                args.base_url or _default_base_url()
                if args.provider == "ollama"
                else ""
            ),
            repair_attempts=args.repair_attempts,
            best_of=args.best_of,
        )
        report = asyncio.run(run_benchmark(cases, options))
    except EvalError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2

    _print_report(report)
    if args.out:
        try:
            path = _write_report(report, args.out)
        except OSError as exc:
            print(f"Ошибка записи отчёта: {exc}", file=sys.stderr)
            return 2
        print(f"JSON: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
