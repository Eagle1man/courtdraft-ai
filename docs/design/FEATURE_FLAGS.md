# Feature Flags (Phase 0/1 design, без внедрения)

Статус: design-only. Код/конфиги/тесты не менялись.
Дата: 2026-12-05.

Связанные артефакты:
- ТЗ `writing-block (19).md`: разделы 23 (фазы), 24 (feature flags), 28 (финальный чеклист).
- `backend/app/config.py`, `.env.example` — существующие флаги/режимы.
- `docs/design/DATABASE_MIGRATION_PLAN.md` — флаги Phase 1B, rollback миграций.
- `docs/design/CASE_ANALYSIS_PACKAGE.md` — CAP/Claim Registry в Shadow Mode.
- `docs/design/PHASE_1_RECONCILIATION.md` — границы legacy/новых сущностей.
- `docs/audit/LOCAL_ONLY_AUDIT.md`, `docs/audit/EGRESS_GAP_REPORT.md` — local-only/egress ограничения.

## 0. Принципы (ТЗ §24 + ограничения проекта)

1. **Default OFF.** Любая новая capability выключена по умолчанию.
2. **Один флаг = одна capability.** Включение одного флага не включает другие (нет скрытых каскадов). Допустима только проверка зависимостей: если зависимость не включена — fail-closed при старте/валидации, а не авто-включение.
3. **Shadow mode не меняет результат.** Shadow-вычисление не влияет на `DraftResult`, verification status/gate, persisted draft/version, экспорт, UI-ответ. Ошибка/таймаут shadow логируется и игнорируется основным pipeline.
4. **Выключение возвращает исходное поведение.** При `*_ENABLED=false` код проходит прежний runtime path; чтение/запись новых таблиц не выполняется (кроме безопасных no-op проверок наличия схемы в maintenance-командах).
5. **Валидация при старте.** `Settings`/startup проверяют типы, допустимые значения, зависимости, local-only/egress policy. Невалидная комбинация в strict/profile режиме даёт fail-closed ошибку старта; небезопасный runtime-fallback — только в явно разрешённом degraded/mock режиме.
6. **Local-only по умолчанию.** Флаги не должны открывать внешний egress неявно. Любой cloud/remote путь требует явного opt-in, отдельного профиля и прохода через egress policy (сейчас startup блокирует `LLM_PROVIDER=openai`; см. audit).

## 1. Реестр флагов

Легенда:
- **Статус:** `existing` — уже есть в `config.py`/`.env.example`; `tz-new` — есть в ТЗ §24, в коде отсутствует; `design-proposed` — предложен в design-доках Phase 1/2, в ТЗ §24 прямо не назван.
- **Где читается (план):** точка валидации + точка ветвления. Для `existing` указано фактическое текущее использование.
- **Эффект:** что включает/разрешает; «не делает» фиксирует границу.

### 1.1 Существующие связанные флаги (config.py / .env.example)

