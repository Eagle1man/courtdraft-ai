# MAP-REDUCE CASE ANALYSIS — дизайн (Phase 6, design-only)

Статус: проектирование (без изменений кода/БД/миграций).
Дата: 2026-12-05.

Основание: ТЗ §7 (MAP-REDUCE CASE ANALYSIS), §10 (LOCAL RETRIEVAL), §18 (DATABASE & STORAGE); `docs/audit/DATA_FLOW_MAP.md`, `CURRENT_RUNTIME_MAP.md`, `INTEGRATION_RISKS.md`; `docs/design/CASE_INTELLIGENCE_DATA_MODEL.md`, `CASE_ANALYSIS_PACKAGE.md`, `EVENT_IDENTITY_RULES.md`; текущий код ingestion/RAG/trace/job/worker.

## 0. Цель и границы

Цель — добавить опциональный pipeline анализа больших дел (`map-reduce`) для построения структурированного case-analysis (факты/события/суммы/споры/риски/противоречия) с полной provenance, без изменения основного draft pipeline.

Границы Phase 6 (design):
- только дизайн-документ; код/схема/миграции/тесты не меняются;
- основной путь генерации проекта (`DraftService.generate()` + `EvidencePack` + verification/export) остаётся как есть;
- map-reduce работает как отдельный analysis pipeline (shadow/async job), включается feature flag;
- local-only (без облачных LLM/embedding API); CPU 8 GB — режим разработки/ограниченный mock; полноценный run — на целевой машине (RTX 3050) с локальной моделью.

Не-цели:
- не заменять EvidencePack/CAP в runtime;
- не генерировать судебный акт автоматически;
- не «додумывать» факты/даты/суммы/нормы при отсутствии источника.

## 1. Входные данные и канонические источники

### 1.1 Источники истины (существующие)

| Слой | Источник | Что даёт |
|---|---|---|
| Документ/файл | `CaseDocument` + storage blob (`storage_path`/`sha256`) | исходный файл, идентичность, тип |
| Ingestion manifest | `DocumentManifest` / `DocumentPage` / `DocumentSpan` | версия извлечения, страницы, spans, offsets, hash |
| Chunking/RAG | `DocumentChunk` + Qdrant payload (`chunk_id`=`anchor`) | retrieval-единицы, page/paragraph/char offsets |
| Trace evidence | `CaseEvidenceSpan` | каноническая evidence-ссылка для facts/amounts/analysis |
| Нормализованные факты | `CaseFact`, `CaseAmountItem` | структурированные извлечения/ledger |
| Пакет анализа | `CaseAnalysisPackage` (design/canonical target) | версионированный snapshot анализа |

Правило: map-reduce **читает** из manifest/pages/spans/chunks/evidence spans и пишет результат в analysis-артефакты/registry, привязанные к `source_snapshot_hash` (CAP §3.4). `EvidenceItem` (legacy) и JSON snapshots используются только для совместимости/миграции, не как канонический provenance.

### 1.2 Единица анализа (Map Unit)

Базовая единица map — **ChunkRecord** (не «сырой текст без координат»):

```text
ChunkRecord
  case_id
  document_id (CaseDocument.id, legacy/runtime id)
  manifest_id (DocumentManifest.id, ingestion identity)
  page_id?
  span_id?/chunk_id
  page_number/page_label
  paragraph?
  char_start/char_end          # offsets в исходном извлечённом тексте страницы/документа (по контракту ниже)
  section                      # structural heading из chunking
  anchor                       # стабильный якорь (document_id:index или manifest/span anchor)
  text
  text_hash
  source_version               # manifest/document hash + extractor/ocr version
  token_estimate
```

`token_estimate` считается детерминированно локально (без внешнего токенизатора): `ceil(len(text) / 4)` для RU/EN mixed текста как консервативная оценка; точный tokenizer подключается опционально при наличии локальной модели.

## 2. Chunking / сегментация (п.1)

### 2.1 Текущее состояние (as-is)

