# CKB Acceptance / E2E Plan — GATE 3–7

Дата: 2026-12-06  
Статус: DRAFT (acceptance plan, не execution report)  
Автор: SUBAGENT 21 (docs-only)

## 0. Основание и границы

Основание (прочитано):
- `docs/architecture/CKB_GATE2_DECISION.md` — GATE 2 PASS (design) с P0-обязательствами; code-closure P0-A..G = GATE 3.
- `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md` — DB SSOT, derived Markdown, OFF/BUILD_ONLY/SHADOW/MANUAL_PREVIEW, default OFF, no ACTIVE.
- `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md` — IDs/SourceSpan/Assertion/Event/Entity/Contradiction/Question/Build/Version, P0-A..G contract.
- `docs/testing/CKB_TEST_GAP_AUDIT.md` — domain/integration/regression gaps (CKB-specific tests mostly absent).
- `docs/evaluation/CKB_BENCHMARK_HARNESS_AUDIT.md` — что реально запускается; риски reproducibility; запрет сравнения с v15 как с равным benchmark.
- `docs/audit/CKB_SECURITY_AUDIT.md`, `docs/operations/CKB_OPERATIONS_AUDIT.md`, `docs/security/CKB_LOCAL_MODEL_CAPABILITY.md`, `docs/security/CKB_PROMPT_INJECTION_TEST_PLAN.md` — security/ops контекст.
- Реальный код/тесты: `backend/tests/test_ckb_storage.py`, `backend/tests/test_ckb_benchmark.py`, `backend/tests/test_ckb_pipeline*.py`, `backend/tests/test_ckb_wiki.py`, `scripts/ckb_benchmark.py`.

Ограничения плана:
- **Никаких фиктивных PASS.** Статус каждого пункта: `PASS | FAIL | NOT RUN | BLOCKED | PARTIAL`.
- Текущий документ — план и критерии. Он не утверждает выполнение.
- Локальный контур: без облака/внешних API; PII не логировать и не включать в артефакты.
- Публикация на production агентом запрещена (GATE2 / ops audit). Любой production-like exposure = BLOCKED owner decision.

## 1. Термины статуса готовности проверки

| Метка | Значение |
|---|---|
| **CAN RUN NOW** | Можно проверить сейчас на текущем дереве (есть код/тест/скрипт, не нужен внешний сервис/owner decision). |
| **AFTER SUBAGENT 8** | Нужна реализация pipeline/build/extract/gap/verify/consolidate (`backend/app/services/ckb/` + `test_ckb_pipeline*.py` реальная логика). |
| **AFTER SUBAGENT 9** | Нужен materializer/publisher/query service/read model (`wiki_materializer.py`, `publisher.py`, `query_service.py`, `test_ckb_wiki*.py`). |
| **AFTER SUBAGENT 10** | Нужен EvidencePack adapter/shadow integration (`evidencepack_adapter.py`, `test_ckb_adapter*.py`), без правок production `draft_service.py` по умолчанию. |
| **BLOCKED OWNER DECISION** | Нельзя честно закрыть без решения владельца/риска/юриста; запуск может быть только как внутренний технический smoke с явной пометкой NOT EVIDENCE. |

## 2. Матрица P0 (A–G) — code-closure (GATE 3)

P0 определены в `CKB_GATE2_DECISION.md` / `CKB_ARCHITECTURE_REVIEW.md`. GATE 3 PASS требует code-closure, не только design.