| Флаг | Тип / default | Статус | Где читается сейчас | Что включает / граница |
|---|---|---|---|---|
| `APP_ENV` | `development\|runtime` / `development` | existing | `config.py`; косвенно операционные сценарии | Профиль окружения. Не включает фичи и не переключает mock/real сам по себе. |
| `LLM_PROVIDER` | `mock\|ollama\|openai` / `mock` | existing | `llm/__init__.py` factory, `fav/startup.py`, preflight | Выбор LLM-провайдера. `openai` сейчас блокируется startup local-only guard; factory также fallback в mock без `ALLOW_CLOUD_LLM+OPENAI_API_KEY`. |
| `EMBEDDING_PROVIDER` | `mock\|local` / `mock` | existing | `embeddings/__init__.py`, `fav/startup.py` | Выбор embeddings. `local` использует Ollama `/api/embed`; при недоступности возможен hash fallback только если `EMBEDDINGS_OPTIONAL=true`. |
| `OLLAMA_ENABLED` | bool / `false` | existing | `llm/__init__.py`, `fav/startup.py` | Разрешает Ollama-путь. При `LLM_PROVIDER=ollama` и `false` factory возвращает mock. Startup проверяет local URL Ollama только когда `ollama_enabled=true`. |
| `ALLOW_CLOUD_LLM` | bool / `false` | existing | `config.py`, `llm/__init__.py`, docs/audit | Явный opt-in на cloud LLM. Сам по себе не включает OpenAI; при текущем startup-guard `openai` всё равно fail-closed. |
| `OPENAI_*` (`OPENAI_BASE_URL/API_KEY/MODEL/...`) | str/int/float / см. config | existing | `llm/openai_provider.py`, `llm/model_router.py` | Параметры OpenAI-совместимого провайдера. Не должны использоваться в local-only strict runtime. |
| `MODEL_ROUTING_ENABLED` | bool / `false` | existing | `llm/__init__.py` | Маршрутизация strong/weak моделей. Не меняет провайдера; зависит от корректных имён моделей. |
| `ANSWER_CONTRACT_ENABLED` | bool / `false` | existing | `drafting/orchestrator.py`, preflight/docs | Preflight answer-contract. Не включает retrieval/facts/HITL. |
| `FACTS_ENABLED` | bool / `false` | existing | drafting pipeline / settings | Факты/registry extraction в текущем контуре. Не включает новый Event/Dispute/Claim registry. |
| `RAG_LAWS_ENABLED` | bool / `false` | existing | drafting/orchestrator, retrieval path | RAG по законам. Не включает legal verification/source adapters. |
| `HITL_ENABLED` | bool / `false` | existing | `main.py` router wiring, API routes | Включает HITL endpoints/flow. Не включает auto-approve и не меняет verdict-логику verification. |
| `ORCHESTRATOR_ENABLED` | bool / `false` | existing | settings/orchestrator path | Оркестратор plan/retrieve/analyze/draft/verify. Не включает multi-agent. |
| `MULTI_AGENT_ENABLED` | bool / `false` | existing | drafting/orchestrator | Multi-agent ветка. Не включает orchestrator/HITL. |
| `GRAPHRAG_ENABLED` | bool / `false` | existing | retrieval/graph path | GraphRAG-обогащение. Не включает legal verification. |
| `RERANK_ENABLED` | bool / `false` | existing | rerank provider, retrieval | LLM-rerank кандидатов. Не включает dense/lexical search сами по себе. |
| `CASE_INGEST_ENABLED` | bool / `false` | existing | case ingest pipeline | Новый ingestion path для больших дел. Не включает case intelligence analysis/shadow. |
| `CASE_INGEST_MAX_DOCUMENTS` | int / `500` | existing | config/ingest validation | Лимит документов. Guardrail, не фича. |
| `CASE_INDEX_INCREMENTAL` | bool / `true` | existing | ingest/index path | Инкрементальная индексация. Работает только в рамках включённого ingest. |
| `CASE_LEXICAL_SEARCH_ENABLED` | bool / `true` | existing | retrieval/index path | Лексический поиск по делу. Не включает dense/rerank. |
| `CASE_DENSE_SEARCH_ENABLED` | bool / `true` | existing | retrieval/index path | Dense-поиск по делу. Не включает embeddings provider auto-switch. |
| `CASE_RERANKER_ENABLED` | bool / `false` | existing | case retrieval path | Reranker кейс-поиска (отдельно от общего `RERANK_ENABLED` — требуется согласование имён/семантики). |
| `LEGAL_VERIFICATION_ENABLED` | bool / `false` | existing | legal verification path | Включает legal verification контур. Не включает внешние source adapters. |
| `LEGAL_HISTORY_STRICT` | bool / `true` | existing | legal verification | Строгая проверка редакции/даты. Имеет смысл только при `LEGAL_VERIFICATION_ENABLED=true` (иначе ignored). |
| `LEGAL_SOURCE_PROVIDER` | str / `local` | existing | legal source selection | Выбор источника норм (`local` по умолчанию). Значения вне allowlist — ошибка старта. |
| `LEGAL_SOURCE_SNAPSHOT_ID` | str / `""` | existing | legal source selection | Фиксирует snapshot. Пустое значение допустимо только там, где local snapshot не обязателен; для strict verification — validation warning/error по политике. |
| `LEGAL_GARANT_ENABLED` | bool / `false` | existing | legal source adapters | Внешний/платный/нелокальный адаптер (по ТЗ — риск). В strict local-only должен быть запрещён. |
| `LEGAL_REMOTE_MCP_ENABLED` | bool / `false` | existing | legal source adapters | Remote MCP источник. В strict local-only запрещён. |
| `LEGAL_RUSLAWOD_ENABLED` | bool / `false` | existing | legal source adapters | Источник ruslawod. Разрешён только если endpoint локальный/allowlisted и подтверждён egress policy. |
| `LEGAL_NLI_ENABLED` | bool / `false` | existing | legal verification/NLI | NLI-проверка. Не включает remote модели. |
| `CLOUD_BUDGET_RUB` | float / `0.0` | existing | `OpenAIProvider` | Лимит расходов. Не разрешение на cloud; при `0` cloud budget-check блокирует вызов. |
| `RESPONSE_CACHE_ENABLED` | bool / `true` | existing | LLM cache | Кэш ответов. Не должен кэшировать запрещённые/ошибочные security-path ответы. |
| `JOB_RESUME_ENABLED` | bool / `true` | existing | job resume path | Resume фоновых задач. Не включает новые job types. |
| `AUTH_MODE` | `off\|local` / `off` | existing | main/auth | Режим auth. `local` требует secret/CSRF/rate-limit review. |
| `INJECTION_GUARD_ENABLED` | bool / `false` | existing | ingestion guard | Guard против prompt injection. Не включает внешний сервис. |

### 1.2 Новые флаги ТЗ §24 (целевая матрица)

