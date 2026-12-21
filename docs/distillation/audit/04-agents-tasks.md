# Агенты и существующие задачи

## Уголовный контур

- **Оркестратор/агент**: `backend/app/criminal/agent.py`.
  - Точка входа: `run_analysis(...)` (async, ~L1034-1068) создаёт `AnalysisResult` и вызывает `result.run(...)`.
  - Порядок шагов жёстко задан кодом, не моделью: `MAX_STEPS=6`, `SGR_MAX_STEPS` из `criminal.sgr`; шаги записываются `_step(...)`/`make_step(...)` и валидируются `validate_sequence(...)` (L491-496).
  - Шаги (`StepName` из `backend/app/criminal/sgr.py`): `INVENTORY` (vault.inventory), `TIMELINE` (skills.build_timeline, timeline_contradictions), `ADMISSIBILITY` (admissibility_check, parse_billing_documents, billing_gaps), `TERMS_AND_NORMS` (limitation_check, presumption_check, norms_check, alibi_windows, parse_detention_moments, detention_check), `MASK` (vault.mask), `CLOUD_OPTIONAL` (policy.decide, llm.generate, evidence.check_quote). Контракты/allowed_tools/order: `CONTRACTS`, `ORDER`, `make_step`, `validate_sequence` в `backend/app/criminal/sgr.py`.
  - Вызов модели: только в `CLOUD_OPTIONAL` после `policy.decide(...)`; при `select` режиме (`CriminalClaimMode.SELECT`, `settings.criminal_claim_mode`) строятся выдержки `build_excerpts(...)`, рендер `render(...)`, схема `EXCERPT_SCHEMA`, промпт `EXCERPT_SYSTEM`; иначе `free` режим с `_CLAIM_SCHEMA` и `_SYSTEM`. Модель вызывается через `LLMProvider.generate(_claim_request(...))` (L417-441, L742-761). Прямых вызовов Ollama/httpx в агенте нет — через абстракцию `LLMProvider`.
  - Кандидаты/выбор/гейт:
    - `select`: `_run_selection_pipeline(...)` (L892-990) делает best-of-N (`criminal_claim_best_of`, temp `criminal_claim_best_of_temperature`), выбирает лучший по `_attempt_score` (валидность, accepted, -rejected, total_items), затем ремонт (`criminal_claim_repair_attempts`, ограничен 0..5) через `_repair_instruction(...)` и повторный `_selection_attempt(...)`.
    - Разбор/оценка: `_evaluate_selection(...)` (L764-805) использует `resolve_selection_detailed(...)` из `criminal.excerpts`; gate — `_gate_claims(...)` (L610-700) проверяет: документ существует, quote дословно/нормализованно совпадает (`match_quote`), thesis — дословная подстрока quote, токены/числа/даты/нормы не выходят за quote, нет residual PII, unmask без неизвестных токенов, восстановленная цитата есть в raw source. Принятые пункты становятся `VerifiedClaim` с `verification="EXACT_SOURCE_EXCERPT"`.
    - `free`: `_verify_cloud_claims(...)` (L718-739) — parse + gate, но при любых problems возвращает пустой accepted (all-or-nothing, C25).
  - Частичная приёмка: принятые пункты сохраняются, отклонённые фиксируются как `CLOUD_QUOTE_GATE_PARTIAL`/`CLOUD_QUOTE_GATE_FAILED`; проблемы в `AnalysisResult._unmask_problems` (L449-467).
  - Схемы ответов: `_CLAIM_SCHEMA` (items[].thesis/document_id/quote, maxItems 8, L65-85); `EXCERPT_SCHEMA` импортируется из `criminal.excerpts` (L20-28).
  - Ограничения/безопасность: внешняя отправка только после MASK; payload только из `_external_documents(...)` (фильтр типов/label/content markers, L499-536); `policy.decide(...)`; vault mask/unmask; `MAX_STEPS`/`SGR_MAX_STEPS` guard; финальная проверка источников `_check_internal_sources(...)` (L993-1019).
  - Формат результата: `AnalysisResult.to_dict()` (L223-237) — case_id, blocked, cloud_used/decision, steps, gaps, timeline, findings, cloud_claims, prompt_version.
  - Связанные модули (существование подтверждено glob): `backend/app/criminal/skills.py`, `excerpts.py`, `policy.py`, `vault.py`, `quote_match.py`, `sgr.py`. Внутренности skills/excerpts/policy/vault/quote_match в этом аудите **не раскрыты подробно**.

