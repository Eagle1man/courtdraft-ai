# CKB — дополнительный путь к RAG (не замена)

Дата: 2026-12-06  
Статус: design + shadow-merge реализован; production wiring отсутствует.  
Основание: `docs/audit/CKB_MARKDOWN_SEARCH_FEASIBILITY.md`,
`docs/evaluation/CKB_EVALUATION_AUDIT.md`,
`docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md`,
`docs/testing/CKB_GATE4_DECISION.md`.

## 1. Решение

RAG остаётся baseline. CKB/Markdown Wiki добавляется как **второй
candidate-provider** в shadow-режиме:

```text
RAG (existing) ----------------------+
                                     v
CKB published snapshot -> CKB query -> merge -> candidate AB
                                     ^
Markdown Wiki -----------------------+
(derived view, navigation only)
```

Запрещено:

- заменять production RAG/DraftService/EvidencePack;
- считать Markdown источником истины;
- использовать Markdown-цитату без `source_span_id`;
- включать `ACTIVE`;
- публиковать endpoints без D-011.

## 2. Где путь может помочь

- cross-document synthesis: assertions/events/parties уже сведены по делу;
- conflict/supersession preservation: конфликты и open questions не теряются;
- provenance: каждая запись ссылается на DB/source span;
- stable case context: snapshot/version/hash;
- manual preview и объяснимость;
- routing: Wiki — обзор дела, RAG — точная цитата.

## 3. Реализовано

- `backend/app/services/ckb/shadow_merge.py`:
  - pure deterministic merge `ShadowCandidate` из RAG и CKB;
  - fail-closed по missing case_id/span/quote/case/question, cross-case/cross-question, invalid score;
  - dedup по `source_span_id`; legacy fallback `document_id + normalized quote` только при `strict=False` (deprecated, ручной shadow-preview), harness/benchmark — `strict=True` без fallback;
  - merge spans и сохранение конфликтов по источникам;
  - конфликт `version_id` на одном span фиксируется явно (`metadata_conflicts`/`merge_conflicts=["version_id"]`), provenance не теряется;
  - мультиисточниковый label = `merged`; `sources` сохраняется как provenance;
  - ошибки несут layer-neutral `code` (bridge/harness маппит его без потери семантики);
  - `production_eligible=False`.
- `backend/tests/test_ckb_shadow_merge.py` — 10 тестов.
- `scripts/ckb_benchmark.py`: `ShadowMergeProvider` — мост mode C к
  `shadow_merge` (единая реализация merge, без дублирования политики);
  включается флагом `--merge-provider shadow`.
- `backend/tests/test_ckb_benchmark_shadow_merge.py` — 4 теста моста.
- Ранее реализованы: `EvidencePackShadowAdapter`, `CkbQueryService`,
  `wiki_materializer`, benchmark skeleton A/B/C.

## 4. Режимы

| Mode | Поведение |
|---|---|
| `OFF` | CKB не выполняется. |
| `BUILD_ONLY` | Wiki строится, в ответы не попадает. |
| `SHADOW` | RAG работает как раньше; CKB candidate сравнивается. |
| `MANUAL_PREVIEW` | Wiki/предпросмотр только для человека. |
| `ACTIVE` | Запрещён в этой задаче. |

## 5. Benchmark A/B/C

- A: existing RAG;
- B: CKB-only candidate;
- C: RAG+CKB deterministic merge.

Метрики: source span precision/recall, citation validity, conflict
preservation, gap detection, coverage, latency, JSON/refusal behavior.
Без gold/adjudication — только smoke, не claims.

## 6. Ограничения

- D-011: endpoints/CLI/jobs authz не подключены; router не монтирован.
- D-012: нет real gold/adjudication.
- D-013: ops/backup/retention/reconciliation runbook.
- D-014: shared/LAN запрещён.
- Markdown search index не реализован; поиск идёт по published DB
  projection, Markdown используется как derived view.
- Merge не разрешает конфликты и не выбирает «истину».

## 7. Следующие шаги

1. Прогнать harness mode C с `--merge-provider shadow` на synthetic gold.
2. Сравнить A/B/C на frozen manifest; сохранить raw/normalized.
3. Проверить structured output и citation behavior.
4. Только после D-012 — обсуждать usefulness claims.
5. Production wiring не делать.