`app/ingestion/chunking.py` уже реализует структурный chunking:
- разбиение по пустым строкам (`\n\n`) в блоки (`_Block`) с `page`, `paragraph`, `char_start`, `char_end`, `section`;
- заголовки Markdown (`# ...`) обновляют `section`, но не становятся отдельным evidence chunk;
- `Chunk` содержит `index`, `text`, `document_id`, `page`, `paragraph`, `character_start/end`, `section`, `anchor`;
- лимиты берутся из `Settings.chunk_size` / `Settings.chunk_overlap` (по умолчанию 900/120);
- длинные блоки режутся по предложениям/словам с overlap;
- `anchor = f"{document_id}:{index}"`.

`pipeline.py` сохраняет chunks в `DocumentChunk` и индексирует в Qdrant (`CollectionName.DOCUMENTS`), payload включает `case_id/document_id/chunk_id/filename/document_type/page/paragraph/character_start/character_end/text`.

### 2.2 Дизайн для map-reduce

Map-reduce использует **два уровня чанков**:

1. **Retrieval/ingestion chunks (существующие)** — `DocumentChunk`/Qdrant. Используются для candidate pool и обратной навигации.
2. **Analysis chunks (логические, производные)** — окна для LLM-map. По умолчанию совпадают с retrieval chunks; при больших документах агрегируются в батчи/окна.

Правила chunking для анализа:
- не резать середину `DocumentSpan`/абзаца, если span уже определён; граница — по `_Block`/paragraph;
- сохранять исходные `char_start/char_end` относительно того же source text, что хранится в manifest/page extraction (тот же `text_hash`/`source_version`);
- каждый analysis chunk несёт список `source_chunk_ids`/`source_span_ids` (для aggregation trace);
- не нормализовать текст с потерей offset-мэппинга; cleaning допустим только как отдельное представление (`normalized_text`) при сохранении raw `text` и offset basis.

Рекомендуемые лимиты (конфиг, без хардкода в коде):
- `MAP_REDUCE_CHUNK_MAX_CHARS` = `chunk_size` (default 900, совместимость);
- `MAP_REDUCE_CHUNK_OVERLAP_CHARS` = `chunk_overlap` (default 120);
- `MAP_REDUCE_MAP_WINDOW_TOKENS` = 1200 (CPU/mock safe) / 2048 (RTX profile);
- `MAP_REDUCE_MAP_MAX_INPUT_TOKENS` = 70% контекста модели;
- `MAP_REDUCE_MAP_MAX_OUTPUT_TOKENS` = 512–1024 (структурированный JSON);
- `MAP_REDUCE_BATCH_MAX_CHUNKS` = 8 (CPU) / 16–32 (RTX) — по фактическому бюджету;
- `MAP_REDUCE_MAX_CHUNKS_PER_CASE` = soft limit (например 2000) с деградацией в hierarchical mode.

### 2.3 Provenance/offset контракт

Для каждого chunk/фрагмента фиксируются:
- `case_id`, `document_id`, `manifest_id?`, `page_number/page_label`;
- `char_start`, `char_end` (полуинтервал `[start,end)`), `quote`/`text`;
- `text_hash` (chunk) и `source_version` (manifest/doc version);
- `anchor`/`chunk_id`/`span_id`.

Валидация (design rule): если offsets известны, `source_text[start:end]` должен соответствовать quote после допустимой нормализации пробелов; иначе статус фрагмента `REVIEW_REQUIRED/SOURCE_UNAVAILABLE`, но chunk не выбрасывается молча.

## 3. Map: структурированный output по chunk (п.2)

### 3.1 Задача Map

Map обрабатывает один `ChunkRecord` (или малое окно соседних chunks одного документа/секции) и извлекает только то, что явно поддержано текстом.

Запрещено в map:
- придумывать факты/события/суммы/даты/нормы;
- объединять разные события в одно без evidence;
- разрешать противоречия окончательно;
- делать юридические выводы за пределами явно процитированного текста.

### 3.2 Схема MapResult (логическая)

