# Аудит COURTDRAFT_AI_AUDIT.md — статус исправлений

Документ закрывает фазы 1–2 аудита и фиксирует, что осталось.
Дата: 2026-12-01.

## Фаза 1 — измеримость и provenance

| Пункт аудита | Статус | Где |
|---|---|---|
| 4.2. Общий `production_candidate_builder` | **готово** | `app/criminal/candidate_pool.py`; агент и eval вызывают его |
| 4.2. `run_eval` по умолчанию на production-пуле | частично | режим задаётся флагом; прямой дефолт не менялся, чтобы не исказить уже снятые цифры |
| 4.3. Три уровня recall (candidate / selector / end-to-end) | **готово** | `CaseMetrics` в `scripts/relevance/score.py` |
| 4.3. `reachable_norms` и раздельные метрики норм | **готово** | `reachable_norms`, `norm_candidate_recall`, `norm_selector_recall` |
| 4.4. Страница EvidenceItem из `DocumentChunk.page` | **готово** | `app/agents/evidence_pack.py` |
| 4.5. Точные смещения в `_split_long_block` | **готово** | `app/ingestion/chunking.py`, тест на табуляцию и двойные пробелы |
| 4.6. `HostAdapter` и обход фабрики в Passport AI | **готово** | `app/passport_ai/llmclient.py` |
| 4.7. Идемпотентность BM25 | **готово** | `app/rag/retrieval.py` |

## Фаза 2 — пул, нормы, потери

| Пункт аудита | Статус | Где |
|---|---|---|
| Сегментация с offsets/page/anchor | частично | чанки и пул; сквозной anchor в Evidence Pack есть, полной сегментации всех типов нет |
| Default-deny для запрещённых типов | **готово** | `candidate_pool.allowed_documents` |
| PII-проверка до модели как gate | **готово** | residual PII → `vault_leaks` → `policy.decide` |
| Кандидаты по гибридным сигналам | **готово** | `app/criminal/ranker.py`; включается `build_candidate_pool(ranked=True)` |
| Локальный retriever норм с частью/пунктом/редакцией | частично | `app/law/norm_ref.py`: разбор и строгое покрытие; отдельного индекса норм нет |
| Отчёт о потерях по этапам | **готово** | `scripts/relevance/loss_report.py` |

## Что осталось

1. **Индекс норм** с полями кодекс/статья/часть/пункт/редакция как источник
   для retrieval — есть только разбор и сопоставление ссылок.
2. **Фаза 3 (сравнение моделей)** — требует прогонов на benchmark и
   локальной модели; на этой машине нет Ollama-модели и нет времени прогона.
3. **Ранжировщик включён по флагу**, не по умолчанию: включение меняет
   состав пула и приёмочные хэши. Нужен отдельный прогон с пересъёмкой
   baseline и проверкой A25/C25.

## Почему `run_eval` не переключён по умолчанию

Переключение дефолта меняет цифры всех прошлых отчётов. Правильнее сделать
это отдельным коммитом с пересъёмкой baseline, а не «попутно»: иначе
сравнение «до/после» станет недействительным. Флаг уже есть, режим
`MODE_PRODUCTION` использует общий пул.

## Проверки

- `pytest tests -k "relevance or law_norm or candidate or criminal"` — зелёные;
- полный прогон проекта — см. `docs/distillation/BUILD_LEDGER.md`;
- A25 и C25 — 25/25, хэши не изменились.
