# Draft Orchestrator — проектирование (без реализации)

Статус: design-only. Код/тесты/данные не менялись. Основано на текущем состоянии `backend/app/` и стратегии `writing-block (17).md` (разд. 3, 4, 9, 10, 11).

## 1. Цель и границы

Цель — добавить управляемый конвейер подготовки **проекта** судебного акта (`DRAFT_DECISION`), где 4B-модель выполняет только узкие текстовые задачи, а оркестратор отвечает за данные, порядок, проверки и сборку.

Границы первой реализации:
- Вход: существующее дело (`case_id`) с документами, уже сохранёнными в БД; опционально паспорт дела и ответы судьи на пробелы.
- Выход: `DraftVersion` + `VerificationReport` + артефакт `DraftRunReport` (пробелы/блокировки/трассировка), совместимый с текущим API проектов.
- Не входит: обучение LoRA, облако, изменение fact extraction/passport extraction, автопубликация, новый UI (только API-совместимый контракт).

Не-цели (явно): не заменять `agents/pipeline.run_pipeline()` и `DraftService.generate()` одним коммитом; не ломать существующий `orchestrator/` (LangGraph-цикл для answer-contract потока).

## 2. Что уже есть (опорные точки)

| Область | Текущее | Как используем |
|---|---|---|
| Факты/пакет | `agents/evidence_pack.py`: `EvidencePack`, `EvidenceItem`, `build_evidence_pack`, `load_template`, `template_name_for_case` | Единственный источник фактов для оркестратора. Не меняем extraction/классификацию. |
| Генерация | `agents/draft_agent.py`: посекционная генерация через `LLMProvider`, rules-built sections (`operative/objections/introductory/descriptive`) | Переиспользуем rules-built секции и/или `generate_section` как backend узкой LLM-задачи; оркестратор сам решает *что* генерировать. |
| Пайплайн | `agents/pipeline.py`: `run_pipeline` = pageindex + graph + generate_draft + verify_draft | Остаётся рабочим fallback; новый оркестратор — отдельный путь. |
| Оркестратор (существ.) | `orchestrator/graph.py`: plan/retrieve/analyze/draft/verify/fix/final, вызывает `DraftService.generate()` одним шагом | Не трогаем. Новый компонент называем `draft_orchestrator` (не `orchestrator`), чтобы не смешать смыслы. |
| Драфт-сервис | `services/draft_service.py`: `build_pack`, `apply_law_context`, `_load_claim_passport`, `_judge_answers`, `generate`, `save_*` | Оркестратор получает данные через тонкие read-методы/функции на базе этих же методов; запись версии/верификации остаётся в `DraftService`. |
| Проверка | `verification/engine.py` (`verify_draft`) + множество rule-checks (`claims`, `numbers`, `leakage`, `resol_checks`, `subject_of_proof`, `evidence_assessment`, ...) | Финальная проверка и локальные проверки секций переиспользуют существующие проверки; новые проверки добавляются как чистые функции. |
| Детерминированные построители | `drafting/requirements.py`, `drafting/operative.py`, `drafting/sections.py`, `drafting/totals.py`, `drafting/judge_inputs.py`, `drafting/claim_*` | Используются напрямую, без LLM. |
| RAG/право | `rag/laws.py` (`law_context_for_case`, `materials_law_context`), `law/norm_ref.py` | Источник правового контекста; оркестратор запрашивает до генерации мотивировки. |
| API/фон | `api/routes/drafts.py`, `services/jobs.py` | Интеграция через новый режим/флаг в существующем job flow, без смены контракта ответа. |
| Хранилище | `models/entities.py` (Draft, DraftVersion, Verification, EvidenceItem, DraftGapAnswer), `db/repositories.py` | Новые таблицы не обязательны для MVP; артефакты прогона можно хранить в JSON-поле/файле run-артефакта рядом с trace. |

## 3. Размещение в коде (предлагаемая структура)

Новый пакет `backend/app/draft_orchestrator/` (имя не конфликтует с `app/orchestrator/`).