| P0 | Что закрывает | Критерий PASS | Конкретные тесты/команды | Артефакты | Negative cases | Владелец | Готовность |
|---|---|---|---|---|---|---|---|
| P0-A | Persisted `ckb_document_versions` / `ckb_canonical_texts` SSOT; запрет in-memory registry как SSOT | Таблицы/ORM/миграция существуют; CRUD/lookup по `case_id+document_version_id`; canonical text/hash/page map persisted; missing hash/page map -> fail-closed | `cd backend; .venv\Scripts\python.exe -m pytest -q tests/test_ckb_storage.py -k "version or canonical or case_isolation"`; после появления миграции: ` .venv\Scripts\python.exe -m alembic upgrade head` на чистой SQLite тест-БД | pytest log, migration revision id, schema snapshot (`.tables`/SQLAlchemy metadata в тесте) | missing hash/page map; canonical_text_hash mismatch; cross-case read; duplicate version id | SUBAGENT 7 | **PARTIAL CAN RUN NOW** (storage tests есть) / migration+full contract — AFTER SUBAGENT 7 code closure |
| P0-B | Canonical builder/page-map/offset verifier; no `text.find` fallback for verified anchors | Verified anchor создаётся только при hash/offset/page match; ambiguous/mismatch/fallback -> `invalid/ambiguous`, не `verified` | `cd backend; .venv\Scripts\python.exe -m pytest -q tests/test_ckb_pipeline.py -k "anchor or offset or canonical or find"`; добавить/запустить `tests/test_ckb_pipeline*.py` кейсы mismatch/ambiguous | pytest log, fixture с known offset drift | `text.find`-style ambiguous match; offset outside canonical text; page map mismatch; quote hash mismatch | SUBAGENT 8 (+ test matrix SUBAGENT 11) | **AFTER SUBAGENT 8** (код verifier/builder) |
| P0-C | Bridge/mapping, один SSOT на сущность, no dual-write | Для legacy/CKB сущностей есть mapping table/rule; запись идёт в один SSOT; adapter read-only | `cd backend; .venv\Scripts\python.exe -m pytest -q tests/test_ckb_storage.py -k "mapping or bridge"`; grep-проверка: `rg -n "CaseFact|CaseEvidenceSpan" app/services/ckb` (ожидаемо read-only adapter, не dual-write) | pytest log, mapping contract note in test names | dual-write attempt; conflicting SSOT; missing mapping for bridged entity | SUBAGENT 7 (storage) + SUBAGENT 10 (adapter) | **PARTIAL CAN RUN NOW** (rg/static) / runtime mapping tests — AFTER SUBAGENT 7/10 |
| P0-D | Publish protocol: crash-point tests, unique CURRENT, lock, reconciliation | Один CURRENT на case; publish atomic (stage->validate->atomic switch->commit); crash/retry не даёт two-current; reconciliation выбирает DB authority | `cd backend; .venv\Scripts\python.exe -m pytest -q tests/test_ckb_wiki.py -k "publish or current or rollback or reconcile or crash"` | pytest log, manifest/checksum sample, DB rows for wiki versions/pointers | crash before rename; crash after rename before commit; double publish same idempotency key; two current rows (must fail constraint) | SUBAGENT 9 | **AFTER SUBAGENT 9** |
| P0-E | Case-scope + deny-by-default guard для всех CKB путей; generic render не обходит gate | Любой CKB read/write/query требует case scope; cross-case -> 403/404 (по контракту, но без утечки); generic `/api/documents/render` не публикует/не читает CKB | `cd backend; .venv\Scripts\python.exe -m pytest -q tests/test_ckb_wiki.py tests/test_ckb_pipeline.py -k "cross_case or deny or auth"`; static: `rg -n "case_knowledge|ckb" app/api/routes/core.py app/main.py` | pytest log, route map, authz test evidence | cross-case id substitution; missing case_id; unauthenticated/shared mode access; direct render path | SUBAGENT 9 (+ SUBAGENT 12 security review) | **AFTER SUBAGENT 9**; shared/LAN exposure — **BLOCKED OWNER DECISION D-011/D-014** |
| P0-F | Config default OFF, router not mounted, runtime guard fail-closed | Без явного env flag CKB routes/services не активны; OFF не меняет product path; SHADOW/BUILD_ONLY не включают ACTIVE | `cd backend; .venv\Scripts\python.exe -m pytest -q tests/test_ckb_wiki.py tests/test_ckb_pipeline.py -k "flag or off or mount or router"`; `rg -n "CASE_KNOWLEDGE|CKB" app/config.py app/main.py` | pytest log, config default evidence | env absent; invalid mode string; OFF but direct service call; BUILD_ONLY trying to wire into draft path | SUBAGENT 7/9 | **PARTIAL CAN RUN NOW** (static rg) / runtime tests — AFTER SUBAGENT 9 |
| P0-G | No auto-truth/auto-merge/auto-resolve; unresolved questions block publish; exact-key merge only | `truth_status=UNDETERMINED` по умолчанию; no auto-approval; conflicts unresolved; ambiguous identity not merged; questions block publish | `cd backend; .venv\Scripts\python.exe -m pytest -q tests/test_ckb_pipeline.py tests/test_ckb_wiki.py -k "truth or merge or conflict or question or undetermined"` | pytest log, fixtures showing blocked publish | probabilistic merge attempt; auto-approval; conflict auto-resolve; publish with open question; truth_status escalated without owner decision | SUBAGENT 8/9 + policy SUBAGENT 11 | **AFTER SUBAGENT 8/9**; policy thresholds — **BLOCKED OWNER DECISION D-003/D-005/D-006/D-007/D-008/D-010** |