Все флаги ниже **отсутствуют в текущем `config.py`** и должны добавляться только через Settings + `.env.example` + валидацию (в будущей реализации).

| Флаг | Тип / default (ТЗ) | Статус | Где читать (план) | Что включает | Что НЕ включает |
|---|---|---|---|---|---|
| `CASE_INTELLIGENCE_ENABLED` | bool / `false` | tz-new | `Settings`; точка входа CAP builder/shadow orchestration | Разрешает контур Case Intelligence (CAP/registry orchestration) как capability | Не включает под-фичи, не переключает draft на CAP, не включает shadow сам по себе |
| `EVIDENCE_REGISTRY_ENABLED` | bool / `false` | tz-new | evidence builder/resolver | Использование Evidence Registry vNext как источника evidence-структур | Не включает факт/события/споры/claim registry |
| `FACT_REGISTRY_ENABLED` | bool / `false` | tz-new | fact extraction/registry service | Построение/чтение Fact Registry vNext | Не включает Event/Dispute/Contradiction/CAP consumer path |
| `EVENT_REGISTRY_ENABLED` | bool / `false` | tz-new | event builder/linker | Построение Event/EventMention/identity decisions | Не включает автоматический merge в draft, не включает probabilistic auto-merge |
| `DISPUTE_ANALYZER_ENABLED` | bool / `false` | tz-new | dispute analyzer | Классификацию disputed/undisputed/partially/conflicting | Не включает contradiction detector и не меняет verification verdict |
| `CONTRADICTION_DETECTOR_ENABLED` | bool / `false` | tz-new | contradiction detector | Детекцию противоречий (rule-first) | Не включает LLM-only adjudication, не блокирует draft сам по себе |
| `MAP_REDUCE_ANALYSIS_ENABLED` | bool / `false` | tz-new | case analysis orchestrator | Map-Reduce обработку больших дел | Не включает внешний compute/очереди; не меняет лимиты без ресурс-политики |
| `CANONICAL_JUDGMENT_ENABLED` | bool / `false` | tz-new | canonical schema builder/validator | Формирование/валидацию Canonical Judgment Schema | Не включает публикацию/экспорт как финальный акт |
| `CRAM_ENABLED` | bool / `false` | tz-new | experiments/cram only | Экспериментальный CRAM consistency контур | Не production pipeline, не runtime default |
| `DECISION_MODEL_ENABLED` | bool / `false` | tz-new | experiments/decision_model only | Экспериментальный decision model контур | Не production pipeline |
| `MULTI_HYPOTHESIS_ENABLED` | bool / `false` | tz-new | experiments/multi_hypothesis only | Экспериментальные гипотезы | Не production pipeline |
| `PLATO_KEY_EXPERIMENT_ENABLED` | bool / `false` | tz-new | experiments/plato_key only | Эксперимент Plato's Key | Не production pipeline |
| `CASE_INTELLIGENCE_SHADOW_MODE` | bool / `true` в ТЗ | tz-new | CAP shadow runner/comparator | Разрешает shadow-сравнение CAP vs legacy (только когда разрешён shadow запуск) | Не меняет draft/verification/export; не включает production-consumer |

### 1.3 Флаги/настройки, предложенные design-доками (нужна нормализация имён)

Эти имена встречаются в design-доках и **конфликтуют/уточняют** ТЗ §24. До реализации нужен ADR по именованию.

| Флаг (как в документе) | Тип / default | Статус | Источник | Предлагаемая нормализация |
|---|---|---|---|---|
| `EVIDENCE_REGISTRY_V2_ENABLED` | bool / `false` | design-proposed | DB Migration Plan | Либо алиас к `EVIDENCE_REGISTRY_ENABLED`, либо отдельный флаг «v2 storage/write-path». Не вводить оба без матрицы совместимости. |
| `FACT_REGISTRY_V2_ENABLED` | bool / `false` | design-proposed | DB Migration Plan | Аналогично: согласовать с `FACT_REGISTRY_ENABLED`. |
| `CASE_INTELLIGENCE_ENABLED` | bool / `false` | design-proposed/tz-new | Migration Plan + ТЗ | Оставить как master capability flag. |
| `CASE_INTELLIGENCE_SHADOW_MODE` | bool / `true` | design-proposed/tz-new | Migration Plan + ТЗ | Сохранить имя ТЗ; семантика «shadow не влияет на результат» обязательна. |
| `CLAIM_REGISTRY_ENABLED` | bool / `false` | design-proposed | Migration Plan | Добавить в ТЗ/конфиг как отдельный флаг Phase 2+ (сейчас отсутствует в §24). |
| `CAP_SHADOW_ENABLED` | bool / `false` | design-proposed | CAP doc | Нормализовать: это не то же самое, что `CASE_INTELLIGENCE_SHADOW_MODE`. Предлагается `CASE_INTELLIGENCE_SHADOW_MODE` (режим) + `CASE_INTELLIGENCE_SHADOW_COMPARE_ENABLED` или использовать существующий master+shadow пару; см. риски. |
| `CAP_SHADOW_PERSIST` | bool / `false` | design-proposed | CAP doc | Отдельный opt-in на persist сравнения/метаданных shadow. Default off. |
| `CAP_CLAIM_REGISTRY_SHADOW` | bool / `false` | design-proposed | CAP doc | Подфлаг shadow для claim-registry; зависим от `CLAIM_REGISTRY_ENABLED` и shadow-mode. |
| `CAP_SHADOW_TIMEOUT_MS` | int / TBD | design-proposed | CAP doc | Числовой guardrail, не capability flag. |