## Гражданский контур

- **SGR-контракт**: `backend/app/civil/sgr.py`.
  - Шаги `StepName`: `RESEARCH`, `VERIFY_MATERIALS`, `SYNTHESIZE`, `GENERATE`, `REVIEW`, `HARNESS_CAPABILITIES` (опциональный префикс допускается). `MAX_STEPS=6`, `CONTRACTS`, `ORDER`, `make_step`, `validate_sequence`.
- **PageIndex-поиск**: `backend/app/civil/pageindex.py`.
  - `documents_from_pack(pack)` строит `Document` из `pack.documents`/`pack.items`; `search_civil(query, pack, top_k=5)` вызывает `app.pageindex.search.search_sync(...)`, без эмбеддингов/внешних вызовов.
- **Реальный гражданский pipeline** находится не в `app/civil`, а в `backend/app/agents/pipeline.py`.
  - `PipelineResult` dataclass; `run_pipeline(pack, template, provider=None, settings=None, trace_context=None)` (async).
  - Стадии: RESEARCH (graphrag.from_pack, pageindex.search), VERIFY_MATERIALS, SYNTHESIZE (agents.generate_draft, graphrag.context_for, форсирует `graphrag_enabled=True`), GENERATE (verification.verify_draft), REVIEW, опционально HARNESS_CAPABILITIES (harness.run_capabilities) при `settings.model_harness_enabled`.
  - SGR валидируется `validate_sequence`; при проблемах RuntimeError.
  - Harness интеграция fail-safe через `_run_harness_capabilities` из `app.harnesses.integration`.
- **В `app/civil` отдельного агента/LLM-оркестратора нет** (только `__init__.py`, `sgr.py`, `pageindex.py`). Генерация/верификация делегируется `app.agents.*`, `app.graphrag`, `app.verification`.

## Паспорт дела

- **Назначение**: извлечение/сборка паспортных фактов из документов дела, с quote/value gate, reconcile, валидацией и подтверждением человеком. Реализация в `backend/app/passport_ai/`.
- **Модели**: `backend/app/passport_ai/models.py`.
  - `FactStatus`: SUPPORTED/DERIVED/AMBIGUOUS/CONFLICT/NOT_FOUND/NEEDS_REVIEW/UNSUPPORTED.
  - `Stage`: new/intake/read/classify/facts/reconcile/draft/validated/confirmed.
  - `Locator`, `Fragment`, `DocIntake`, `DocClass`, `FactCandidate` (role, value_raw/value_norm, quote, locator, party, doc_type, status, confidence, model, note, source_fact_ids), `Conflict`, `FieldDraft` (pointer, user_action confirmed/edited/rejected), `ValidationFinding`.
- **Оркестрация**: `backend/app/passport_ai/service.py`, класс `PassportService`.
  - `run(...)` (async): intake файлов/существующих docs + fragments_by_doc; дедуп по sha256; пропуск уже существующего паспортного JSON как source; классификация `classify.classify_doc`; извлечение фактов `extract.extract_facts_llm` + `extract.extract_facts_det`; reconcile `reconcile.reconcile`, `reconcile.arithmetic_checks`; сборка `assembler.assemble`; валидация `assembler.validate_draft`; сохраняет intake/classes/facts/conflicts/draft/fields/validation/state в `storage_root/<case_id>/passport_ai/*.json`.
  - `status/analysis/update_field/confirm/mark_confirmed`. Подтверждение не пишет паспорт напрямую — `confirm` возвращает draft, роутер должен сохранить через существующий репозиторий (по docstring). Ручная правка поля: confirmed/edited/rejected, пересборка derived/gaps/validation.
- **Извлечение**: `backend/app/passport_ai/extract.py`.
  - LLM JSON extraction: `EXTRACT_SYSTEM`, `build_user_prompt`, `extract_facts_llm(...)` — роль из whitelist, дословная quote, quote_gate + value_quote_gate; неподтверждённые сохраняются как UNSUPPORTED, не отбрасываются молча.
  - Детерминированный добор: `extract_facts_det(...)` — суммы/даты/реквизиты/нормы/стороны/платёжные поручения по regex/строкам, с `model="regex"`.
  - Нормализация/парсинг: `norm`, `parse_money`, `parse_date`, `quote_gate`, `value_quote_gate`.
