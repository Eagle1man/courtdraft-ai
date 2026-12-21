# CKB — рабочий план координатора

Дата: 2026-12-06  
ТЗ: `COURTDRAFT_CASE_KNOWLEDGE_WIKI_OPENCODE_SPEC.md` v1.0  
Baseline: `docs/audit/CKB_BASELINE.md`

## 1. Принцип распределения

- Волна A (сейчас): только read-only аудит, 6 субагентов параллельно.
- Каждый субагент пишет ровно один отчёт; код, миграции, конфиги и данные не
  меняются.
- Реализация начинается только после GATE 1 (аудит завершён) и GATE 2
  (архитектура/data contract утверждены).
- Файловое владение фиксируется до старта волны C. До этого оно `TBD`.

## 2. Волна A — read-only аудит

Базовые 7 треков:

| Роль | Отчёт | Область |
|---|---|---|
| SUBAGENT 0 | `docs/audit/CKB_REPOSITORY_RECONNAISSANCE.md` | карта репозитория, execution paths, флаги, tests, jobs |
| SUBAGENT 1 | `docs/audit/CKB_PROVENANCE_AUDIT.md` | document_id/page/offsets, canonical text, OCR map, versions |
| SUBAGENT 2 | `docs/audit/CKB_RETRIEVAL_EVIDENCEPACK_AUDIT.md` | retrieval, candidate pool, EvidencePack, точки подключения |
| SUBAGENT 3 | `docs/audit/CKB_FACT_EVENT_CONFLICT_AUDIT.md` | fact/assertion/event/entity, conflicts, supersession |
| SUBAGENT 4 | `docs/security/CKB_SECURITY_AUDIT.md` | local-only, network, filesystem/shell, case isolation, injection |
| SUBAGENT 5 | `docs/evaluation/CKB_EVALUATION_AUDIT.md` | gold set, evaluator revisions, benchmark protocol |
| SUBAGENT 2b | `docs/audit/CKB_MARKDOWN_SEARCH_FEASIBILITY.md` | Markdown/Wiki как retrieval source, границы replacement |

Дополнительные 13 треков (расширение до лимита 20):

| Роль | Отчёт | Область |
|---|---|---|
| SUBAGENT 0b | `docs/audit/CKB_STORAGE_AUDIT.md` | ORM/БД/миграции, SQLite↔Postgres, транзакции, версии |
| SUBAGENT 0c | `docs/audit/CKB_API_CLI_AUDIT.md` | API/CLI conventions, build/status/query, flags, auth |
| SUBAGENT 3b | `docs/audit/CKB_LEGAL_RISK_DECISIONS.md` | реестр решений, требующих владельца юр. риска |
| SUBAGENT 3c | `docs/audit/CKB_LEGAL_CORPUS_SEPARATION.md` | нормы/практика vs факты дела, редакции, interface |
| SUBAGENT 4b | `docs/security/CKB_LOCAL_MODEL_CAPABILITY.md` | локальные модели, structured output, offline, лимиты |
| SUBAGENT 4c | `docs/security/CKB_PROMPT_INJECTION_TEST_PLAN.md` | синтетические injection-кейсы и критерии PASS/FAIL |
| SUBAGENT 4d | `docs/operations/CKB_OPERATIONS_AUDIT.md` | запуск, backup/restore, rollback, runbook |
| SUBAGENT 4e | `docs/audit/CKB_PERFORMANCE_BUDGET_AUDIT.md` | latency/tokens/ресурсы, лимиты, PARTIAL/FAILED |
| SUBAGENT 5b | `docs/testing/CKB_TEST_GAP_AUDIT.md` | покрытие §16.1–16.3, матрица недостающих тестов |
| SUBAGENT 5c | `docs/evaluation/CKB_BENCHMARK_HARNESS_AUDIT.md` | исполнение A/B/C offline, артефакты, воспроизводимость |
| SUBAGENT 5d | `docs/audit/CKB_TEST_CORPUS_INVENTORY.md` | инвентарь тестовых дел/fixtures без PII |
| SUBAGENT 9b | `docs/audit/CKB_AGENT_OUTPUT_CONTRACT_AUDIT.md` | structured output, task types, validation/repair |
| SUBAGENT 9c | `docs/audit/CKB_WIKI_RENDERING_AUDIT.md` | Markdown renderer, escaping, atomic publish, read-only |

Каждый трек обязан не дублировать другой, а при пересечении ссылаться на
соответствующий отчёт. Все 20 файлов уникальны; общих файлов для записи нет.

Ожидаемый формат каждого отчёта: подтверждённые факты со ссылками
`path:line`, отдельно HYPOTHESIS/UNKNOWN, дефекты с severity, риски и
рекомендации. Заявления без ссылок на код не принимаются.

## 3. Gate после волны A

### GATE 1 — Audit Complete

PASS только если:

- [ ] все 6 отчётов существуют и содержат реальные `path:line`/функции;
- [ ] расхождения между отчётами перечислены и разрешены координатором;
- [ ] составлен список CONFIRMED / HYPOTHESIS / UNKNOWN;
- [ ] определены дублирующие сущности и компоненты для переиспользования;
- [ ] ни один субагент не изменил product-код, миграции или конфиги.

### GATE 2 — Architecture Freeze

PASS только после утверждения:

- [ ] источник истины — БД, Markdown — материализация;
- [ ] модель assertion/event/entity/conflict/supersession;
- [ ] семантика source span и exact quote;
- [ ] границы новых модулей и таблиц;
- [ ] транзакционная публикация Wiki и rollback;
- [ ] read-only query;
- [ ] shadow adapter без изменения production path;
- [ ] security model и benchmark protocol.

## 4. Волна B — архитектура

| Роль | Deliverable |
|---|---|
| SUBAGENT 6 | `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md`, `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md` |

Старт: только после GATE 1. Результат проходит review координатора; до GATE 2
код не пишется.

## 5. Волна C — реализация (после GATE 2)

Предварительные области владения; точные пути будут зафиксированы после аудита:

| Роль | Область | Не имеет права трогать |
|---|---|---|
| SUBAGENT 7 | domain models, repository/storage, миграции CKB | orchestrator, retrieval, renderer |
| SUBAGENT 8 | build pipeline, extraction/gap/verifier/consolidation | миграции, query provider |
| SUBAGENT 9 | Wiki materializer, snapshot publication, read-only query | domain schema, pipeline orchestration |
| SUBAGENT 10 | CKB EvidencePack adapter, shadow logging | production retriever, Draft Orchestrator |
| SUBAGENT 11 | benchmark harness, fixtures, regression suite | production evaluator, gold labels |
| SUBAGENT 12 | независимый security/operations review | product-код без согласования |

Правило: одновременно ни один общий файл, миграция, модель, config или API
router не редактируется двумя агентами.

## 6. Запреты на весь проект

- Не включать CKB по умолчанию; `CASE_KNOWLEDGE_WIKI_ENABLED=false`.
- Не включать `ACTIVE`; максимум `BUILD_ONLY`/`SHADOW`.
- Не менять production retrieval, prompts, Draft Orchestrator, preflight,
  `DRAFT_STRUCTURED_OUTPUT_ENABLED`, evaluator и draft coverage.
- Не использовать облачные LLM/embedding/API.
- Не публиковать Wiki при провале source validation или consistency.
- Не выдавать `NOT DONE` за `DONE`: при блокере фиксировать `BLOCKED` и причину.
