# Phase 0 Report — Repository Audit

Дата: 2026-12-05. Режим: read-only аудит, без изменений кода/конфигов/тестов.
Исполнители: 6 субагентов `opencode-go/iceman-contributor-free` + оркестратор.

## 1. Цель

Восстановить фактический runtime path CourtDraft AI, инвентаризировать
Evidence/Fact/RAG/Verification/DB-слои и зафиксировать расхождения с ТЗ до
проектирования Phase 1. Не начинать с рефакторинга и не менять основной
draft pipeline.

## 2. Изученные файлы

Основные артефакты аудита:

- `docs/audit/CURRENT_RUNTIME_MAP.md` — runtime path и точки входа.
- `docs/audit/MODULE_INVENTORY.md` — Evidence/Fact/Event-слой.
- `docs/audit/DATA_FLOW_MAP.md` — RAG/корпус/эмбеддинги/provenance.
- `docs/audit/SOURCE_INTEGRITY_AUDIT.md` — verification, цитаты, claim support.
- `docs/audit/LOCAL_ONLY_AUDIT.md` — local-only, БД/миграции, PII, флаги.
- `docs/audit/TEST_COVERAGE_AUDIT.md` — тесты, benchmark, CI.
- `docs/audit/INTEGRATION_RISKS.md` — риски интеграции.
- `docs/audit/TZ_COVERAGE.md` — матрица §28.

Прочитанные области: `backend/app/main.py`, `api/routes/*`, `services/draft_service.py`,
`agents/*`, `draft_orchestrator/*`, `verification/*`, `rag/*`, `embeddings/*`,
`db/*`, `models/entities.py`, `extraction/*`, `services/case_evidence_*`,
`services/fact_service.py`, `services/legal_corpus.py`, `court_practice.py`,
`config.py`, `alembic/*`, `masking/*`, `fav/*`, `backend/tests/*`, `scripts/*`.

## 3. Реально обнаруженные механизмы

### Runtime path

- Вход: `backend/app/main.py` → `create_app()` → lifespan (`check_local_only`,
  БД, recovery), роутеры подключаются по профилю/флагам.
- Генерация: `POST /api/cases/{id}/draft` → `drafts.generate_draft` → job/background
  (по умолчанию 202) или `wait=true` → `DraftService.generate()`.
- `DraftService.generate()`: build pack → answers/hints → law context → save pack/trace
  → optional `draft_preflight` → trace context → `generate_draft()`/claim/multi-agent
  → `verify_draft()` → audit/metrics best-effort → persist.
- `generate_draft()`: `route_sections()` (RULES/MODEL/SKIP), секционная генерация,
  локальный repair для `EMPTY_OUTPUT`/`OUTPUT_TRUNCATED`, postprocess/guards.
- Export gate — отдельно на `POST /drafts/{id}/export-docx`, не внутри generation.

### Evidence/Fact

- Два слоя: legacy (`EvidencePack`, `EvidenceItem`, `CaseAnalysis`) и trace
  (`DocumentManifest/Page/Span`, `CaseEvidenceSpan`, `CaseFact`, `CaseAmountItem`).
- Fact extraction: `extraction/*` → `validation/evidence.py` → `fact_service.py`
  (`FactRegistry`) + best-effort dual-write в trace.
- `CaseFact.evidence_span_ids` есть в схеме, но dual-write пишет пустой список.

### RAG/корпус

- Ingestion → chunks → embeddings → Qdrant (`case_documents`) → retrieval/BM25/RRF
  → section/law context.
- Provenance частично есть в chunk payload и trace spans.
- `corpus/official.py` содержит offline HTTP-fetcher к `actual.pravo.gov.ru`.

### Verification

- `verify_draft()` — enforced rule-based контур; проверяет citations на существование
  документа, но не quote/offset/span.
- `source_integrity.py` умеет quote/claim support, но в runtime используется
  ограниченно (`quote=""`, best-effort audit).
- Нет Claim Registry и сквозной claim→source привязки.

### Local-only/БД

- Startup `check_local_only()` fail-closed; LLM `mock|ollama`, embeddings `mock|local`.
- OpenAI блокируется без `ALLOW_CLOUD_LLM`.
- SQLite/Postgres переносимые типы, Alembic batch, PRAGMA для SQLite.
- Не покрыты egress-гейтом: `QDRANT_URL` (server), embedding URL при
  `ollama_enabled=false`, CORS origins.

## 4. Изменённые файлы

Только документация аудита:

- `docs/audit/*.md` (7 отчётов + `TZ_COVERAGE.md`).
- `docs/PLAN_ICEMAN_TZ_100.md` (план оркестрации).
- `docs/CURRENT_ARCHITECTURE.md` (краткая архитектура, создана ранее).

Код, конфиги, тесты, миграции не изменялись.

## 5. Новые компоненты

Нет. Phase 0 — только аудит.

## 6. Изменения схемы БД

Нет. Новые сущности не создавались.

## 7. Тесты

После аудита запущен baseline на неизменённом дереве (Phase 0 read-only).
Команды:

```powershell
cd backend
.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\ruff.exe check app tests
.\.venv\Scripts\mypy.exe app
```

## 8. Результаты тестов

Baseline на 2026-12-05: `pytest` — 100% без падений; `ruff check app tests` —
All checks passed; `mypy app` — Success, 378 source files. По данным A6: 289
тестовых файлов, 40661 строка; маркеры `integration/e2e/mock` не используются,
CI для pytest/ruff/mypy не найден.

## 9. Benchmark

Формального benchmark §20 нет. Есть разрозненные артефакты (`artifacts/v5/v6/v7`,
`artifacts/eval/deepseek_quality.json`, docs), но нет gold dataset, baseline A–E,
ablation A–H и run-metrics контура.

## 10. Проблемы

1. **P0 provenance:** `CaseFact.evidence_span_ids` пуст при dual-write; нет enforced
   quote/offset/span проверки в основном verify path.
2. **P0 Claim Registry:** нет реестра утверждений и claim→fact→evidence→legal
   source трассировки.
3. **P0 Event/Dispute/Contradiction:** модели по ТЗ §4–6 отсутствуют; есть только
   формальные проверки сумм/дат.
4. **P0 UCR:** нет `CaseAnalysisPackage`; `CaseAnalysis` — JSON blob.
5. **P1 Map-Reduce/Canonical Schema:** нет; RAG/корпус не нормализован по §9.
6. **P1 Shadow Mode:** нет; новый слой нельзя включать без параллельного контура.
7. **Local-only:** есть незакрытые egress-точки (Qdrant server, embedding URL, CORS).
8. **Тесты/benchmark:** нет E2E на реальной модели, gold dataset, baseline/ablation, CI.
9. **Архитектурный риск:** два оркестратора (`orchestrator/*`, `draft_orchestrator/*`)
   без единого runtime-контракта; новый entrypoint может обойти preflight/gate.
10. **P2/P3:** CRAM/Decision/GRAM-PTRM/Plato's Key отсутствуют; допустимо только
    в `experiments/`.

## 11. Нерешённые вопросы

- Какой слой считать каноническим: `DocumentSpan/CaseEvidenceSpan` или legacy
  `EvidencePack/EvidenceItem`? Нужен маппинг и миграционная стратегия.
- Где именно в `DraftService.generate()` точка подключения Case Analysis Package,
  чтобы shadow не менял текущий результат?
- Какой минимальный gold dataset доступен локально и кто размечает эталон?
- Достаточно ли SQLite для Phase 2–7 или нужен Postgres-прогон для проверки
  миграций/производительности?
- Как формально валидировать `corpus/official.py` на strict local-only: удалить,
  изолировать или оставить только offline-режим?

## 12. Риски

| Риск | Уровень | Контроль |
|---|---|---|
| Дублирование Evidence/Fact-схем | высокий | Phase 1 маппинг, запрет новых таблиц без обоснования |
| Регрессия draft pipeline | высокий | shadow mode, основной путь не менять до Phase 11 |
| Потеря provenance | высокий | обязательные span/offset/quote тесты |
| Обход preflight/gate | высокий | единый entrypoint-контракт + E2E |
| Перегруз CPU/RAM/VRAM | средний | батчи, лимиты, отдельные bench-прогоны |
| Local-only нарушение | высокий | egress-аудит, тесты, запрет облачных API |
| «Готово на бумаге» | средний | gate: тесты + отчёт + артефакт |

## 13. Rollback

Phase 0 не меняет код/БД. Rollback: удалить `docs/audit/*` и
`docs/PLAN_ICEMAN_TZ_100.md`, если аудит признан недействительным. Риска для
runtime нет.

## 14. Статус приёмки

- **Phase 0: выполнена** — 7 аудиторских файлов + матрица покрытия; baseline
  pytest/ruff/mypy зелёный на неизменённом коде.
- **Phase 1: не начата** — ждёт утверждения точного списка файлов/миграций.
- **Основной draft pipeline: не изменён.**
- **Следующий gate:** согласовать канонический Evidence/Fact-слой и точку
  shadow-интеграции; затем Phase 1 design.