- **Сборка/валидация**: `backend/app/passport_ai/assembler.py`.
  - Pointer-based сборка по `field_map.json` (контракт не захардкожен в коде); `coerce`, derived fields (`copy/decline/add/subtract/inclusive_days`), claims/events/documents generation, gaps.
  - `validate_draft(...)` вызывает внешний валидатор из `field_map.validator` (module:function) + внутренние проверки required/type/format.
- **Прочие файлы**: `classify.py`, `reconcile.py`, `reader.py`, `validators.py`, `llmclient.py` — есть в дереве, детально **НЕ ПРОВЕРЕНО**.

## Оркестратор и HITL

- **Граф оркестратора (M4)**: `backend/app/orchestrator/graph.py`.
  - Узлы: `plan -> retrieve -> analyze -> draft -> verify -> fix/final/abstain/failed`. `build_orchestrator_graph(deps)` строит LangGraph StateGraph; терминальные узлы без бюджет-guard обёртки, остальные через `_guarded`.
  - Зависимости инжектируются `OrchestratorDeps` (pack_fn, template_fn, preflight_fn, retrieve_fn, draft_fn, verify_fn, trace, budget, analyze_fn, last_tokens, last_verification). Никаких БД/модели внутри узлов.
  - `plan`: грузит EvidencePack, preflight, `assert_can_generate(report)` (Answer Contract останавливает до генерации).
  - `retrieve`: query из первых 6 items pack, `SearchFilters(effective_on=filing_date)`, пишет injection warnings в trace.
  - `analyze`: `analyze_fn` или `deterministic_analysis(...)`.
  - `draft`: вызывает `draft_fn`, учитывает токены.
  - `verify`: `verify_fn`, блокирующие CRITICAL/HIGH; non-fixable issues (`CLAIM_AMOUNT_UNPARSED`, `LAW_NOT_FOUND`, `PRACTICE_NOT_FOUND`) не уходят в repair loop; fix rounds ограничены `budget.max_fix_rounds`.
  - `final`: filter_citations, guard_input strip, trace finalize.
  - `OrchestratorService.run(case_id, actor)` вызывает compiled graph.
- **Состояние/бюджет**: `backend/app/orchestrator/state.py`.
  - `AgentStage`, `AgentRole`, `RunStatus`, `STAGE_ORDER`, `AgentBudget(max_steps=24, max_tokens=24000, max_fix_rounds=2, deadline_sec=300)`, `RunState` TypedDict, `new_run_state`.
- **HITL граф**: `backend/app/hitl/graph.py`.
  - Тонкий LangGraph: `prepare -> generate`, `interrupt_before=["generate"]`, `MemorySaver` checkpointer. Генерация не выполняется без явного approve.
  - `HitlService`: `start`, `status`, `approve`, `reject`, `_resume`; thread_id = run_id. Ошибки генерации наружу как `generation_failed:<Type>`, без текста исключения.
  - HITL — точка человеческого подтверждения перед созданием проекта судебного акта.
- **Прочие orchestrator файлы**: `supervisor.py`, `tools.py`, `trace.py`, `service.py` — есть, детально **НЕ ПРОВЕРЕНО**.

## Harnesses

- **Назначение**: model-specific capability harness/runtime вокруг детерминированных capability-проверок, с provenance/trace/state/registry/budgets. Не Task Registry для дистилляции в смысле ТЗ CDTP.
- **Контракты**: `backend/app/harnesses/contracts.py`.
  - `CapabilityHarness` Protocol: `capability_id`, `version`, `describe()`, `validate_input(payload)`, `execute(payload, state, model, tools) -> CapabilityResult`.
  - `CapabilityInput` (case_id, payload, as_of, options), `CapabilityResult` (status ok/partial/insufficient_evidence/conflict/failed, data, evidence_refs, warnings, uncertainties, model/profile/harness/capability identity, state_updates, metrics, trace).
  - `EvidenceRef` с traceability (document_id + page/span + quote_hash/quote), валидация provenance и legal citation statuses; UNVERIFIED_LEGAL_STATUSES.