```json
{
  "schema_version": "map_reduce.map.v1",
  "case_id": "uuid",
  "chunk": {
    "chunk_id": "doc:12",
    "manifest_id": "uuid|null",
    "document_id": "uuid",
    "page_number": 3,
    "char_start": 1200,
    "char_end": 1680,
    "source_version": "...",
    "text_hash": "sha256..."
  },
  "facts": [
    {
      "fact_kind": "payment|contract|obligation|breach|procedural|other",
      "statement": "...",
      "normalized": {"value": "..."},
      "party_role": "plaintiff|defendant|court|third_party|unknown",
      "confidence": 0.0,
      "status": "extracted|review_required",
      "source_refs": [{"chunk_id":"doc:12","char_start":1230,"char_end":1290,"quote":"..."}]
    }
  ],
  "claims": [],
  "objections": [],
  "events": [
    {
      "event_type": "payment|filing|contract_signed|hearing|other",
      "date": "YYYY-MM-DD|null",
      "date_qualifier": "exact|document_date|factual_date|received_date|unknown",
      "actor": "...|null",
      "action": "...",
      "object": "...|null",
      "amount": {"value_minor_units": 12300, "currency":"RUB"},
      "confidence": 0.0,
      "source_refs": [{"chunk_id":"doc:12","char_start":1,"char_end":2,"quote":"..."}]
    }
  ],
  "dates": [{"value":"YYYY-MM-DD","qualifier":"...","source_refs":[...]}],
  "amounts": [{"value_minor_units":12300,"currency":"RUB","amount_type":"principal|penalty|fee|total|unknown","source_refs":[...]}],
  "legal_references": [{"act":"...","article":"...","quote":"...","source_refs":[...]}],
  "risks": [{"risk_type":"missing_proof|contradiction|unclear_date|amount_mismatch|unreadable_source","description":"...","source_refs":[...]}],
  "open_questions": ["..."],
  "notes": {"model":"...","prompt_version":"..."}
}
```

Правила:
- каждый элемент в `facts/claims/objections/events/dates/amounts/legal_references/risks` обязан иметь >=1 `source_ref` с `quote` и locator (`chunk_id` + offsets или span id). Иначе элемент помечается `review_required` или отбрасывается на этапе валидации map.
- `confidence` — вспомогательный сигнал, не источник истины; отсутствие confidence допустимо.
- `amounts` нормализуются в minor units + currency (как `CaseAmountItem`).
- даты не нормализуются «угадыванием»: неполная/неоднозначная дата остаётся `review_required` с исходной цитатой.

### 3.3 Реализация map-шага (дизайн)

Порядок обработки одного chunk:
1. Загрузить `ChunkRecord` + минимальный локальный контекст (section, соседние 1–2 абзаца только если внутри окна и с отдельными source refs).
2. Сформировать детерминированный prompt (фиксированный шаблон, версия prompt).
3. Вызвать LLM через `LLMProvider` (никакого прямого Ollama/httpx в агенте/сервисе).
4. Распарсить JSON по схеме; при ошибке парсинга — 1 controlled retry с repair-подсказкой.
5. Провести локальную валидацию provenance/offset/форматов.
6. Сохранить `MapResult` как артефакт (idempotent key = `case_id + chunk_id + source_version + prompt_version + model_id`).

При недоступном LLM/embedding (dev CPU mock mode): map возвращает пустой/частичный `MapResult` с `risks/open_questions` (`llm_unavailable`) и статусом `REVIEW_REQUIRED`; pipeline не падает.

## 4. Reduce: дедуп/merge/иерархия (п.3)

### 4.1 Входы

Reduce получает набор валидных `MapResult` для case snapshot (`source_snapshot_hash`) и строит candidate registry/CAP.

### 4.2 Нормализация перед merge

Детерминированная нормализация:
- whitespace/регистр/ё->е/типографика (только для ключей сравнения, не для quote);
- даты -> ISO `YYYY-MM-DD` или structured partial date;
- суммы -> `minor_units + currency + amount_type`;
- лица/роли -> нормализованные role labels (`plaintiff/defendant/court/third_party/unknown`);
- ссылки на нормы -> `act_code/article/part/point` canonical key где возможно.

### 4.3 Дедуп/merge правила

Общий принцип: **merge только при объяснимом совпадении ключей и отсутствии конфликтующих значений**; иначе сохранять оба объекта и создавать `CaseContradiction`/`review_required`.