## 2. Правила поведения флагов

### 2.1 Обязательные правила

- **Default off:** все `*_ENABLED=false`, кроме явно документированного режима `CASE_INTELLIGENCE_SHADOW_MODE` — но сам shadow-запуск разрешён только при `CASE_INTELLIGENCE_ENABLED=true` (см. зависимости). Это устраняет неоднозначность ТЗ «shadow=true по умолчанию».
- **Нет автo-каскада:** установка `CASE_INTELLIGENCE_ENABLED=true` не включает `EVIDENCE_REGISTRY_ENABLED`, `FACT_REGISTRY_ENABLED` и т.д.
- **Fail-closed зависимости:** если включена дочерняя capability без prerequisite, приложение не стартует (или capability не регистрируется в строгом профиле) с явной ошибкой конфигурации.
- **No-op при выключении:** код не создаёт/не читает новые сущности CAP/registry, не запускает shadow jobs, не пишет shadow-метрики/снапшоты.
- **Shadow side effects:** разрешены только изолированные технические метрики/логи без PII и без влияния на ответ API; persisted shadow-артефакты — только под отдельным флагом persist.
- **Runtime isolation:** ошибки shadow/experimental пути перехватываются, логируются структурированно (IDs/counts/reason code), не поднимаются в основной draft pipeline.
- **Один источник правды:** значение читается из `Settings` (`get_settings()`), не из `os.getenv()` в бизнес-логике.

### 2.2 Матрица «включение / выключение»

| Состояние | Ожидаемое поведение |
|---|---|
| Флаг OFF | Прежний кодовый путь; новые таблицы могут существовать, но не используются. |
| Флаг ON, зависимости ОК | Включается только указанная capability; audit/log содержит событие старта/использования capability. |
| Флаг ON, зависимость OFF | Ошибка конфигурации при старте/валидации. |
| Shadow ON, master OFF | Shadow не запускается (no-op), предупреждение в логах о неактивной конфигурации. |
| Shadow ON, master ON | Shadow запускается после основного результата, результат не меняется. |
| Флаг OFF после ON | Новые записи не создаются; старые данные остаются; чтение legacy path восстанавливается. |

## 3. Зависимости и недопустимые комбинации

### 3.1 Зависимости (requires)

| Флаг | Требует | Причина |
|---|---|---|
| `CASE_INTELLIGENCE_SHADOW_MODE=true` (эффективный shadow запуск) | `CASE_INTELLIGENCE_ENABLED=true` | Shadow — режим Case Intelligence, а не самостоятельная фича. |
| `EVIDENCE_REGISTRY_ENABLED` | `CASE_INTELLIGENCE_ENABLED=true` | Evidence Registry — часть case intelligence контура. |
| `FACT_REGISTRY_ENABLED` | `CASE_INTELLIGENCE_ENABLED=true`, `EVIDENCE_REGISTRY_ENABLED=true` | Факты должны ссылаться на evidence/provenance. |
| `EVENT_REGISTRY_ENABLED` | `CASE_INTELLIGENCE_ENABLED=true`, `FACT_REGISTRY_ENABLED=true` (минимум) | События опираются на факты/упоминания с provenance. |
| `DISPUTE_ANALYZER_ENABLED` | `CASE_INTELLIGENCE_ENABLED=true`, `FACT_REGISTRY_ENABLED=true` | Спор требует позиции/факты. |
| `CONTRADICTION_DETECTOR_ENABLED` | `CASE_INTELLIGENCE_ENABLED=true`, `FACT_REGISTRY_ENABLED=true`, `EVIDENCE_REGISTRY_ENABLED=true` | Противоречие должно иметь evidence/fact refs. |
| `MAP_REDUCE_ANALYSIS_ENABLED` | `CASE_INTELLIGENCE_ENABLED=true` | Оркестрация анализа больших дел. |
| `CANONICAL_JUDGMENT_ENABLED` | `CASE_INTELLIGENCE_ENABLED=true`, `EVIDENCE_REGISTRY_ENABLED=true` | Каноническая схема требует evidence/source spans. |
| `CLAIM_REGISTRY_ENABLED` (design) | `CASE_INTELLIGENCE_ENABLED=true`, `EVIDENCE_REGISTRY_ENABLED=true` | Claim без provenance запрещён. |
| `CAP_SHADOW_PERSIST` (design) | `CASE_INTELLIGENCE_ENABLED=true`, `CASE_INTELLIGENCE_SHADOW_MODE=true` | Persist только для реально выполняемого shadow. |
| `LEGAL_HISTORY_STRICT=true` (смысловой) | `LEGAL_VERIFICATION_ENABLED=true` | Иначе настройка misleading/no-op. |
| `LEGAL_*_ENABLED` (любой внешний адаптер) | `LEGAL_VERIFICATION_ENABLED=true` | Адаптеры не используются вне legal verification. |
| `HITL_ENABLED` | `AUTH_MODE=local` в shared/production-like окружении (политика) | HITL-решения должны быть атрибутированы пользователю. Для локального single-user допускается только явный документированный режим. |
| `MULTI_AGENT_ENABLED` | совместимый `ORCHESTRATOR_ENABLED`/pipeline mode (по фактической реализации) | Избежать двух конкурирующих orchestration paths. |
| `MODEL_ROUTING_ENABLED` | непустые `STRONG_MODEL`/`WEAK_MODEL` при quota/route использовании | Иначе скрытый fallback. |