- **Registry**: `backend/app/harnesses/registry.py`.
  - `HarnessProfile` с точной идентичностью (model_id, revision, adapter_id), статусами ACTIVE/SERVER_ONLY/REQUIRES_ADAPTER/DRAFT/DISABLED, бюджетами/флагами. `HarnessRegistry` freeze/register/find_exact/snapshot_hash. `builtin_profiles()` включает qwen35_4b, vikhr7b_base, vikhr7b_lora, qwen3_14b, qwen38_27b — все draft/server_only/requires_adapter, не runnable по умолчанию.
  - Можно рассматривать как реестр **исполняемых capability-профилей**, но не как Task Registry учебных задач дистилляции: нет task_type/schemas/gold labels/generation configs/teacher prompts.
- **Runtime**: `backend/app/harnesses/runtime.py`.
  - `HarnessRuntime.execute(...)` маршрутизирует по profile, проверяет adapter identity, валидирует input, выполняет capability, валидирует provenance, пишет trace, применяет state patch транзакционно через `StateStore`; failure не коммитит evidence как факт.
- **State**: `backend/app/harnesses/state.py`.
  - `CaseRuntimeState` (manifest/parties/fact_atoms/events/money_ledger/legal_citations/evidence_index/contradictions/coverage_matrix/unresolved_questions/section_drafts/audit_findings/provenance_errors/model_execution_trace/capability_results), версионирование, idempotency, InMemory/JsonFile stores.
- **Integration**: `backend/app/harnesses/integration.py`.
  - `run_harness_capabilities(...)` — offline/fail-safe запуск детерминированных capabilities C01-C07,C09,C10,C11,C12 при `model_harness_enabled`; trace_context optional; результаты валидируются и сводятся в summary.
- **Pipeline**: `backend/app/harnesses/pipeline.py`.
  - `HarnessPipeline.run(...)` агрегирует capabilities, legal linter, court practice, template check, verification signals, support check, deadlines, hard safety gates (G1-G6). Итог PASS/NEEDS_REVIEW/FAIL. Fail-safe по стадиям.
- **Capabilities**: в `backend/app/harnesses/capabilities/` есть c01-c12 (inventory, retrieval, fact_extraction, entity_resolution, chronology, contradiction, money_ledger, local_law_snapshot, evidence_sufficiency, section_composition, final_audit, court_practice). Детальная семантика каждой capability **НЕ ПРОВЕРЕНО**.
- **Evolution/prompt/budgets/adapters/evaluation/run_manifest/structured_output/support_check/input_guard**: файлы есть, но содержимое **НЕ ПРОВЕРЕНО** (кроме ссылок из pipeline/runtime/registry).

## Gold и разметка

- **Схема/валидация**: `backend/app/gold/schema.py`.
  - Рубрика критериев K1-K4 (факты, цитаты, полнота, правовые утверждения без опоры), `derive_statuses(...)` — статусы производны от счётчиков ошибок; блокирующие ошибки учитываются в accepted_without_edits.
  - `Annotation` dataclass, `read_annotations(...)` валидирует CSV/колонки/типы/согласованность счётчиков и declared statuses; `read_cases(...)`/`validate_case_inclusion(...)` для листа дел; `write_template(...)`.
  - Поля разметки: case_id, doc_id, doc_type, annotator_id, err_f1-f3, citations_checked/false/scope, missing_required/optional, unsupported_claims, blocking_total, comment, K1-K4, accepted_without_edits (+ disagreement_type/arbiter_note в gold).
- **Рубрика**: `backend/app/gold/rubric.py` — замороженный текст RUBRIC_TEXT v2, sha256, thresholds kappa_min 0.60, ac1_min 0.70, paradox_kappa_max 0.40.
- **Метрики**: `backend/app/gold/metrics.py`.
  - `evaluate_predictions(predictions, gold, ...)` считает accepted rate, fact errors mean/median/stdev/min/max, false citation rate (Wilson CI), accuracy по K1-K4 + macro, worst docs, by doc type. Требует совпадения наборов doc_id.
- **Согласие**: `backend/app/gold/agreement.py`.
  - Po, Cohen’s kappa, Gwet’s AC1, prevalence, bootstrap CI, paradox detection; `agreement_report(...)`, markdown/report helpers.