| Объект | Ключ дедупа (первичный) | Merge policy |
|---|---|---|
| Fact | `fact_kind + normalized_value_key + party_role? + date_bucket?` | объединять evidence refs; confidence = агрегированная; конфликт значений -> не merge |
| Event mention | `event_type + actor + action + object + date(+/- tolerance by profile) + amount` | хранить mention; event merge через Event Identity Rules |
| Amount | `amount_type + minor_units + currency + source_role + period?` | объединять evidence refs; одинаковая сумма в разных ролях не сливать |
| Date | `value + qualifier + context_key` | не сливать `document_date` и `factual_date` |
| Claim/Objection | `party_role + normalized_statement_key` | merge только при высокой текстовой эквивалентности + совместимых refs |
| Legal reference | `act + article + part/point + edition?` | merge refs; edition conflict -> review |

Конфликты (не silent merge): сумма/дата/сторона/статус обязательства различаются при совпадающем контексте.

### 4.4 Иерархия Reduce

1. **Chunk-level MapResult** (валидированные).
2. **Document reduce**: группировка по `manifest_id/document_id`, локальная дедупликация, сбор document summary.
3. **Group reduce** (для больших дел): группировка по типу/папке/периоду/участнику/процессуальной роли документа.
4. **Case reduce**: глобальная агрегация в CAP candidate (`facts/events/amounts/disputes/contradictions/risks/open_questions`).

Каждый уровень сохраняет `source_map` (какие child ids вошли в агрегат). Агрегат без source_map недопустим.

### 4.5 Provenance и детерминизм

Provenance invariants:
- любой агрегированный fact/event/amount/dispute имеет `evidence_span_ids`/`source_refs` на исходные chunks/spans;
- quote/snippet в UI/артефакте должен ссылаться на проверяемый locator;
- `UNVERIFIABLE`/`REVIEW_REQUIRED` используется вместо угадывания.

Детерминизм reduce:
- сортировка входов: `(document_id, page_number, char_start, chunk_index, chunk_id)`;
- стабильные tie-breakers: hash нормализованного ключа, затем source id;
- фиксированные версии: `cap_schema_version`, `map_prompt_version`, `reduce_rules_version`, `normalizer_version`;
- запрет nondeterministic iteration (set без сортировки) в сериализации;
- `source_snapshot_hash` одинаковый => идентичный результат (кроме audit timestamps).

## 5. Hierarchical map-reduce для больших комплектов (п.4)

### 5.1 Когда включать

Hierarchical mode активируется, если выполнено любое:
- документов > `MAP_REDUCE_HIERARCHICAL_DOC_THRESHOLD` (напр. 20);
- chunks > `MAP_REDUCE_HIERARCHICAL_CHUNK_THRESHOLD` (напр. 300);
- оценка input tokens > бюджет одной reduce-сессии.

### 5.2 Стратегия группировки

Приоритет групп:
1. `document_type` (CLAIM/RESPONSE/CONTRACT/RECEIPT/PROTOCOL/EXPERT_OPINION/OTHER).
2. Явные папки/комплекты из metadata (`metadata_json.folder`/source path), если есть.
3. Временной диапазон (по `filing_date`/document_date/извлечённым датам) для однотипных документов.
4. Fallback: детерминированные батчи по размеру (N chunks/tokens).

Группы формируют `DocumentGroupSummary`:
- group_id, group_type, documents/chunks count;
- key facts/events/amounts/disputes candidates;
- unresolved questions/risks;
- provenance refs на child chunks/spans.

### 5.3 Глобальный reduce

Global reduce принимает только group summaries + top evidence refs (bounded), но сохраняет ссылки на полные child artifacts. Если summary конфликтует с child evidence, приоритет у child evidence; конфликт помечается `REVIEW_REQUIRED`.

## 6. Checkpoint / recovery / resource limits (п.5)

### 6.1 Модель job (интеграция)

Использовать существующий паттерн `JobRecord` (DB) + worker-loop:
- API/сервис создаёт `JobRecord(kind="case_analysis_map_reduce", status=QUEUED, payload_json={...})`.
- Worker забирает job через `claim_next()`/`requeue_expired_leases()` (как `case_evidence_worker.py`).
- Heartbeat продлевает lease во время долгого map/reduce.
- Retry/backoff/fail использует существующие поля (`attempts/max_attempts/next_retry_at/last_error`).