```text
backend/app/draft_orchestrator/
  __init__.py              # публичный API: run_draft_decision(...)
  models.py                # Pydantic/датаклассы артефактов и состояния
  errors.py                # типизированные ошибки оркестратора
  states.py                # enum статусов run/section/task
  protocols.py             # Protocol-интерфейсы (LLM-задачи, источники, clock)
  planner.py               # DocumentPlan из шаблона + матриц + пробелов
  issue_matrix.py          # построение матрицы спорных вопросов (детерминированно + optional LLM normalize)
  evidence_matrix.py       # связь issue<->evidence из EvidencePack/requirements/trace
  legal_basis.py           # подбор/нормализация правовой базы (RAG + norm refs + checks)
  section_tasks.py         # генераторы входов для секций (детерминированные payload)
  generator.py             # выполнение секционных LLM-задач через LLMProvider
  validators.py            # локальные проверки секции/документа (адаптеры к verification/*)
  repair.py                # локальные исправления по findings (ограниченный цикл)
  assembler.py             # сборка DraftResult/текста/цитат/метаданных
  runner.py                # DraftOrchestrator.run(...) — порядок шагов, трасса, stop-policy
  trace.py                 # run-report (JSON-safe), без текстов документов в логах
```

Тесты (план): `backend/tests/test_draft_orchestrator_*.py` (модульные по каждому узлу) + `test_draft_orchestrator_e2e_mock.py`.

## 4. Модель данных (предлагаемые сигнатуры)

Ниже — целевые сигнатуры (Python 3.12, Pydantic v2, mypy strict). Это дизайн, не код.

```python
# states.py
from enum import StrEnum

class DraftRunStatus(StrEnum):
    PLANNED = "planned"
    COLLECTING_FACTS = "collecting_facts"
    BUILDING_MATRICES = "building_matrices"
    BUILDING_PLAN = "building_plan"
    GENERATING = "generating"
    VALIDATING = "validating"
    REPAIRING = "repairing"
    ASSEMBLING = "assembling"
    COMPLETED = "completed"      # есть проект (возможно partial/review_required)
    BLOCKED = "blocked"          # нельзя собрать даже частичный проект
    FAILED = "failed"            # техническая ошибка

class SectionStatus(StrEnum):
    READY = "ready"              # входные данные достаточны
    NEEDS_REVIEW = "needs_review"
    BLOCKED = "blocked"          # нет обязательных данных
    GENERATED = "generated"
    VALIDATED = "validated"
    REJECTED = "rejected"        # не прошла проверку после лимита repair

class DraftTaskKind(StrEnum):
    DRAFT_DECISION = "DRAFT_DECISION"  # отдельный тип, НЕ FACT_EXTRACTION

class FactStatus(StrEnum):
    SUPPORTED = "supported"
    DISPUTED = "disputed"
    UNSUPPORTED = "unsupported"
    CONTRADICTED = "contradicted"
```