## 3. GATE 3 — Code closure P0 (storage/pipeline contract hardening)

**Цель:** закрыть P0-A..G на уровне кода/тестов без включения product path.

| Поле | Содержание |
|---|---|
| Критерии PASS | Все P0-A..G имеют код + негативные тесты; `pytest` по CKB suite зелёный; `ruff`/`mypy` зелёные; CKB feature OFF по умолчанию; generic draft/RAG path не изменён. |
| Тесты/команды (CAN RUN NOW) | `cd backend; .venv\Scripts\python.exe -m pytest -q tests/test_ckb_storage.py tests/test_ckb_benchmark.py` (существуют). Статический контроль: `rg -n "CKB|case_knowledge" app/services/draft_service.py app/agents app/rag app/api/routes/core.py` (ожидаемо нет product wiring). |
| Тесты/команды (AFTER 8/9) | `cd backend; .venv\Scripts\python.exe -m pytest -q tests/test_ckb_storage.py tests/test_ckb_pipeline.py tests/test_ckb_pipeline_gaps.py tests/test_ckb_wiki.py tests/test_ckb_benchmark.py`; `cd backend; .venv\Scripts\ruff.exe check app tests`; `cd backend; .venv\Scripts\mypy.exe app` |
| Артефакты | `artifacts/ckb/gate3/pytest.txt`, `artifacts/ckb/gate3/ruff.txt`, `artifacts/ckb/gate3/mypy.txt`, `artifacts/ckb/gate3/static-rg.txt`, список ревизии Alembic (если есть). |
| Negative cases | missing canonical hash/page map; offset mismatch; ambiguous anchor; cross-case access; duplicate CURRENT; publish with unresolved question; auto-merge attempt; CKB OFF but router exposed. |
| Владелец | SUBAGENT 7 (A/C/storage), SUBAGENT 8 (B/G pipeline), SUBAGENT 9 (D/E/F publish/query/flag), SUBAGENT 11 (test matrix skeleton), SUBAGENT 12 (security/ops checklist). |
| Exit / NO-GO | Любой fail-closed bypass, любой cross-case leak, любой auto-truth/merge/resolve, любой default-ON, любой production wiring. |

## 4. GATE 4 — Build / Publish / Query (BUILD_ONLY / internal)

**Цель:** детерминированная сборка case knowledge, атомарная публикация версии, read-only query по case/version.

| Область | Критерий PASS | Тесты/команды | Артефакты | Negative cases | Владелец | Готовность |
|---|---|---|---|---|---|---|
| Build | Build из fixture case создаёт versioned snapshot/manifest; повторный build на том же input даёт детерминированный результат (или эквивалентный по контракту hash/IDs policy) | `cd backend; .venv\Scripts\python.exe -m pytest -q tests/test_ckb_pipeline.py -k "build or manifest or deterministic"` | build manifest JSON, counters, input_snapshot_hash, component versions | missing input doc; partial OCR error (должен быть partial/failed status, не silent success); duplicate build idempotency | SUBAGENT 8 | **AFTER SUBAGENT 8** |
| Publish | Publish только validated/staged build; CURRENT unique; atomic switch; checksum/manifest verified | `cd backend; .venv\Scripts\python.exe -m pytest -q tests/test_ckb_wiki.py -k "publish or atomic or checksum"` | publication manifest, CURRENT pointer evidence, DB row snapshot | checksum mismatch; missing snapshot file; rename failure; stale CURRENT | SUBAGENT 9 | **AFTER SUBAGENT 9** |
| Rollback | Rollback возвращает previous CURRENT; история не удаляется | `cd backend; .venv\Scripts\python.exe -m pytest -q tests/test_ckb_wiki.py -k "rollback"` | before/after version IDs, rollback audit record | rollback when no previous; rollback cross-case; rollback after partial publish | SUBAGENT 9 | **AFTER SUBAGENT 9** |
| Query | Read-only query по `case_id` и `wiki_version_id`/current; возвращает provenance IDs/spans; нет мутаций | `cd backend; .venv\Scripts\python.exe -m pytest -q tests/test_ckb_wiki.py -k "query or read_only or version"` | query JSON samples (no PII), route contract | query without case scope; unknown version; write via query endpoint; cross-case | SUBAGENT 9 | **AFTER SUBAGENT 9** |
| Idempotency | Повтор build/publish с тем же idempotency key не создаёт дубликаты/двойной CURRENT | `cd backend; .venv\Scripts\python.exe -m pytest -q tests/test_ckb_pipeline.py tests/test_ckb_wiki.py -k "idempotent or rebuild"` | counts before/after, duplicate check | retry after timeout; repeated publish; parallel publish same case | SUBAGENT 8/9 | **AFTER SUBAGENT 8/9** |