Альтернатива для совместимости: отдельный `case_analysis_jobs`-аналог не вводить в design как обязательный; предпочтение — переиспользование `jobs` + `analysis_artifacts` (storage) и/или `CaseAnalysisPackage` записи.

### 6.2 Checkpointing

Checkpoints пишутся после каждого завершённого атомарного шага:
- `ingest_snapshot_resolved`
- `chunks_enumerated`
- `map_batch_{n}_completed`
- `document_reduce_{document_id}_completed`
- `group_reduce_{group_id}_completed`
- `global_reduce_completed`
- `artifacts_persisted`

Формат checkpoint (JSON artifact, versioned):
```json
{
  "job_id": "uuid",
  "case_id": "uuid",
  "source_snapshot_hash": "...",
  "pipeline_version": "map_reduce.v1",
  "status": "running",
  "progress": {"total_chunks": 120, "mapped_chunks": 40, "reduced_docs": 3},
  "completed_chunk_keys": ["doc:1:hash...", "..."],
  "failed_chunk_keys": [{"key":"...","error_code":"TIMEOUT","attempt":1}],
  "last_checkpoint": "map_batch_5_completed",
  "updated_at": "..."
}
```

Сохранение: `data/analysis/<case_id>/<job_id>/checkpoints/state.json` (atomic write: tmp + replace) + audit event (`case_analysis.checkpoint`).

### 6.3 Resume / идемпотентность

Idempotency key для map-результата:
`sha256(case_id + manifest/document identity + chunk anchor + char range + text_hash + source_version + prompt_version + model_id + schema_version)`.

Resume алгоритм:
1. Загрузить checkpoint/state.
2. Проверить `source_snapshot_hash`; если изменился — не продолжать старый run, создать новый `package_version/job run` (`SUPERSEDED`/new run).
3. Переиспользовать валидные map artifacts по idempotency key.
4. Перезапустить только missing/failed/invalid chunks.
5. Reduce пересчитывается детерминированно из валидных map artifacts (можно кэшировать document/group summaries по hash входов).

### 6.4 Таймауты / лимиты / backpressure

Лимиты (config):
- `MAP_REDUCE_JOB_LEASE_SEC` (default 120, как worker).
- `MAP_REDUCE_HEARTBEAT_SEC` (default 30).
- `MAP_REDUCE_LLM_TIMEOUT_SEC` (per map/reduce call).
- `MAP_REDUCE_MAX_ATTEMPTS` (job-level) и `MAP_REDUCE_CHUNK_MAX_ATTEMPTS`.
- `MAP_REDUCE_MAX_CONCURRENCY` (default 1 на CPU; 2–4 на RTX при бюджете VRAM/RAM).
- `MAP_REDUCE_MAX_CASE_CHARS` / `MAX_TOTAL_CHARS` (soft/hard stop с partial result).
- `MAP_REDUCE_BATCH_SIZE` (chunks per transaction/checkpoint).

Поведение при превышении:
- timeout chunk -> retry с backoff; после лимита пометить chunk `FAILED/TIMEOUT`, job продолжается (partial) если `MAP_REDUCE_ALLOW_PARTIAL=true`;
- OOM/VRAM pressure (локальный runtime) -> снизить concurrency/window size, fallback на hierarchical mode или mock/partial;
- hard limit case size -> `PARTIALLY_PROCESSED/REVIEW_REQUIRED` с reason code.

### 6.5 Атомарность записи

- артефакты chunk/map/reduce писать атомарно (tmp file + rename);
- DB-статус job/package обновлять после успешной записи артефакта/checkpoint;
- нельзя помечать stage completed до фиксации результата stage.

## 7. Интеграция с job/worker/trace (п.6)

### 7.1 Компоненты (предлагаемые)

Без изменения существующего поведения:
- `services/case_analysis_map_reduce.py` (orchestrator, design name) — build snapshot, map, reduce, checkpoints.
- `services/case_analysis_worker.py` — аналог `case_evidence_worker.py` для `kind=case_analysis_map_reduce`.
- `repositories`/storage helpers — reuse `JobRepository`, `AuditRepository`, `CaseEvidence*Repository`.
- API (позже, за флагом): `POST /api/cases/{id}/analysis/map-reduce` -> 202 + job_id; `GET .../status`.

### 7.2 Взаимодействие с существующим trace