```python
# models.py (фрагмент)
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field

class SourceRef(BaseModel):
    model_config = ConfigDict(frozen=True)
    document_id: str = ""          # CaseDocument.id (str uuid) когда известен
    filename: str                  # как в EvidenceItem.source_document
    page: int | None = None
    chunk_anchor: str = ""         # EvidenceItem.chunk_anchor
    citation: str = ""             # человекочитаемая ссылка
    quote: str = ""                # короткая опорная цитата/фрагмент (не весь документ)

class FactAtom(BaseModel):
    """Нормализованный факт из EvidencePack (без новых фактов)."""
    model_config = ConfigDict(frozen=True)
    fact_id: str                   # стабильный: "F-<hash>"
    category: str                  # claims/objections/evidence/...
    text: str
    source: SourceRef
    status: FactStatus = FactStatus.SUPPORTED
    disputed: bool = False
    amounts: list[str] = Field(default_factory=list)
    dates: list[str] = Field(default_factory=list)
    order: int = 0

class Issue(BaseModel):
    issue_id: str                  # "ISSUE-001"
    question: str                  # формулировка спорного вопроса
    plaintiff_position: str = ""
    defendant_position: str = ""
    admitted: list[str] = Field(default_factory=list)     # fact_id
    disputed: list[str] = Field(default_factory=list)      # fact_id
    unknown: list[str] = Field(default_factory=list)       # что не установлено
    evidence_ids: list[str] = Field(default_factory=list)  # fact_id / evidence refs
    norm_refs: list[str] = Field(default_factory=list)     # "ст. 309 ГК РФ", ...
    needs_review: bool = False

class IssueMatrix(BaseModel):
    case_id: str
    issues: list[Issue] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)          # человекочитаемые пробелы

class EvidenceLink(BaseModel):
    fact_id: str
    source: SourceRef
    relation: Literal["supports", "contradicts", "mentions", "unknown"] = "unknown"
    note: str = ""

class EvidenceAssessment(BaseModel):
    issue_id: str
    issue: str
    links: list[EvidenceLink] = Field(default_factory=list)
    assessment_status: Literal["supported", "contested", "insufficient", "review_required"]
    reasons: list[str] = Field(default_factory=list)

class EvidenceMatrix(BaseModel):
    case_id: str
    assessments: list[EvidenceAssessment] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)

class NormRef(BaseModel):
    norm_id: str                   # стабильный id (hash от act+article+edition_date)
    act: str                       # "Гражданский кодекс РФ"
    article: str                   # "ст. 309"
    text: str = ""                 # только из локального источника/RAG-корпуса
    source: str = ""               # collection/filename/url-local-id
    edition_date: str | None = None
    effective_from: str | None = None
    effective_to: str | None = None
    verified_at: str | None = None
    issue_ids: list[str] = Field(default_factory=list)
    status: Literal["verified", "unverified", "not_found"] = "unverified"

class LegalBasisBundle(BaseModel):
    norms: list[NormRef] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)  # "норма не найдена/не подтверждена"

class SectionPlan(BaseModel):
    section_id: str                # "S1"
    key: str                       # существующий ключ шаблона: introductory/motivating/operative/...
    title: str
    status: SectionStatus = SectionStatus.READY
    depends_on: list[str] = Field(default_factory=list)
    required_inputs: list[str] = Field(default_factory=list)  # "facts","issues","evidence","norms","amounts"
    blocking_gaps: list[str] = Field(default_factory=list)
    review_reasons: list[str] = Field(default_factory=list)

class DocumentPlan(BaseModel):
    document_type: DraftTaskKind = DraftTaskKind.DRAFT_DECISION
    template_name: str
    sections: list[SectionPlan] = Field(default_factory=list)

class SectionTask(BaseModel):
    task_id: str                   # "DRAFT_INTRO", "DRAFT_MOTIVE", ...
    section_key: str
    section_title: str
    mode: Literal["rules", "llm", "hybrid"] = "llm"
    payload: dict[str, Any] = Field(default_factory=dict)   # детерминированный вход
    prompt_version: str = "v1"

class SectionResult(BaseModel):
    task_id: str
    section_key: str
    title: str
    status: SectionStatus
    text: str = ""
    citations: list[str] = Field(default_factory=list)
    facts_used: list[str] = Field(default_factory=list)     # fact_id
    norms_used: list[str] = Field(default_factory=list)     # norm_id/article
    gaps: list[str] = Field(default_factory=list)
    needs_review: bool = False
    built_by: Literal["rules", "model", "hybrid"] = "model"
    llm_used: bool = False
    repair_rounds: int = 0

class ValidationFinding(BaseModel):
    code: str                      # напр. UNSUPPORTED_FACT / UNKNOWN_NORM / AMOUNT_MISMATCH
    severity: Literal["critical", "high", "medium", "low"]
    section_key: str = ""
    message: str
    evidence: str = ""             # цитата/фрагмент
    fixable: bool = False
    source: str = "orchestrator"   # orchestrator|verification_engine

class DraftRunReport(BaseModel):
    run_id: str
    case_id: str
    status: DraftRunStatus
    document_type: DraftTaskKind = DraftTaskKind.DRAFT_DECISION
    template_name: str = ""
    plan: DocumentPlan | None = None
    issue_matrix: IssueMatrix | None = None
    evidence_matrix: EvidenceMatrix | None = None
    legal_basis: LegalBasisBundle | None = None
    section_results: list[SectionResult] = Field(default_factory=list)
    findings: list[ValidationFinding] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    blocked_sections: list[str] = Field(default_factory=list)
    degraded: bool = False
    llm_calls: int = 0
    deterministic_checks: int = 0
```

Примечание по совместимости: `SectionResult` маппится в текущий `SectionDraft`/`DraftVersion.citations` (dict с key/name/text/is_mock/needs_review/citations/latency_ms/gaps/built_by). Новые поля (`facts_used`, `norms_used`, `status`) сохраняются в `DraftRunReport` (артефакт прогона), а не ломают схему БД.

## 5. Интерфейсы и ошибки