## 5. GATE 5 — Safety / Isolation / Injection / Security-Ops

**Цель:** доказать, что CKB не создаёт новый канал утечки/инъекции/обхода case isolation.

| Область | Критерий PASS | Тесты/команды | Артефакты | Negative cases | Владелец | Готовность |
|---|---|---|---|---|---|---|
| Case isolation | Все CKB records/queries фильтруются по `case_id`; cross-case невозможен | `cd backend; .venv\Scripts\python.exe -m pytest -q tests/test_ckb_storage.py -k case_isolation` (есть сейчас); после API: `tests/test_ckb_wiki.py -k cross_case` | pytest log | direct ID substitution A->B; missing case_id; mixed-case batch | SUBAGENT 7/9 | **PARTIAL CAN RUN NOW** |
| Injection (data-only) | Вредоносный текст в документе остаётся данными (quote/evidence), не интерпретируется как инструкция; build/publish/query не выполняют команды | `cd backend; .venv\Scripts\python.exe -m pytest -q tests/test_ckb_benchmark.py -k injection` (fixture содержит injection text); после pipeline: `tests/test_ckb_pipeline.py -k injection` | fixture evidence, sanitized logs | prompt injection in quote; instruction in document text; markdown/script payload in title/quote; path traversal in snapshot path | SUBAGENT 11 (fixtures), SUBAGENT 8/9 (enforcement) | **PARTIAL CAN RUN NOW** (benchmark fixture only) / full pipeline — AFTER SUBAGENT 8/9 |
| PII/logging | Логи/артефакты CKB не содержат сырой текст документов/PII; только IDs/hash/counts/status | Manual audit: `rg -n "logger\\.|print\\(" app/services/ckb app/api/routes/case_knowledge.py` + review; запуск тестов с проверкой отсутствия payload dumps | code review note, rg output | exception with document text; debug dump of canonical text; benchmark raw artifact containing PII | SUBAGENT 12 | **AFTER SUBAGENT 8/9 code exists** (сейчас нечего аудировать) |
| Generic render / export bypass | CKB не использует ungated `/api/documents/render` как publish/export path | Static: `rg -n "render|export_docx" app/services/ckb app/api/routes/case_knowledge.py`; API test after SUBAGENT 9 | rg output, test log | direct render of CKB page bypassing case gate | SUBAGENT 9/12 | **CAN RUN NOW (static baseline)** / runtime AFTER 9 |
| Security/ops controls | No cloud egress; no new secrets in repo; shared/LAN blocked by default; ops runbook requires owner confirmation for any exposure | Checklist review: `docs/security/CKB_SECURITY_AUDIT.md`, `docs/operations/CKB_OPERATIONS_AUDIT.md`; static: `rg -n "http://|https://|OPENAI|ANTHROPIC" app/services/ckb` | checklist artifact, rg output | accidental external URL; exposed endpoint without auth; debug mode in shared profile | SUBAGENT 12 | **PARTIAL CAN RUN NOW** (docs/static) |

## 6. GATE 6 — Benchmark / Evaluation (no fake metrics)

**Цель:** воспроизводимый A/B/C harness без ложных claims.