- Map/reduce использует `CaseEvidenceSpan`/`DocumentSpan`/`DocumentChunk` как source refs.
- Результаты могут материализоваться в trace-совместимые сущности (`CaseFact`, `CaseAmountItem`, future `CaseEvent*`) только в отдельном режиме `MAP_REDUCE_MATERIALIZE_TRACE=false` по умолчанию.
- По умолчанию писать только analysis artifacts + CAP snapshot (`status=READY_FOR_ANALYSIS/REVIEW_REQUIRED/PARTIALLY_PROCESSED`).

### 7.3 Не ломать основной draft pipeline

Инварианты:
- `DraftService.generate()` не вызывает map-reduce и не ждёт его.
- Отсутствие map-reduce артефактов не влияет на preflight/generation/verification/export.
- Feature flag выключен => новые endpoints/worker не активны, фоновых задач нет.
- Общие компоненты (Qdrant/BM25/retriever) переиспользуются read-only; map-reduce не перестраивает BM25 индекс в draft path.

### 7.4 Наблюдаемость (локальная)

Логировать только IDs/статусы/счётчики/тайминги (без текста документов/PII):
- job_id/case_id/stage/attempt/duration_ms;
- counts: docs/chunks mapped/reduced/failed/review_required;
- reason codes: timeout/parse_error/provenance_missing/source_changed/oom.

Метрики (run_metrics/аналог): `map_chunks_total`, `map_chunks_failed`, `reduce_conflicts_total`, `partial_result`, `resume_reused_chunks`, `duration_ms_total`, `peak_rss_mb` (если доступно).

## 8. Feature flag (п.7)

### 8.1 Конфиг

Добавить в Settings (design):
- `MAP_REDUCE_ANALYSIS_ENABLED: bool = False` (default off)
- `MAP_REDUCE_SHADOW_MODE: bool = True` (не влияет на draft)
- `MAP_REDUCE_ALLOW_PARTIAL: bool = True`
- `MAP_REDUCE_MAX_CONCURRENCY: int = 1`
- `MAP_REDUCE_BATCH_SIZE: int = 8`
- `MAP_REDUCE_LLM_TIMEOUT_SEC: int = 120`
- `MAP_REDUCE_CHUNK_MAX_ATTEMPTS: int = 2`
- `MAP_REDUCE_PROMPT_VERSION: str = "v1"`
- `MAP_REDUCE_RULES_VERSION: str = "v1"`

`.env` пример:
```env
MAP_REDUCE_ANALYSIS_ENABLED=false
MAP_REDUCE_SHADOW_MODE=true
```

### 8.2 Поведение по умолчанию

- default off: кодовые пути не регистрируют worker/route side effects (кроме наличия конфигурации).
- включение только явное (env/config), без авто-включения в dev/runtime.
- при off существующие тесты/пайплайн не меняют поведение.

## 9. Тест-план (п.8)

### 9.1 Unit

- chunking provenance: offsets/page/section/anchor сохраняются при split/overlap.
- map schema validation: reject element без source_refs.
- date/amount normalization: deterministic, no guessing.
- reduce dedup: одинаковые факты сливаются, конфликтные суммы/даты не сливаются.
- identity integration: event mentions не коллапсируются в event без правил.
- deterministic ordering: одинаковый snapshot => одинаковый CAP hash/JSON.

### 9.2 Integration (SQLite, async)

- большой кейс: N документов / M chunks -> job completes, checkpoints созданы, CAP/summary готов.
- обрыв worker посередине map: restart worker -> resume с checkpoint, уже обработанные chunks не пересчитываются.
- timeout одного chunk: retry затем `FAILED` для chunk, partial package при `ALLOW_PARTIAL=true`.
- source change during run: snapshot hash mismatch -> старый run помечается superseded/stale, новый run нужен.
- provenance loss guard: chunk без offsets/quote не становится `SOURCE_VERIFIED`; помечается review_required.

### 9.3 Regression / no-change

- `MAP_REDUCE_ANALYSIS_ENABLED=false`: snapshot тесты draft generation/verification/export без изменений.
- map-reduce worker failure не меняет status draft job и не ломает `/api/health`.
- существующие case evidence worker tests не меняются.