```python
# protocols.py
from typing import Protocol, Any
from app.agents.evidence_pack import EvidencePack
from app.llm.base import LLMProvider

class SectionTextGenerator(Protocol):
    async def generate(self, task: SectionTask, *, provider: LLMProvider | None) -> SectionResult: ...

class FactSource(Protocol):
    async def load_pack(self, case_id: str) -> EvidencePack: ...
    async def load_judge_answers(self, case_id: str) -> dict[str, str]: ...

class DraftRunRepository(Protocol):
    async def save_report(self, report: DraftRunReport) -> None: ...  # file/json storage, не БД-миграция
```

```python
# errors.py
class DraftOrchestratorError(Exception): ...
class DraftInputMissing(DraftOrchestratorError): ...      # нет дела/документов/шаблона
class DraftPlanError(DraftOrchestratorError): ...         # нельзя построить план
class DraftGenerationError(DraftOrchestratorError): ...   # LLM/формат секции
class DraftValidationError(DraftOrchestratorError): ...    # внутренняя ошибка валидатора
class DraftBlocked(DraftOrchestratorError): ...           # нет данных даже для partial
```

Политика ошибок: техническая ошибка в одной LLM-секции не роняет весь run; секция получает `status=REJECTED/NEEDS_REVIEW`, gap фиксируется, сборка продолжается для допустимых секций. `DraftBlocked` только когда нельзя собрать обязательный каркас (нет pack/нет шаблона/нет минимальных реквизитов для intro+operative).

## 6. Поток выполнения (основной)

```text
POST/Job DRAFT_DECISION
  -> load context
  -> collect facts
  -> build issue matrix
  -> build evidence matrix
  -> build legal basis
  -> build document plan
  -> generate sections (rules/llm per plan)
  -> validate (section + cross-section)
  -> local repair loop (only fixable)
  -> assemble draft
  -> persist version + verification + run report
  -> return project + gaps/review markers
```

Псевдокод:

```python
async def run(case_id: UUID, *, provider: LLMProvider | None, template_name: str | None, actor: str) -> DraftRunResult:
    report = DraftRunReport(run_id=new_id(), case_id=str(case_id), status=COLLECTING_FACTS)

    case = cases.get(case_id)                               # DraftService.cases
    pack = draft_service.build_pack(case_id)                # существующий extraction/result, без изменений
    passport = draft_service._load_claim_passport(case_id, pack)
    answers = draft_service._judge_answers(case_id, kind="judgment")
    if answers: apply_answers_to_pack(pack, answers)         # существующее поведение
    await draft_service.apply_law_context(pack)             # RAG/материалы, детерминированный отбор

    facts = normalize_facts(pack)                            # детерминированно: FactAtom из EvidenceItem
    issues = build_issue_matrix(pack, facts, passport)       # детерминированно (+ optional LLM normalize)
    evidence = build_evidence_matrix(issues, facts, pack)    # детерминированно
    legal = build_legal_basis(issues, pack, passport)        # RAG refs + norm parsing + date checks
    plan = build_document_plan(pack, template, issues, evidence, legal, answers)

    results: list[SectionResult] = []
    for section in plan.sections_in_order():
        task = build_section_task(section, pack, facts, issues, evidence, legal, passport)
        if task.mode == "rules":
            result = render_rules_section(task, pack, template)          # без LLM
        else:
            result = await generate_section_text(task, provider)         # LLM только тут
        local_findings = validate_section(result, task, pack, legal)     # детерминированно
        result = await repair_section_if_fixable(result, local_findings, provider, task)
        results.append(result)

    assembly = assemble(results, plan, pack)                   # детерминированно
    final_findings = validate_document(assembly, pack, issues, evidence, legal)
    report = finalize_report(report, plan, issues, evidence, legal, results, final_findings)
    persist(report)                                           # run-report
    return DraftRunResult(draft_result=assembly.to_draft_result(), report=report)
```

## 7. Детерминированно vs LLM (обязательное разделение)