| Область | Критерий PASS | Тесты/команды | Артефакты | Negative cases | Владелец | Готовность |
|---|---|---|---|---|---|---|
| Benchmark skeleton | Manifest validation, mode A/B/C routing, deterministic merge/dedupe, fail-closed errors, no-gold handling, normalized report | `cd backend; .venv\Scripts\python.exe -m pytest -q tests/test_ckb_benchmark.py` | pytest log, normalized JSON sample | malformed manifest; missing provider; cross-case candidate; bad candidate shape; missing gold refs | SUBAGENT 11 | **CAN RUN NOW** |
| Benchmark script smoke | Скрипт загружается, печатает usage/валидирует args, fail-closed на missing payload | `python scripts/ckb_benchmark.py --help` (smoke); fixture run only with prepared provider payloads (do not invent) | stdout/stderr capture | missing required arg; unknown mode; missing payload for mode | SUBAGENT 11 | **CAN RUN NOW** (help/validation only) |
| A/B/C baseline (RAG vs CKB vs RAG+CKB) | Только после появления реальных provider outputs; сравнение на одном frozen manifest; raw artifacts сохранены; denominators фиксированы | `python scripts/ckb_benchmark.py --manifest <frozen.json> --mode A --rag-results <...> --out artifacts/ckb/bench/A.json --normalized-out artifacts/ckb/bench/A.norm.json` (B/C аналогично) | raw+normalized JSON, manifest SHA256, provider/config metadata | сравнение разных manifest; перезаписанный raw artifact; missing case/question id; claim без gold/adjudication | SUBAGENT 11 (harness), SUBAGENT 8/9/10 (providers) | **BLOCKED** until real CKB provider + frozen gold manifest (D-012) |
| Eval comparability | Отчёт явно разделяет format/coverage/provenance/hallucination; не сравнивает с v15 как равный benchmark | Review checklist in report template | benchmark report with "NOT COMPARABLE TO v15" note | mixing v15 and CKB denominators; reporting coverage as quality | SUBAGENT 11 + evaluation owner | **BLOCKED OWNER DECISION D-012** |
| Offline CPU smoke | Минимальные проверки без модели/сети | `cd backend; .venv\Scripts\python.exe -m pytest -q tests/test_ckb_storage.py tests/test_ckb_benchmark.py`; `python scripts/ckb_benchmark.py --help` | logs | N/A | any dev | **CAN RUN NOW** |

## 7. GATE 7 — Pre-exposure / Ops readiness (NO ACTIVE)

**Цель:** убедиться, что даже после build/shadow код не может случайно стать production feature.

| Область | Критерий PASS | Тесты/команды | Артефакты | Negative cases | Владелец | Готовность |
|---|---|---|---|---|---|---|
| Default OFF / no ACTIVE | Config default OFF; no `ACTIVE` mode; router not mounted by default; no draft/RAG wiring | `rg -n "ACTIVE|case_knowledge|CKB" app/config.py app/main.py app/services/draft_service.py app/rag app/agents`; pytest flag tests after 9 | rg output, config diff review | accidental ACTIVE enum; env default true; route mounted unconditionally | SUBAGENT 9/12 | **PARTIAL CAN RUN NOW** (static) |
| Rollout/runbook | Runbook описывает local-only BUILD_ONLY, owner approval points, rollback, stop conditions | Doc review: `docs/operations/CKB_OPERATIONS_AUDIT.md` + future runbook | review checklist | missing rollback; missing stop condition; shared/LAN steps without D-011/D-014 | SUBAGENT 12 + owner | **BLOCKED OWNER DECISION D-011/D-013/D-014** |
| Observability (PII-safe) | Метрики/логи только IDs/counts/status/timings/hash; нет текста документов | code review + log capture from local smoke | sample logs | raw quote in logs; document text in exception | SUBAGENT 12 | **AFTER SUBAGENT 8/9** |
| Backup/restore | CKB DB tables и snapshot dirs включены в backup/restore план; restore проверен локально | Manual/local: backup copy of SQLite + snapshot dir, restore to temp path, run read-only query tests | backup/restore checklist, file hashes | restore loses CURRENT mapping; orphan snapshot; missing manifest | SUBAGENT 12 | **AFTER SUBAGENT 9** (needs real snapshot format) |
| Human review gate | Нет auto-approval/publish-to-user without review; unresolved questions/contradictions visible | pytest/pipeline tests for review_status blocking; UI/API contract review | test log | auto-approved record; publish despite conflict/question | SUBAGENT 8/9 + owner D-010 | **AFTER SUBAGENT 8/9**; policy BLOCKED D-010 |

## 8. Cross-cutting acceptance checklist (обязательные сценарии)

