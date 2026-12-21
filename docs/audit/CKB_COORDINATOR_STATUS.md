# CKB — текущий статус координатора

Дата: 2026-12-06  
Baseline: `docs/audit/CKB_BASELINE.md`  
План: `docs/audit/CKB_WORKPLAN.md`  
Исторический synthesis: `docs/audit/CKB_AUDIT_SYNTHESIS.md`

## 0. Текущие gate-статусы

| Gate | Статус | Документ |
|---|---|---|
| GATE 0 | PASS | `CKB_BASELINE.md` |
| GATE 1 | PASS | `CKB_AUDIT_SYNTHESIS.md` |
| GATE 2 | PASS (design, с условиями) | `docs/architecture/CKB_GATE2_DECISION.md` |
| GATE 3 | CONDITIONAL PASS для BUILD_ONLY, без exposure | `docs/testing/CKB_GATE3_DECISION.md` |
| GATE 4 | CONDITIONAL PASS для BUILD_ONLY; exposure BLOCKED | `docs/testing/CKB_GATE4_DECISION.md` |
| GATE 5–7 | BLOCKED | D-011/D-013/D-014; security/ops |

Текущий статус: CKB реализован в изолированном BUILD_ONLY-контуре. Router не
смонтирован, production Draft/RAG/API/evaluator не изменены. Endpoints, shadow,
manual preview, shared/LAN и `ACTIVE` запрещены.

## 1. Историческая волна A (read-only аудит)

Все 20 read-only треков завершены. Таблица ниже — исторический срез аудита,
а не текущее состояние кода.

### Получены

| Трек | Отчёт | Ключевой вклад |
|---|---|---|
| 0 | `CKB_REPOSITORY_RECONNAISSANCE.md` | два ingestion-пути; EvidencePack из `CaseDocument.text`, не из traceable spans; in-process jobs |
| 1 | `CKB_PROVENANCE_AUDIT.md` | CRITICAL: эвристические offsets с fallback; нет persisted-контракта quote→version→offsets; нет OCR bbox/version lineage |
| 3 | `CKB_FACT_EVENT_CONFLICT_AUDIT.md` | смешанная единица анализа; negation/correction/supersession не first-class; fallback event identity расходится с v1 |
| 2 | `CKB_RETRIEVAL_EVIDENCEPACK_AUDIT.md` | `/api/search` не пробрасывает case/document filters; BM25 для `case_documents` фактически не подключён; EvidencePack rule-based из всех документов; retrieval-метрик нет |
| 2b | `CKB_MARKDOWN_SEARCH_FEASIBILITY.md` | Markdown-only замена RAG = NO; case Wiki/snapshot в коде отсутствует; допустим только derived read-only индекс/adapter после GATE 2 |
| 4 | `CKB_SECURITY_AUDIT.md` | case isolation фактически не применяется; auth по умолчанию off; audit не case-scoped; XLSX/PPTX/EML не поддержаны; injection — warning, не enforcement |
| 4b | `CKB_LOCAL_MODEL_CAPABILITY.md` | локально реально доступны `mock`/`ollama`; `openai` внешний и по умолчанию заблокирован; Ollama JSON-schema с fallback на `json`; usage/latency есть, cost для Ollama нет |
| 3c | `CKB_LEGAL_CORPUS_SEPARATION.md` | нормы/практика/факты разделены в хранении, но смешиваются в текстовых контекстах; два парсера ссылок; metadata-only и full-text snapshot сосуществуют |
| 3b | `CKB_LEGAL_RISK_DECISIONS.md` | decision register D1–D8: assertion vs position vs fact vs inference, event identity, confidence≠truth, conflict context, supersession, missing-evidence wording, human review |
| 0b | `CKB_STORAGE_AUDIT.md` | ORM переносим SQLite↔Postgres, но нет DB-гарантии одного активного build на case; `replace/delete+insert` ломает историю; CKB manifest/version/assertion/wiki таблиц нет |
| 4e | `CKB_PERFORMANCE_BUDGET_AUDIT.md` | latency/tokens есть точечно; нет единого per-run ledger, stage-timer, CPU/RAM/GPU sampler и общих CKB-бюджетов; нужен machine-readable `budget_exhausted` |
| 5 | `CKB_EVALUATION_AUDIT.md` | нет CKB gold/split/adjudication и A/B/C runner; нельзя напрямую сравнивать с v15 |
| 5b | `CKB_TEST_GAP_AUDIT.md` | CKB-тестов/флагов/режимов нет; соседнее покрытие сильное, но по §16 большинство пунктов — GAP; нужны P0 контрактные тесты |
| 5c | `CKB_BENCHMARK_HARNESS_AUDIT.md` | локальные/offline harness есть; v15 — отдельный GPU-контур; CKB A/B/C runner отсутствует; raw baseline перезаписывается `reverify_artifacts.py` |
| 9c | `CKB_WIKI_RENDERING_AUDIT.md` | готового Wiki renderer/publisher/CURRENT нет; DOCX export не является MD/HTML-safe; `POST /api/documents/render` обходит export gate; timestamps ломают детерминизм |
| 0c | `CKB_API_CLI_AUDIT.md` | CKB-флагов нет; API собирается через `create_app`; есть RBAC/rate-limit/job-pattern; рекомендованы case-scoped endpoints, flag-guard и отдельный CKB job status contract |
| 4c | `CKB_PROMPT_INJECTION_TEST_PLAN.md` | 14 классов атак, 18 PII-free fixtures, data-only границы и PASS/FAIL; текущие guard'ы warning-only, regex-детекторы расходятся, URL-scheme sanitizer отсутствует |
| 4d | `CKB_OPERATIONS_AUDIT.md` | нет backup/restore и runbook для CKB; нет log rotation; compose ссылается на отсутствующие Dockerfile; удаление кейса не чистит Qdrant/derived artifacts |
| 9b | `CKB_AGENT_OUTPUT_CONTRACT_AUDIT.md` | есть `DraftAnswer`, parser/repair, prompt v1 и validation; citation checks частично без fact/evidence maps; нет единого CKB task envelope и лимитов размера |