| Шаг | Кто делает | Что именно | Почему так |
|---|---|---|---|
| Загрузка дела/документов/паспорт/ответов судьи | Код (`DraftService`/репозитории) | SQLAlchemy запросы, без inference | факты системы |
| Построение `EvidencePack` | Код (`build_evidence_pack`) | текущая extraction/классификация | не ломаем fact extraction |
| Нормализация фактов (`FactAtom`) | Код | маппинг `EvidenceItem -> FactAtom`, стабильный `fact_id`, извлечение сумм/дат regex | воспроизводимость, ссылки на источник |
| Issue matrix (базовая) | Код | группировка по категориям/требованиям: claims -> plaintiff_position, objections -> defendant_position, evidence/protocol -> links, gaps -> unknown | нет домыслов модели |
| Issue matrix (нормализация формулировок) | LLM (optional, узкая задача) | короткая формулировка вопроса по уже собранным фактам; JSON schema `{issue_id, question}`; без новых фактов | 4B плохо держит структуру на большом контексте, но может перефразировать короткий список |
| Evidence matrix | Код | связь issue с `FactAtom` по category/amount/date/entity overlap и по `requirements` ссылкам; статус supported/disputed/insufficient | проверяемое правило |
| Правовая база | Код + существующий RAG | `law_context_for_case`/`materials_law_context`, парсинг норм (`law/norm_ref.py`), проверка наличия источника; при отсутствии — gap | норма без источника запрещена |
| Проверка применимости/редакции нормы | Код | `effective_from/effective_to` vs `pack.filing_date`/дата события; отсутствие даты -> `unverified/review_required` | юридическое ограничение п.5 AGENTS.md |
| План документа | Код | шаблон + статусы по наличию входов (READY/NEEDS_REVIEW/BLOCKED) | прозрачность |
| Расчёты (суммы, пошлина, итоги, даты, сроки) | Код | `drafting/totals`, `verification/numbers`, `verification/state_fee`, `verification/date_engine`, `money*` | модель не считает |
| Оперативная часть | Код (`drafting/operative.py` + requirements extraction) | формулы взыскания/отказа/расходов | критичная зона, уже детерминирована |
| Intro/descriptive (каркас) | Код/шаблон | реквизиты суда/сторон/дела из pack/passport/case | факты из карточки/документов |
| Motivating / evidence assessment narrative | LLM (узкая задача) | текст раздела по готовому JSON payload (issues+facts+norms+assessment constraints) | LLM хорошо формулирует, но только из переданных фактов |
| Локальная правка фрагмента | LLM (optional) | переписать только проблемный абзац по finding + разрешённым фактам | дешевле полного регена |
| Fact grounding / цитаты / leakage / противоречия | Код | существующий `verification/engine.py` + targeted checks | запрет выдумок |
| Сборка документа | Код | конкатенация по плану, метаданные, gaps report | воспроизводимость |

Жёсткое правило реализации: любой LLM-вызов принимает только `SectionTask.payload` (уже собранный кодом) и возвращает JSON-структуру раздела; свободный текст модели не является источником фактов/норм/сумм.

## 8. Контракт LLM-задач (узкие)

Общий envelope:

```json
{
  "task_kind": "DRAFT_DECISION",
  "task_id": "DRAFT_MOTIVE",
  "section_key": "motivating",
  "constraints": {
    "no_new_facts": true,
    "no_new_norms": true,
    "no_calculations": true,
    "cite_fact_ids": true
  },
  "input": { "...": "детерминированный payload" },
  "output_schema": { "...": "json schema" }
}
```

Примеры задач:
- `NORMALIZE_ISSUES` (optional): вход — список сырых issue-кандидатов; выход — `{issues:[{issue_id,question}]}`.
- `DRAFT_EVIDENCE_ASSESSMENT`: вход — issue + links + assessment_status; выход — `{paragraphs:[{text,fact_ids[]}], gaps[]}`.
- `DRAFT_LEGAL_REASONING`: вход — issue + verified norms + facts; выход — `{paragraphs:[{text,fact_ids[],norm_ids[]}], gaps[]}`.
- `REPAIR_SECTION_FRAGMENT`: вход — старый текст, finding, allowed facts/norms; выход — `{replacement_text, used_fact_ids[], used_norm_ids[]}`.

Валидация ответа LLM (код):
- JSON parse + schema.
- Все `fact_ids`/`norm_ids` существуют в payload.
- Текст не содержит сумм/дат, отсутствующих в payload/pack (кроме форматирования уже данных сумм) — проверка `verification/numbers`/date checks.
- Нет ссылок на нормы, которых нет в `LegalBasisBundle`.
- При нарушении: reject ответа, секция -> `NEEDS_REVIEW` с gap, не подмешивать невалидный текст.