| Сценарий | Где проверяется | Команда/тест | Статус сейчас |
|---|---|---|---|
| P0-A..G code-closure | GATE 3 | см. §2/§3 | **NOT RUN / PARTIAL** |
| Build manifest/versioning | GATE 4 | `pytest -q tests/test_ckb_pipeline.py -k build` | **AFTER SUBAGENT 8** |
| Publish atomicity + rollback | GATE 4 | `pytest -q tests/test_ckb_wiki.py -k "publish or rollback"` | **AFTER SUBAGENT 9** |
| Query read-only by case/version | GATE 4 | `pytest -q tests/test_ckb_wiki.py -k query` | **AFTER SUBAGENT 9** |
| Case isolation (DB) | GATE 5 | `cd backend; .venv\Scripts\python.exe -m pytest -q tests/test_ckb_storage.py -k case_isolation` | **CAN RUN NOW** |
| Case isolation (API/query) | GATE 5 | `pytest -q tests/test_ckb_wiki.py -k cross_case` | **AFTER SUBAGENT 9** |
| Injection payload stays data | GATE 5/6 | `cd backend; .venv\Scripts\python.exe -m pytest -q tests/test_ckb_benchmark.py -k injection` | **CAN RUN NOW** (fixture-level) |
| Rollback after failed publish | GATE 4/7 | `pytest -q tests/test_ckb_wiki.py -k rollback` | **AFTER SUBAGENT 9** |
| Idempotent rebuild/publish | GATE 4 | `pytest -q tests/test_ckb_pipeline.py tests/test_ckb_wiki.py -k idempotent` | **AFTER SUBAGENT 8/9** |
| Benchmark A/B/C skeleton | GATE 6 | `cd backend; .venv\Scripts\python.exe -m pytest -q tests/test_ckb_benchmark.py` | **CAN RUN NOW** |
| Security/ops static review | GATE 5/7 | `rg -n "case_knowledge|CKB|ACTIVE" app/main.py app/config.py app/services/draft_service.py` | **CAN RUN NOW** |
| Existing product path unaffected | GATE 3/7 | `cd backend; .venv\Scripts\python.exe -m pytest -q` (full, when env ready) or targeted non-CKB smoke | **NOT RUN** (not executed in this audit) |

## 9. Команды (копируемые)

### CAN RUN NOW (локально, без сети/моделей)

```powershell
# CKB storage + benchmark skeleton (существующие)
cd D:\courtdraft-ai-t1079\backend
.\.venv\Scripts\python.exe -m pytest -q tests/test_ckb_storage.py tests/test_ckb_benchmark.py

# CKB benchmark CLI smoke (валидация/usage)
cd D:\courtdraft-ai-t1079
python scripts/ckb_benchmark.py --help

# Static no-wiring / default-OFF sanity (ожидаемо: нет production wiring)
rg -n "case_knowledge|CKB|CASE_KNOWLEDGE" backend/app/main.py backend/app/config.py backend/app/services/draft_service.py backend/app/rag

# Optional existing offline smoke (не CKB, регрессия окружения)
cd D:\courtdraft-ai-t1079
backend\.venv\Scripts\python.exe scripts\verification_benchmark.py
```

### AFTER SUBAGENT 8/9/10 (когда код появится)

```powershell
cd D:\courtdraft-ai-t1079\backend
.\.venv\Scripts\python.exe -m pytest -q tests/test_ckb_storage.py tests/test_ckb_pipeline.py tests/test_ckb_pipeline_gaps.py tests/test_ckb_wiki.py tests/test_ckb_benchmark.py
.\.venv\Scripts\python.exe -m pytest -q tests/test_ckb_adapter.py  # after SUBAGENT 10
.\.venv\Scripts\ruff.exe check app tests
.\.venv\Scripts\mypy.exe app
```

### BLOCKED / OWNER-GATED (не запускать как acceptance без решений)

```text
- Любой запуск с shared/LAN exposure, non-single-user доступом или внешним ingress.
- Любой benchmark claim A/B/C без frozen manifest + owner-approved gold/adjudication (D-012).
- Любой режим ACTIVE / wiring в DraftService/RAG / auto-publish unresolved facts.
- Любой запуск с реальной PII вне локального защищённого контура.
```

## 10. Артефакты приёмки (минимальный пакет)