### 3.2 Запрещённые комбинации (fail-closed)

| Комбинация | Политика | Действие |
|---|---|---|
| `LLM_PROVIDER=openai` в strict local-only профиле | Запрещено (текущий startup invariant) | Ошибка старта. |
| `ALLOW_CLOUD_LLM=true` при strict local-only профиле | Запрещено | Ошибка старта. |
| `LEGAL_REMOTE_MCP_ENABLED=true` при strict local-only профиле | Запрещено | Ошибка старта. |
| `LEGAL_GARANT_ENABLED=true` при strict local-only профиле | Запрещено по умолчанию; разрешение только в отдельном non-local профиле с egress policy | Ошибка старта в local-only. |
| Любой внешний URL источника/провайдера при local-only политике (`QDRANT_MODE=server` на non-local, embedding/rerank/ollama base URL non-local, non-local CORS origin) | Запрещено (см. EGRESS_GAP_REPORT) | Ошибка старта/ошибка инициализации компонента. |
| `CASE_INTELLIGENCE_SHADOW_MODE=true` и при этом включён consumer-path, меняющий draft/verification | Запрещено | Конфиг/код-ревью блок: shadow не может быть consumer. |
| `CRAM_ENABLED`/`DECISION_MODEL_ENABLED`/`MULTI_HYPOTHESIS_ENABLED`/`PLATO_KEY_EXPERIMENT_ENABLED` в production runtime | Запрещено | Ошибка старта при `APP_ENV=runtime` или production profile. |
| `MAP_REDUCE_ANALYSIS_ENABLED=true` без `CASE_INGEST_ENABLED`/resource limits policy (если pipeline требует ingest context) | Запрещено до уточнения контракта | Ошибка валидации. |
| `CANONICAL_JUDGMENT_ENABLED=true` без storage/schema/versioning миграций | Запрещено | Ошибка preflight/migration check. |
| `FACT_REGISTRY_V2_ENABLED` и `FACT_REGISTRY_ENABLED` с противоречивой семантикой | Запрещено до ADR | Ошибка валидации конфигурации. |

### 3.3 Мягкие предупреждения (startup warning / degraded)

| Комбинация | Действие |
|---|---|
| `CASE_INTELLIGENCE_SHADOW_MODE=true`, но `CASE_INTELLIGENCE_ENABLED=false` | Warning: shadow не активен. |
| `LEGAL_HISTORY_STRICT=true`, `LEGAL_VERIFICATION_ENABLED=false` | Warning: настройка не применяется. |
| `RERANK_ENABLED=true`, но rerank provider недоступен | Degraded/fallback только если явно разрешён; иначе ошибка capability. |
| `EMBEDDING_PROVIDER=local`, но Ollama недоступен и `EMBEDDINGS_OPTIONAL=true` | Degraded mock/hash embeddings (существующее поведение). |
| `JOB_RESUME_ENABLED=true` при отсутствии устойчивого storage/jobs table | Warning + disable resume. |

## 4. Rollback-матрица

Принцип: rollback = выключить флаг(и) + остановить фоновые задачи + вернуть предыдущий конфиг. Данные и миграции additive; destructive rollback данных не выполняется автоматически.