- **Вывод**: gold-контур ориентирован на оценку качества документов/ответов по рубрике, а не на SFT/distillation dataset registry. Разметка human-centric CSV, без task_type Teacher/Student, без source grounding spans для автообучения.

## Скрипты генерации и оценки

- **Генерация синтетики/кейсов**:
  - `backend/scripts/gen_criminal_corpus.py` — генератор синтетического уголовного дела: масштабируемый план документов, специальные ловушки/дефекты (amount conflict, no counsel, signature, no attesting witnesses, detention over 48h, billing gap, empty, duplicate, injection, unsupported amount), пишет CORPUS.md, documents/*.txt, expected.json, manifest.jsonl, README.md. Детерминированный seed.
  - `backend/scripts/build_criminal_eval_cases.py` — режет большой синтетический корпус на N кейсов для `eval_criminal_pipeline`; проверяет prod-путь (vault mask, _external_documents, build_excerpts, policy guards), распределяет якоря/контекст/карантин, переносит expected_codes/facts по doc_index.
  - `backend/scripts/build_sft_dataset.py` — собирает JSONL SFT-пары из корпуса (`rag/laws.jsonl`, `rag/practice.jsonl`): instruction/input/output/provenance, ответы — дословные выдержки из источника; без выдумывания.
  - `backend/scripts/build_corpus_rag.py`, `build_law_index.py`, `build_criminal_eval_cases.py` — есть; corpus/law/build детали **НЕ ПРОВЕРЕНО** кроме имен/расположения.
- **Оценка/бенчмарки**:
  - `backend/scripts/eval_criminal_pipeline.py` — стенд P0+P1 уголовного пайплайна: прогоняет `run_analysis` целиком, fake или Ollama provider, меряет accepted/rejected/problems, repair calls/repaired, best-of winner, pass rate, duration, expected code/fact hits; использует RecordingProvider и повторную оценку через `_evaluate_selection/_attempt_score`.
  - `backend/scripts/eval_sanity.py` — честная проверка retrieval по смыслу (парафразы, не дословные запросы), печатает реальный провайдер/резерв; BM25+vector retriever на in-memory Qdrant.
  - `backend/scripts/eval_retrieval.py`, `eval_rerank.py`, `eval_prompt_variants.py`, `eval_law_index.py`, `eval_local_models.py`, `eval_cloud_quality.py` — существуют; назначение **НЕ ПРОВЕРЕНО** детально.
- **Экспорт/обучающие данные**:
  - `backend/scripts/export_learning_data.py` — выгрузка дел/текстов/проектов/отзывов для разбора, manifest.jsonl по делу, группировка по student_code; по умолчанию только synthetic, personal требует `--allow-personal`. Это экспорт для анализа, не distillation dataset registry.
  - `backend/scripts/export_handoff.py` — есть, **НЕ ПРОВЕРЕНО**.
- **Упомянутый `cd_synth.py`**: **НЕТ** в `backend/scripts/` (проверено листингом каталога и grep). Ближайшие по генерации синтетики: `gen_criminal_corpus.py`, `build_criminal_eval_cases.py`, `demo.py`, `make_demo_case.py`.

## Какие задачи уже пригодны для дистилляции

- **Частично пригодны как прототипы task types (с доработкой под Data Factory/TZ 4-5,15)**:
  - `criminal.agent` select-mode claim/excerpt selection: есть структурированный input (masked excerpts), schema-constrained output, quote-gate, repair/best-of traces, provenance (document_id/quote). Можно превратить в задачи типа `FACT_EXTRACTION`/`QUOTE_SELECTION` с детерминированным валидатором. Риск: текущий формат привязан к внутреннему EXCERPT_SCHEMA/VerifiedClaim, не к dataset registry CDTP.
  - `passport_ai.extract` (LLM+deterministic): задача извлечения паспортных фактов с role whitelist, quote/value gates, locator. Пригодно как основа `FACT_EXTRACTION`/`CASE_PASSPORT_FIELD_EXTRACTION` при экспорте в единый task schema.
  - `passport_ai.classify/reconcile/assembler` (детерминированные/гибридные): пригодны как валидаторы/сборщики, не как teacher-generation task сами по себе.
  - `eval_criminal_pipeline` метрики/кейс-формат: можно переиспользовать как offline eval harness для уголовных quote-selection задач.
  - `gold` rubric/metrics/agreement: пригодны как human-eval/rubric слой, но формат разметки нужно маппить в CDTP evaluation/error registry.
- **Пригодны как источники данных/negative examples, не как готовая distillation pipeline**:
  - `gen_criminal_corpus.py` + `expected.json` дефекты — хороший генератор синтетических кейсов и негативных/edge cases (пустой, дубликат, injection, unsupported amount, conflicts, missing counsel/signature/billing gaps/detention). Нужна конвертация в Task Generation Engine формат.
  - `build_sft_dataset.py` — уже делает простой SFT JSONL из корпуса, но только дословные copy-pairs (laws/practice), без teacher orchestration, schema validation, dedup/leakage/versioning/quality workflow.
- **Не готовы как CDTP task registry**:
  - `harnesses.registry`/`runtime`/`contracts` — это runtime capability execution, не registry учебных задач. Переиспользование возможно только концептуально (profile/version/trace/idempotency), но схемы и цель другие.
  - `orchestrator`/`hitl` — продуктовые графы выполнения, не генерация обучающих задач.

## Риски

- **Смешение продуктового контура и будущего CDTP**: существующие агенты завязаны на EvidencePack/Vault/LawRegistry/DraftService/DB; прямое переиспользование без слоя адаптации создаст утечки доменной логики.
- **Неэквивалентность форматов**: criminal claims/excerpts, passport facts, gold annotations, SFT pairs — разные схемы; без единого Task schema/validation будет несовместимый датасет.
- **Provenance/PII риск**: уголовный контур уже имеет mask/policy/quote-gate, но экспорт учебных данных из реальных дел опасен; `export_learning_data.py` подтверждает наличие персональных материалов в БД.
- **Оценка не равна обучению**: gold метрики (K1-K4) и eval_criminal_pipeline измеряют продуктовое качество, но не покрывают CDTP acceptance criteria (schema validity, source grounding format, leakage, cost, model registry lifecycle).
- **Отсутствие CDTP-контуров**: Teacher Orchestrator, Data Factory, Dataset Registry, Training Engine, Model Registry, distillation API/CLI/UI — в коде не обнаружены как отдельный модуль `app.distillation`/аналог (проверено grep по distillation/teacher/student/sft_dataset; прямых совпадений в backend py, кроме build_sft_dataset/export_learning_data комментариев/имён, не найдено). Это требует отдельной реализации по ТЗ.
- **Harness profiles draft/blocked**: builtin harness profiles не ACTIVE/runnable; опираться на них как на готовый runtime для обучения нельзя.
- **`cd_synth.py` отсутствует**: ссылка в запросе не соответствует текущему дереву; нужно уточнить ожидаемый файл/роль.

## НЕ ПРОВЕРЕНО

- Детальная реализация `backend/app/criminal/skills.py`, `excerpts.py`, `policy.py`, `vault.py`, `quote_match.py`.
- Детальная реализация `backend/app/passport_ai/classify.py`, `reconcile.py`, `reader.py`, `validators.py`, `llmclient.py`.
- Детальная реализация `backend/app/orchestrator/supervisor.py`, `tools.py`, `trace.py`, `service.py`.
- Детальная реализация `backend/app/harnesses/capabilities/c01-c12`, `evaluation.py`, `run_manifest.py`, `prompt_registry.py`, `structured_output.py`, `support_check.py`, `input_guard.py`, `budgets.py`, `router.py`, `adapters/*`, `evolution/*`.
- Назначение/логика скриптов: `build_corpus_rag.py`, `build_law_index.py`, `eval_retrieval.py`, `eval_rerank.py`, `eval_prompt_variants.py`, `eval_law_index.py`, `eval_local_models.py`, `eval_cloud_quality.py`, `export_handoff.py`, `extract_*.py`, `import_*.py`, `compare_*.py` и прочих eval/build scripts, кроме прочитанных выше.
- Наличие/отсутствие отдельного модуля distillation вне `backend/app` и `backend/scripts` (проверялся только целевой поиск/просмотр ключевых каталогов).
- Реальные API endpoints/UI/CLI для distillation в runtime (не обнаружены при инспекции, но полный роутинг FastAPI не просматривался).
- Содержимое ТЗ после прочитанных фрагментов: разделы 4,5,15 просмотрены частично по доступным кускам; полный текст файла ТЗ не перечитан целиком.