### 9.4 Property/fixture

- golden fixtures на merge/no-merge для событий/сумм/дат.
- fixture "большой кейс" (синтетический) с известным числом chunks и ожидаемыми count-метриками.

## 10. Benchmark / метрики (п.9)

### 10.1 Производительность

Снимать на одинаковом snapshot:
- `wall_time_total_ms`, `map_time_ms`, `reduce_time_ms`;
- `avg_chunk_ms`, `p95_chunk_ms`;
- `chunks_total/mapped/failed/reused_from_checkpoint`;
- `peak_rss_mb` (CPU RAM), `peak_vram_mb` (если CUDA runtime);
- `llm_calls`, `tokens_in/out` (если доступны от локального провайдера);
- `artifacts_bytes`.

Профили:
- CPU-only 8 GB: mock/ограниченный smoke (малый кейс), concurrency=1.
- RTX 3050: реальный локальный LLM, сравнение window/batch размеров.

### 10.2 Качество

- Fact precision/recall/F1 (по golden set).
- Event precision/recall/F1 + over-merge/under-merge.
- Amount accuracy (exact minor units + currency).
- Provenance completeness: % фактов/событий/сумм с валидным source ref.
- Quote/offset integrity rate.
- Contradiction precision/recall (если включено).
- Unsupported/Review-required rate (ожидаемо ненулевая, но объяснимая).

### 10.3 Критерии приёмки (design gate)

- No regression: основной draft pipeline не меняется при flag off.
- Determinism: повторный run на том же snapshot даёт идентичный структурный результат.
- Resume: обрыв не теряет подтверждённые map artifacts.
- Provenance: 100% сохранённых фактов/событий/сумм имеют source refs; невалидные refs помечаются review.

## 11. Риски и открытые вопросы (п.10)

### 11.1 Риски

1. **Контекст/память 8 GB**: большие батчи или параллельный LLM+embedding могут вызвать OOM/подкачку.
   - Митигация: concurrency=1, малые окна, hierarchical mode, partial results.
2. **Качество извлечения на малой модели**: пропуски/ложные факты.
   - Митигация: строгая provenance-валидация, review_required, golden benchmark.
3. **Drift source snapshot**: документы переингестированы во время анализа.
   - Митигация: `source_snapshot_hash`, stale-run detection.
4. **Дубликаты/конфликты сумм и дат**: over-merge.
   - Митигация: conservative merge, Event Identity Rules, contradiction records.
5. **Потеря offsets при OCR/нормализации**.
   - Митигация: хранить raw text + offset basis version; при несовпадении quote->locator помечать unverifiable.
6. **Долгие job на CPU**.
   - Митигация: checkpoint/resume, батчи, таймауты, partial status.
7. **Двойное хранение (chunks + map artifacts + CAP)**.
   - Митигация: хранить артефакты по hash, cleanup policy, лимиты retention.

### 11.2 Открытые вопросы

- Где хранить map artifacts: только FS (`data/analysis/`) или отдельная таблица `analysis_artifacts` (предпочтительно таблица + blob/path для переносимости и аудита)?
- Нужен ли отдельный DB job kind/таблица для analysis stages или достаточно `JobRecord.kind/payload_json`?
- Какой минимальный tokenizer/оценка токенов использовать в mock CPU режиме без тяжёлых зависимостей?
- Материализовать ли reduce-результат в `CaseFact/CaseAmountItem/CaseEvent` сразу или только в CAP snapshot до отдельного approval шага?
- Какой порог partial result считать допустимым для `READY_FOR_ANALYSIS` vs `REVIEW_REQUIRED`?
- Нужна ли ручная UI-кнопка запуска map-reduce в Phase 6+ или только internal API/worker trigger?

## 12. Критерии готовности дизайна (DoD для этого документа)

- Описаны chunking/map/reduce/hierarchical режимы с provenance и детерминизмом.
- Описаны checkpoint/resume/limits/идемпотентность и интеграция с существующим job/worker/trace.
- Зафиксирован feature flag `MAP_REDUCE_ANALYSIS_ENABLED` (default off) и отсутствие влияния на основной draft pipeline.
- Описаны тесты и benchmark (время/память/качество).
- Зафиксированы риски и открытые вопросы.