| Флаг / группа | Что отключает при OFF | Какие данные/миграции остаются | Операционный rollback |
|---|---|---|---|
| `CASE_INTELLIGENCE_ENABLED` | CAP builder, registry orchestration, shadow/compare entrypoint | Таблицы `case_analysis_packages/*` (если созданы), существующие CAP snapshots/rows | Выключить флаг, перезапустить backend, остановить analysis workers. Draft идёт по legacy EvidencePack. |
| `CASE_INTELLIGENCE_SHADOW_MODE` | Shadow build/compare | Уже созданные shadow packages/reports/метрики | Выключить флаг; игнорировать существующие `is_shadow=true` записи. |
| `EVIDENCE_REGISTRY_ENABLED` / `*_V2` | Чтение/запись v2 evidence path | `document_manifests/pages/spans`, `case_evidence_spans` и миграции M1.001/M1.002 | Выключить флаг; использовать legacy `EvidenceItem`/pack. Новые таблицы остаются пустыми/неиспользуемыми. |
| `FACT_REGISTRY_ENABLED` / `*_V2` | Новая fact extraction/write/read | `case_facts`, `case_amount_items`, link tables, backfill markers | Выключить флаг; legacy `FactRegistry`/existing facts path остаётся источником. Не удалять backfill audit rows. |
| `EVENT_REGISTRY_ENABLED` | Event extraction/linking/merge-log writes | `case_events`, `case_event_mentions`, `event_type_profiles`, `case_event_identity_decisions`, `case_event_merge_log` | Выключить флаг; не запускать event jobs; существующие event rows не участвуют в draft. |
| `DISPUTE_ANALYZER_ENABLED` | Формирование dispute structures | `case_disputes` и link tables | Выключить флаг; unresolved questions формируются legacy путём. |
| `CONTRADICTION_DETECTOR_ENABLED` | Детекцию contradictions | `case_contradictions` | Выключить флаг; существующие records помечаются как неактивные для consumer (без удаления). |
| `MAP_REDUCE_ANALYSIS_ENABLED` | Map-Reduce orchestration | Checkpoints/artifacts в `runs_dir`/job tables (если появятся) | Выключить флаг, остановить workers, дождаться drain; повторить в обычном режиме. |
| `CANONICAL_JUDGMENT_ENABLED` | Canonical schema generation/validation | Canonical artifacts/snapshots | Выключить флаг; использовать legacy draft/report path. |
| `CRAM_ENABLED` / `DECISION_MODEL_ENABLED` / `MULTI_HYPOTHESIS_ENABLED` / `PLATO_KEY_EXPERIMENT_ENABLED` | Экспериментальные модули/метрики | Локальные experiment artifacts в `runs_dir/experiments` (если есть) | Выключить флаг; не промоутить артефакты в runtime. |
| `CLAIM_REGISTRY_ENABLED` (design) | Claim extraction/registry persistence/claim-level gate integration | `case_claims` и claim link tables | Выключить флаг; verification возвращается к legacy claim-check path; данные claims сохраняются для аудита. |
| `LEGAL_VERIFICATION_ENABLED` | Legal verification checks | Legal registry tables/snapshots (`legal_*`) | Выключить флаг; legal context работает как раньше/ограниченно. |
| `LEGAL_* source adapter flags` | Конкретный внешний/отдельный источник | Снэпшоты/кэш уже загруженных данных | Выключить флаг адаптера; оставить local provider/snapshot. |
| `CASE_INGEST_ENABLED` | Новый ingest pipeline | Ingest jobs/steps/manifests/pages/spans | Выключить флаг; новые загрузки идут через старый путь (если поддерживается) или блокируются с понятной ошибкой. |

### 4.1 Rollback миграций БД (связано с feature flags)

- Миграции Phase 1/2 — additive. Откат флага **не требует** немедленного `alembic downgrade`.
- `alembic downgrade -1` допустим только для additive migration, не затронувшей данные, и только после backup.
- Нельзя downgrade-ить migration, если данные уже используются ручной верификацией/аудитом как источник истины, до экспорта/резервной копии.
- При инциденте: сначала OFF флагов, затем stop workers, затем backup, затем (при необходимости) downgrade.

## 5. Конфиг-валидация

### 5.1 Ошибки старта (fail-closed)

- Неизвестное значение enum (`LLM_PROVIDER`, `EMBEDDING_PROVIDER`, `AUTH_MODE`, `PRODUCT_PROFILE`, `QDRANT_MODE`, `LEGAL_SOURCE_PROVIDER`).
- Несуществующий путь/недопустимый формат для path/int/float/bool полей (pydantic validation).
- `CHUNK_OVERLAP >= CHUNK_SIZE` (существующее правило).
- `AUTH_MODE=local` без `SESSION_SECRET` достаточной длины/энтропии (политика безопасности; текущее поведение нужно усилить при включении local auth).
- `CASE_INTELLIGENCE_SHADOW_MODE` активирует shadow без `CASE_INTELLIGENCE_ENABLED`.
- Любая дочерняя `*_ENABLED` capability без prerequisite.
- `CRAM/DECISION_MODEL/MULTI_HYPOTHESIS/PLATO_KEY_EXPERIMENT_ENABLED=true` в `APP_ENV=runtime` (или production profile).
- Strict local-only нарушения:
  - `LLM_PROVIDER=openai`;
  - `ALLOW_CLOUD_LLM=true`;
  - `LEGAL_REMOTE_MCP_ENABLED=true` / `LEGAL_GARANT_ENABLED=true` (если не введён отдельный non-local профиль);
  - non-local `OLLAMA_BASE_URL` при активном Ollama/local embeddings/rerank;
  - `QDRANT_MODE=server` + non-local `QDRANT_URL`;
  - non-local `CORS_ORIGINS`.