## 9. Интеграция с существующим кодом

### 9.1 Точка входа

Вариант MVP (минимальный риск): добавить в `DraftService` метод:

```python
async def generate_with_orchestrator(
    self,
    case_id: uuid.UUID,
    *,
    provider: LLMProvider | None = None,
    template_name: str | None = None,
    actor: str = "system",
    document_kind: str | None = None,
    claim_data: dict[str, Any] | None = None,
    skip_answer_contract: bool = False,
    review_hints: list[str] | None = None,
) -> tuple[Draft, DraftVersion, VerificationReport, EvidencePack, DraftRunReport]:
    ...
```

И переключатель в `generate()`:
- если `settings.draft_orchestrator_enabled` и `document_kind == "judgment"` (первый этап) — вызывать orchestrator;
- иначе — текущий путь (`generate_draft` / `build_claim_draft`).

Это не меняет API-контракт роутов: `api/routes/drafts.py` уже вызывает `DraftService.generate(...)`.

### 9.2 Переиспользование существующих методов

Использовать как есть:
- `DraftService.build_pack()` — сбор фактов.
- `DraftService.apply_law_context()` — правовой контекст в pack.
- `DraftService._judge_answers()` + `drafting/judge_inputs.apply_answers_to_pack()` — ответы судьи.
- `DraftService._load_claim_passport()` — паспорт.
- `DraftService.save_pack()/get_draft_for_case()/save_draft()/save_version()/save_verification()` — персист.
- `verification.engine.verify_draft()` — финальная проверка совместимости с текущими gates.

Не дублировать: расчёт пошлины/итогов/резолютивку/извлечение требований/нормализацию сумм.

### 9.3 Где не ломаем fact extraction

- Не менять `build_evidence_pack`, `_classify`, `extract_money/dates`, паспортный extraction.
- Оркестратор только читает `EvidencePack`.
- `FactAtom` строится из уже извлечённых `EvidenceItem`; при отсутствии данных ставится `UNSUPPORTED`/gap, а не новый "факт".

### 9.4 Совместимость с текущим API/БД

- `DraftVersion.text/citations` остаётся прежним форматом (sections list + meta), чтобы фронт/экспорт не ломались.
- `Verification` остаётся прежним.
- `DraftRunReport` хранить как файл `runs/draft_orchestrator/<run_id>.json` (или в существующий trace storage) и ссылку писать в audit payload; БД-миграция не нужна для MVP.
- `document_kind="claim"` на первом этапе идёт старым путём.

## 10. План реализации по шагам (с тестами)

### Шаг 0 — каркас и контракты (без включения в прод-путь)
- Добавить пакет `draft_orchestrator/` (`models.py`, `states.py`, `errors.py`, `protocols.py`).
- Тесты: `test_draft_orchestrator_models.py` (валидация схем, статусы, маппинг в section dict), `test_draft_orchestrator_fact_atom_ids.py` (стабильность id).

### Шаг 1 — нормализация фактов и issue matrix (детерминированно)
- `issue_matrix.py`: из `EvidencePack` собрать issues по claims/objections/evidence.
- Тесты: `test_draft_orchestrator_issue_matrix.py` (позиции истца/ответчика, disputed/unknown, отсутствие фактов -> gap).

### Шаг 2 — evidence matrix
- `evidence_matrix.py`: links на `SourceRef`, relation/assessment_status по правилам наличия/конфликта.
- Тесты: `test_draft_orchestrator_evidence_matrix.py` (supported/contested/insufficient, цитаты обязательны).

### Шаг 3 — legal basis bundle
- `legal_basis.py`: собрать нормы из pack.law_context/materials/RAG refs, нормализовать через `law/norm_ref`, пометить verified/unverified/not_found.
- Тесты: `test_draft_orchestrator_legal_basis.py` (нет источника -> gap, дедуп норм, конфликт редакции по дате).

### Шаг 4 — planner
- `planner.py`: `DocumentPlan` из шаблона + matrices + legal gaps.
- Тесты: `test_draft_orchestrator_planner.py` (BLOCKED/NEEDS_REVIEW/READY, зависимости секций).

### Шаг 5 — rules section tasks
- `section_tasks.py` + `assembler.py`: operative/intro/descriptive/обязательные каркасные секции без LLM.
- Тесты: `test_draft_orchestrator_rules_sections.py` (суммы/стороны из pack, отсутствие данных -> REVIEW marker).