### Ожидаются

`5d` corpus inventory.

## 2. Исторические блокеры (superseded)

Эти сигналы были сняты в GATE 1 и использованы для GATE 2. Часть из них уже
закрыта в коде; актуальный статус — `docs/testing/CKB_GATE3_DECISION.md`.

1. **Provenance нельзя считать доказанным** без исправления offset-контракта,
   canonical text hash/version и exact quote reconstruction.
2. **Case isolation и auth** требуют отдельного security-решения до любого
   CKB endpoint/query, иначе возможна утечка между делами.
3. **Единица анализа** (chunk / fact mention / assertion / event) не
   зафиксирована; probabilistic event linking пока запрещён без risk owner.
4. **Supersession/negation/correction** не first-class; data contract должен
   ввести их явно, не удаляя историю.
5. **EvidencePack** сейчас строится из текста документов, а не из
   верифицированных spans; CKB adapter должен возвращать candidate, а не
   подменять production.
6. **Нет CKB gold set и A/B/C harness**; benchmark нельзя объявлять до
   появления spans-based gold и одинакового frozen набора.
7. **Markdown не может быть источником истины**: DB + manifest, Markdown —
   материализация; вопрос replacement RAG решается только после GATE 2.

## 3. Исторические ограничения до GATE 1 (superseded)

Эти ограничения действовали до GATE 1; сейчас применяются ограничения из
`CKB_GATE3_DECISION.md` и `CKB_GATE4_PLAN.md`.

## 4. Следующее действие

GATE 4 conditional PASS для BUILD_ONLY зафиксирован. Exposure, SHADOW,
MANUAL_PREVIEW, shared/LAN и `ACTIVE` остаются BLOCKED до D-011/D-013/D-014.