### 5.2 Warning / degraded (не fail-closed)

Только для режимов, где деградация безопасна и не нарушает local-only/юридические инварианты:

- Embeddings unavailable + `EMBEDDINGS_OPTIONAL=true` -> degraded hash/mock embeddings.
- Rerank unavailable при выключенном strict requirement -> fallback без rerank (явно в логах/health).
- `CASE_INTELLIGENCE_SHADOW_MODE=true`, `CASE_INTELLIGENCE_ENABLED=false` -> warning, shadow no-op.
- `LEGAL_HISTORY_STRICT=true`, `LEGAL_VERIFICATION_ENABLED=false` -> warning.
- Пустой `LEGAL_SOURCE_SNAPSHOT_ID` при local provider, если есть безопасный default snapshot -> warning; если snapshot обязателен для strict проверки -> error.

### 5.3 Запрет cloud/local-only нарушений

- Startup-проверка local-only выполняется **до** инициализации сетевых клиентов и до регистрации capability, которые могут делать egress.
- Проверка URL централизуется через `fav.egress`/общий helper (`assert_local_url`/policy wrapper), а не дублируется ad hoc.
- Любой новый адаптер (`LEGAL_*`, rerank, embeddings, corpus fetch, MCP) обязан иметь:
  1. feature flag default off;
  2. URL/endpoint validation;
  3. local-only policy check;
  4. audit/log событие deny без payload/PII.
- `ALLOW_CLOUD_LLM` не считается достаточным основанием в strict local-only профиле; для cloud нужен отдельный явно названный профиль и security review.

## 6. Тесты (план)

Минимальный набор, который должен быть добавлен вместе с реализацией флагов:

### 6.1 Unit/config

- `test_feature_flags_default_off()` — все новые `*_ENABLED` из ТЗ §24 = `False` по умолчанию; `CASE_INTELLIGENCE_SHADOW_MODE` соответствует принятой норме (рекомендация: default `true` в схеме, но эффективен только при master flag; зафиксировать тестом).
- `test_settings_reads_feature_flags_from_env()` — каждое имя читается через `Settings` без alias drift.
- `test_invalid_enum_values_fail_startup()` — provider/mode/profile/source provider.
- `test_invalid_flag_combinations_fail_closed()` — таблица запрещённых комбинаций.
- `test_experimental_flags_forbidden_in_runtime()` — CRAM/Decision/MultiHypothesis/PlatoKey.

### 6.2 Isolation / no behavior change

- `test_legacy_pipeline_unchanged_when_case_intelligence_flags_off()` — snapshot/contract: результат draft/verification не меняется.
- `test_shadow_mode_does_not_change_draft_result()` — с ON/OFF shadow результат идентичен.
- `test_shadow_failure_does_not_fail_generation()` — builder/compare бросает исключение, основной ответ успешен.
- `test_disabling_flag_restores_legacy_path()` — monkeypatch/config toggle: вызывается только legacy branch.

### 6.3 Dependency tests

- `test_fact_registry_requires_evidence_registry()`.
- `test_event_registry_requires_fact_registry()`.
- `test_contradiction_requires_fact_and_evidence()`.
- `test_claim_registry_requires_evidence_and_case_intelligence()`.
- `test_legal_adapter_requires_legal_verification_enabled()`.

### 6.4 Local-only / egress

- `test_local_only_rejects_non_local_qdrant_url()`.
- `test_local_only_rejects_non_local_ollama_base_url_for_embeddings_when_ollama_disabled()` (покрывает gap из EGRESS_GAP_REPORT).
- `test_local_only_rejects_remote_mcp_and_garant_flags()`.
- `test_non_local_cors_origin_rejected_in_strict_profile()`.

### 6.5 Rollback / migrations

- `test_migrations_upgrade_head_on_empty_sqlite()` / postgres smoke.
- `test_new_tables_unused_when_flags_off()` — no writes to CAP/registry tables.
- `test_disable_flag_after_data_exists_does_not_break_legacy_read_path()`.

## 7. Документация для оператора (кратко)

### 7.1 Базовый безопасный режим (dev/MVP)

```env
LLM_PROVIDER=mock
EMBEDDING_PROVIDER=mock
OLLAMA_ENABLED=false
ALLOW_CLOUD_LLM=false
CASE_INTELLIGENCE_ENABLED=false
CASE_INTELLIGENCE_SHADOW_MODE=true
# все новые *_ENABLED=false
```

Ожидание: система работает в legacy/mock-safe режиме, без внешнего egress.

### 7.2 Включение реальной локальной модели (без case intelligence)

```env
LLM_PROVIDER=ollama
EMBEDDING_PROVIDER=local
OLLAMA_ENABLED=true
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_MODEL=<локальная_модель>
ALLOW_CLOUD_LLM=false
```

Перед включением: убедиться, что Ollama доступна локально; `scripts/health.ps1` показывает ожидаемый статус.