### Шаг 6 — LLM section generator (узкий)
- `generator.py`: строгий JSON-ввод/вывод, schema validation, reject on unknown fact/norm ids.
- Тесты: `test_draft_orchestrator_generator.py` (mock provider; invalid JSON/foreign norm/unknown fact -> rejected + gap).

### Шаг 7 — validators и local repair
- `validators.py`: адаптеры к `verify_draft`/numbers/leakage/forbidden refs/citation checks на уровне секции.
- `repair.py`: 1-2 попытки только для fixable findings.
- Тесты: `test_draft_orchestrator_validators.py`, `test_draft_orchestrator_repair.py` (фиксится локально, нефискабельное не зацикливается).

### Шаг 8 — runner + интеграция в DraftService
- `runner.py` + `DraftService.generate_with_orchestrator()` + feature flag.
- Тесты: `test_draft_orchestrator_runner_mock.py` (полный happy path на mock), `test_draft_service_orchestrator_flag.py` (включён/выключен).

### Шаг 9 — API/job/report
- Прокинуть `run_report` в audit/job metadata (без breaking response).
- Тесты: `test_api_drafts_orchestrator_mode.py` (202/job/done, contract прежний), регресс существующих draft API tests.

### Шаг 10 — регресс и качество
- Прогон: `pytest` (targeted + полный), `ruff check`, `mypy app`.
- Регресс-кейсы: отсутствие суммы/даты, противоречие сторон, нет нормы, partial generation, citation dangling, запрет облака/автоутверждения.

Критерий готовности MVP: при `draft_orchestrator_enabled=true` judgment-проект формируется через новый runner, даёт `DraftVersion`/`VerificationReport` как раньше, а при нехватке данных возвращает partial draft + gaps без выдуманных фактов.

## 11. Наблюдаемость и безопасность

- Логи: только `case_id`, `run_id`, статусы, счётчики, коды findings, тайминги; никаких текстов документов/PII.
- Трасса run-report: ids фактов/норм, статусы секций, findings, gaps, число LLM-вызовов.
- Лимиты: `max_llm_calls_per_run`, `max_repairs_per_section`, `max_section_tokens`, timeout на provider; при превышении — partial + gap.
- Деградация: отсутствие RAG/эмбеддингов/LLM -> rules-only каркас + `REVIEW_REQUIRED`, но не падение процесса.
- Провайдер: только `LLMProvider` из существующей фабрики (`build_llm_provider`), без прямых HTTP к Ollama в оркестраторе.

## 12. Риски и меры

| Риск | Влияние | Мера |
|---|---|---|
| Дублирование с существующим `orchestrator/` | Путаница имён/ответственности | Пакет `draft_orchestrator`, явный тип `DRAFT_DECISION`, не менять старый граф. |
| Поломка текущего fact extraction | Регресс качества фактов | Оркестратор только читает `EvidencePack`; шаг 0-8 не трогает `evidence_pack.py`. |
| LLM вернёт невалидный JSON/чужие факты | Галлюцинации/падение | строгая schema + allowlist fact_ids/norm_ids + reject -> gap. |
| Локальный repair зациклится | Долгий run на CPU | лимит 1-2 ремонта на секцию, потом REVIEW_REQUIRED. |
| Недостаток данных в деле | Пустой/опасный проект | partial generation по плану, gaps, блокировка только обязательного минимума. |
| Нормы без подтверждённой редакции | Юридическая ошибка | `unverified` + проверка effective dates + запрет уверенного утверждения. |
| Рост связности DraftService | Трудная поддержка | runner получает узкие зависимости; DraftService остаётся фасадом персиста/контекста. |
| Производительность на 8 GB CPU | Таймауты | мало LLM-вызовов, короткие payload, rules-first, кэш/повторное использование pack/law_context. |

## 13. Критерии приёмки дизайна (для следующей реализации)

- Есть отдельный тип задачи `DRAFT_DECISION` и отдельный пакет оркестратора.
- Все арифметические/проверочные операции перечислены как детерминированные.
- Все LLM-вызовы перечислены как узкие задачи с JSON-контрактом.
- Сохранена совместимость с `DraftService`/API/форматом `DraftVersion`.
- Fact extraction не изменяется.
- Для каждого шага реализации определены тесты.