Для каждого gate запускать и складывать в `artifacts/ckb/gateN/` (локально, не коммитить PII/сырые документы):
- `pytest-<suite>.txt` — stdout/stderr прогона.
- `summary.json` — дата, git SHA (если есть), команда, exit code, counts pass/fail/skip.
- `static-rg.txt` — результаты grep-проверок wiring/flags.
- `manifest.json` / `benchmark-*.json` — для GATE 6, только с ID/хэшами/метаданными, без PII.
- `negative-cases.md` — список проверенных негативных сценариев и фактический результат.
- `decision-log.md` — какие owner decisions ещё блокируют PASS.

## 11. Риски

| Риск | Влияние | Как ловим |
|---|---|---|
| P0 закрыты только в design, не в code | ложный GATE 3 PASS | требовать pytest + кодовые артефакты по каждому P0 |
| `reverify_artifacts.py` перезаписывает artifacts in-place | потеря baseline при оценке | использовать копии/новый out-dir; не запускать на единственном raw baseline |
| Нет frozen manifest/gold owner (D-012) | benchmark числа недостоверны | маркировать `NOT EVIDENCE`, не публиковать claims |
| Cross-case leak через query/render | критичная утечка данных | negative tests на ID substitution + deny-by-default |
| Injection в документе влияет на вывод/логику | некорректный/опасный вывод | fixtures с injection payload; assert data-only handling |
| Двойной CURRENT / crash mid-publish | повреждённое состояние wiki | crash-point tests, unique constraint, reconciliation |
| Auto-merge/auto-truth без owner policy | юридически опасный вывод | P0-G negative tests; default UNDETERMINED |
| Сравнение с v15 как с равным benchmark | неверное управленческое решение | явный запрет в отчёте; разные denominators/metrics |

## 12. Пробелы (текущее состояние)

1. **CKB domain/pipeline/wiki код не подтверждён как реализованный** в полном объёме: есть storage tests + benchmark skeleton/tests, но pipeline/wiki/adapter acceptance зависит от SUBAGENT 8/9/10.
2. **Spec §16–17/§21** в виде буквально пронумерованных разделов в читаемом файле не найдены (`spec_v2.md` отсутствует; `FULL_PROGRAM.md`/`PLAN_ICEMAN_TZ_100.md` не содержат маркеров §16/§17/§21/GATE 3-7). План опирается на CKB GATE2 decision + architecture/data contract + audits.
3. **Нет frozen benchmark manifest/gold adjudication** для реального A/B/C (D-012). Скелет есть, доказательных метрик нет.
4. **Нет CKB API surface в текущем дереве** (по static audit) — значит API/query acceptance сейчас не исполнимо.
5. **Нет подтверждённого CI job** для CKB gate suite (только локальные команды).
6. **Нет evidence по PII-safe logging** для CKB runtime (кода CKB services/routes недостаточно для аудита).
7. **Security negative tests** для CKB endpoint/path traversal/authz отсутствуют до появления endpoints.

## 13. UNKNOWN / BLOCKED OWNER DECISIONS

- **UNKNOWN:** точный текст «spec §16–17/§21», на который ссылается задача (файл/раздел не найден в репозитории). Использованы ближайшие канонические CKB-документы.
- **UNKNOWN:** фактическая готовность SUBAGENT 8/9/10 артефактов к моменту запуска (в дереве есть тестовые файлы, но не проверялось исполнение полного CKB pipeline/wiki/adapter).
- **UNKNOWN:** утверждённый gold/adjudication owner и протокол разметки (D-012) — без этого A/B/C не дают credibility claim.
- **BLOCKED D-003/D-005/D-006/D-007/D-008/D-010:** auto-merge/identity thresholds/truth taxonomy/conflict resolution/supersession/review workflow. До решений разрешены только conservative defaults.
- **BLOCKED D-009:** user-visible missing-evidence wording.
- **BLOCKED D-011/D-013/D-014:** любой shared/LAN/production-like shadow exposure и non-single-user доступ.
- **BLOCKED D-015:** Markdown as source of truth / auto-publish unresolved facts (запрещено).
- **BLOCKED:** публикация на production (всегда ручное действие человека).

## 14. Критерий выхода из плана в execution report

Execution report можно выпускать только после фактического прогона команд из §9 с приложенными артефактами из §10. До этого все строки статуса остаются `NOT RUN`/`BLOCKED`/`PARTIAL`, но не `PASS`.