### 7.3 Пилот Case Intelligence (только shadow)

```env
CASE_INTELLIGENCE_ENABLED=true
CASE_INTELLIGENCE_SHADOW_MODE=true
# дочерние флаги включать по одному, после миграций и тестов
```

Порядок: backup БД -> `alembic upgrade head` -> включить master flag -> включить одну дочернюю capability -> прогнать smoke/benchmark -> смотреть audit/metrics. При ошибке: выключить дочерний флаг, затем master.

### 7.4 Запрещено оператору в local-only контуре

- Не включать `LLM_PROVIDER=openai` без отдельного security-reviewed non-local профиля.
- Не ставить `ALLOW_CLOUD_LLM=true` в обычном `.env`.
- Не включать `LEGAL_REMOTE_MCP_ENABLED` / `LEGAL_GARANT_ENABLED` в local-only.
- Не включать экспериментальные `CRAM/DECISION_MODEL/MULTI_HYPOTHESIS/PLATO_KEY_*` в runtime.
- Не включать несколько новых capability одновременно при первом пилоте.

## 8. Риски и открытые вопросы

| ID | Риск / вопрос | Влияние | Рекомендация |
|---|---|---|---|
| F-01 | Расхождение имён флагов: ТЗ (`EVIDENCE_REGISTRY_ENABLED`) vs Migration Plan (`EVIDENCE_REGISTRY_V2_ENABLED`, `FACT_REGISTRY_V2_ENABLED`) | Дрифт конфига/кода/тестов | Принять ADR по именованию до реализации; завести одну каноническую таблицу alias/compat. |
| F-02 | `CASE_INTELLIGENCE_SHADOW_MODE=true` в ТЗ при default-off политике может быть неоднозначен | Shadow может «считаться включённым» без master flag | Семантика: флаг хранит режим, но исполнение требует `CASE_INTELLIGENCE_ENABLED=true`; логировать warning. |
| F-03 | `CAP_SHADOW_ENABLED` (CAP doc) vs `CASE_INTELLIGENCE_SHADOW_MODE` (ТЗ/DB plan) | Дублирующие флаги | Не вводить оба; если нужен отдельный технический тумблер, назвать `CASE_INTELLIGENCE_SHADOW_EXECUTION_ENABLED` и описать отличие. |
| F-04 | В коде уже есть `CASE_RERANKER_ENABLED` и `RERANK_ENABLED` | Неясно какой reranker управляет каким путём | Зафиксировать область действия в Settings docstring и health endpoint. |
| F-05 | `LEGAL_GARANT_ENABLED`/`LEGAL_REMOTE_MCP_ENABLED` существуют в config, но local-only startup их не валидирует | Возможная случайная нелокальная интеграция в будущем коде | Добавить явную policy-валидацию до реализации адаптеров. |
| F-06 | `startup.check_local_only()` сейчас проверяет `ollama_base_url` только при `ollama_enabled=true` | Local embeddings/rerank могут обойти проверку (см. EGRESS_GAP_REPORT) | Включить URL-check при любом активном локальном HTTP-клиенте. |
| F-07 | `QDRANT_MODE=server` не проверяется на local-only | Потенциальный egress данных embeddings | Валидировать `qdrant_url` при server mode. |
| F-08 | Claim Registry есть в CAP/DB design, но отсутствует в ТЗ §24 | Неполная матрица rollout | Добавить `CLAIM_REGISTRY_ENABLED=false` в канонический реестр (решение pending). |
| F-09 | `MAP_REDUCE_ANALYSIS_ENABLED` без ресурс-профиля может перегрузить CPU-only 8 GB | OOM/долгие job'ы | Требовать лимиты (`workers`, `batch`, `timeout`, `max_docs`) и отдельный budget-check. |
| F-10 | Experiment flags могут попасть в runtime | Нестабильное поведение/дорогие вычисления | Жёстко запрещать в `APP_ENV=runtime` и production profile. |
| F-11 | «Выключение возвращает исходное поведение» зависит от отсутствия side effects в миграциях | Данные есть, код их не читает — но миграции уже применены | Только additive migrations; rollback через flags, не через drop tables. |
| F-12 | Нет явного профиля `strict_local_only` в config | Политика размазана по checks | Рассмотреть явный `SECURITY_PROFILE=strict_local_only|lab` (design decision, не в этом PR). |

## 9. Критерий готовности design-документа

- [x] Все флаги ТЗ §24 перечислены.
- [x] Существующие связанные флаги перечислены с фактическим default/ролью.
- [x] Правила default-off/shadow/no-cascade/rollback/validation зафиксированы.
- [x] Зависимости и запрещённые комбинации описаны.
- [x] Rollback описан без destructive действий.
- [x] Учтены local-only/egress ограничения из audit.
- [x] Тест-план покрывает defaults, isolation, invalid combos, rollback.
- [x] Явно отмечены открытые вопросы по именованию/семантике.
