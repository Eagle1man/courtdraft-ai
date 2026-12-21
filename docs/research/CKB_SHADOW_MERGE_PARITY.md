# CKB merge: паритет `C_builtin` vs `C_shadow`

**Статус:** research note, только чтение кода. `synthetic; real_metrics_claimed=false`.  
**Дата разбора:** 2026-12-07.

Сравниваем две реализации детерминированного merge:

- **C_builtin** — `DeterministicMergeProvider.merge` в `scripts/ckb_benchmark.py` (класс `DeterministicMergeProvider`, строки 154-254; валидация `validate_candidate`, строки 466-498; ключ дедупа `_candidate_dedupe_key`, строки 386-392).
- **C_shadow** — `merge_shadow_candidates` в `backend/app/services/ckb/shadow_merge.py` (ключ `_key`, строки 72-80; merge, строки 83-173).
- Мост в бенчмарке: `ShadowMergeProvider` (`scripts/ckb_benchmark.py`, строки 275-369) конвертирует `EvidenceCandidate -> ShadowCandidate`, сначала вызывает builtin-валидацию (`validate_candidate`, строки 306-310), затем `module.merge_shadow_candidates` (строки 325-331). Поэтому через harness часть builtin-ограничений применяется до shadow-merge; ниже сравниваются сами реализации.

Тесты shadow: `backend/tests/test_ckb_shadow_merge.py` (покрывают пустой вход, rag-only, дедуп по одному span, разный span при одинаковом quote, fallback по quote+doc, cross-case, отсутствие span/doc+quote, пустой quote, отрицательный score, детерминизм порядка, `production_eligible=False`).

## Таблица различий

| Тема | C_builtin (`scripts/ckb_benchmark.py`) | C_shadow (`backend/app/services/ckb/shadow_merge.py`) | Минимальный расходящийся вход |
|---|---|---|---|
| Отрицательный score (fail-open/fail-closed) | **Fail-open по знаку.** Проверяет только числовой тип: `isinstance(candidate.score, (int, float))`, иначе ошибка (стр. 490-491). Отрицательное значение принимается и участвует в сортировке/выборе. | **Fail-closed.** `if candidate.score < 0: raise ShadowMergeError("candidate score must be non-negative")` (стр. 108-109). | `rag=[{case_id:"c1", source:"rag", quote:"q", score:-1.0, source_span_id:"s1", document_id:"d1"}]`. Builtin: принимает (score=-1.0). Shadow: `ShadowMergeError`. |
| Одинаковый span, разные quote | **Не дедуплицирует.** Ключ дедупа включает нормализованный quote: `(case_id, document_id, source_span_id, _norm_quote(quote))` (стр. 386-392). Разный quote => разный ключ => оба кандидата остаются. | **Дедуплицирует по span.** Если `source_span_id` непустой, ключ = `("span", source_span_id.strip())` (стр. 72-74), quote в ключ не входит. Остаётся одна запись, score=max, quote/document_id берутся из первой записи (стр. 119-128). | `rag=[span=s1, doc=d1, quote="A", score=0.4], ckb=[span=s1, doc=d1, quote="B", score=0.9]`. Builtin: 2 кандидата (разные ключи из-за quote). Shadow: 1 кандидат, `source=rag+ckb`, `quote="A"` (первый), `score=0.9`. |
| Одинаковый span, разные `document_id` (теряется ли `document_id`) | **Не дедуплицирует, `document_id` не теряется.** `document_id` входит в ключ дедупа (стр. 388). Разный doc => разный ключ => обе записи сохраняются со своими `document_id`. | **Дедуплицирует, `document_id` второй записи теряется.** Ключ только по span (стр. 73-74). В bucket пишутся поля первого кандидата (`document_id` первого, стр. 121); второй только поднимает score и дополняет metadata через `setdefault` (стр. 129-134). | `rag=[span=s1, doc=docA, quote="q", score=0.4], ckb=[span=s1, doc=docB, quote="q", score=0.9]`. Builtin: 2 записи (docA и docB). Shadow: 1 запись, `document_id="docA"`, `score=0.9`, источники `ckb,rag`. |
| Одинаковый span, разные `page`/`evidence_id` (metadata) | **Metadata берётся у «победителя», не объединяется.** Победитель выбирается по большему score, при равенстве — по лексикографически меньшему tuple `(source, document_id, source_span_id, quote)` (стр. 193-210). В итог копируется `candidate.metadata` победителя + `merged_sources`/`merge_policy` (стр. 226-229). Metadata проигравшего теряется. | **Metadata объединяется fail-safe без перезаписи.** База — первый кандидат (стр. 125). Для второго: `bucket["metadata"].setdefault(meta_key, meta_value)` (стр. 132-133) — добавляются только отсутствующие ключи, существующие не перезаписываются. При этом quote/doc/span остаются от первого, даже если второй «лучше» по score. | `rag=[span=s1, score=0.4, metadata={page:1, evidence_id:"e1"}], ckb=[span=s1, score=0.9, metadata={page:2, evidence_id:"e2", assertion_id:"a1"}]`. Builtin: победитель ckb (score выше) => metadata содержит `page:2,evidence_id:"e2",assertion_id:"a1"`, но не `page:1` как отдельное значение от rag. Shadow: база rag => `page:1,evidence_id:"e1"` сохранены, добавится `assertion_id:"a1"`, но `page`/`evidence_id` от ckb потеряны (setdefault не перезапишет). |
| Сортировка результата | `(-score, document_id, source_span_id, _norm_quote(quote), source)` (стр. 232-240). Порядок: score desc, затем `document_id`, затем `source_span_id`, затем нормализованный quote, затем source. | `(-item.score, item.source_span_id or "", item.document_id or "", _quote_hash(item.quote))` (стр. 159-166). Порядок: score desc, затем `source_span_id`, затем `document_id`, затем **hash** нормализованного quote; source в tie-break отсутствует; `None` -> `""`. | `rag=[span="b", doc="a", quote="q", score=0.5], ckb=[span="a", doc="z", quote="q", score=0.5]` (разные span, не дедуп). Builtin: сначала doc="a"/span="b"? (сортирует по document_id раньше span) => `[b,a]` по span. Shadow: сортирует по source_span_id раньше document_id => `[a,b]` по span. |
| Слияние остальных полей | Берёт поля «победителя» (score max, затем лексикографический tie-break) (стр. 193-210): `quote`, `document_id`, `source_span_id`, `version_id`, `question_id`, `metadata` победителя. `source` итоговый: `"merged"` если >1 источника, иначе единственный source (стр. 214). Добавляет `merged_sources`, `merge_policy` в metadata (стр. 226-229). `latency_ms` = сумма (стр. 241, 372-375). | Берёт поля первого увиденного кандидата (стр. 119-128): `quote`, `document_id`, `source_span_id`, `metadata` (база). Score = max (стр. 129). Metadata дополняется `setdefault` (стр. 132-133). `source`: `"rag+ckb"`/`"rag"`/`"ckb"` (стр. 139-145). `sources` — tuple отсортированных уникальных источников. `version_id`/`question_id`/latency отсутствуют в модели. `production_eligible=False` на результате (стр. 60, 167-173), не в metadata кандидата. |
| Дедупликация: по чему именно | По 4-полю: `(case_id, document_id, source_span_id, _norm_quote(quote))` (стр. 386-392). Все 4 должны совпасть. Требует непустые `document_id` и `source_span_id` (валидация стр. 484-487). | Двухуровневый ключ (стр. 72-80): (1) если есть непустой `source_span_id` -> `("span", span)` (doc/quote/case не учитываются); (2) иначе fallback `("quote", document_id, sha256(normalized_quote))` — требует непустой `document_id` и непустой quote. Иначе `ShadowMergeError`. `case_id` в ключ не входит (cross-case отсекается раньше, стр. 104-105). |
| Пустой вход | `merge()` требует `case`, `rag_result`, `ckb_result` (не Optional по смыслу; `run_case` передаёт оба для mode C, стр. 839-844). Пустые `candidates` допустимы => пустой merged list (стр. 181-254). На уровне `run_benchmark` режим C без rag/ckb provider — ошибка (стр. 839-840). | Пустые `rag`/`ckb` допустимы (`()` по умолчанию, стр. 86-87) => пустой результат, `duplicates_removed=0`, `production_eligible=False` (тест `test_empty_inputs_return_empty_result`). Но `case_id` обязателен и непустой (стр. 94-96). |
| Некорректная запись | `validate_candidate` (стр. 466-498): cross-case -> ошибка; cross-question (если `question_id` у кандидата непустой и не совпал) -> ошибка; пустой `document_id` -> ошибка; пустой `source_span_id` -> ошибка; пустой/не-строка quote -> ошибка; score не numeric -> ошибка; `source` не в `{rag, ckb, merged}` -> ошибка. Доп. проверка на уровне raw-парсинга: отсутствие обязательных полей/плохой тип (стр. 528-546). Отрицательный score **не** ошибка. | (стр. 104-114): cross-case -> ошибка; пустой quote -> ошибка; score < 0 -> ошибка; ключ не строится (нет span и нет doc+quote) -> ошибка; source не в `{rag, ckb}` -> ошибка. Нет проверки `question_id`, нет требования непустого `document_id`/`source_span_id` как такового (допускается None), нет проверки типа score (только сравнение `< 0`), нет проверки допустимости source `"merged"`. |

## Дополнительные наблюдения (влияют на совместимость)

- **Контракт входа/выхода разный.** Builtin работает с `ProviderResult`/`EvidenceCandidate` (обёртка case/question/latency/provider/raw, стр. 75-94, 59-72). Shadow — с `ShadowCandidate`/`ShadowMergeResult` (стр. 29-61) и не несёт `question_id`, `version_id`, `latency_ms`, `provider_name`.
- **Семантика source.** Builtin допускает входной `source` из `{rag, ckb, merged}` (стр. 492-495) и на выходе ставит `"merged"` при множестве источников. Shadow допускает только вход `rag|ckb` (стр. 113-114) и на выходе ставит `"rag+ckb"`.
- **Победитель при конфликте.** Builtin выбирает запись-победителя по score, затем по лексикографическому tuple (стр. 193-210) — это определяет quote/doc/span/version_id/metadata. Shadow фиксирует «первую» запись как базу и только поднимает score + дозаполняет metadata (стр. 119-134). При одинаковом span и разных payload это даёт разные итоговые поля.
- **`production_eligible`.** Shadow явно помечает результат `production_eligible=False` (стр. 60, 173) и в docstring фиксирует non-production назначение (стр. 1-13). Builtin сам этого флага не несёт; мост `ShadowMergeProvider` проставляет `production_eligible=False` в metadata кандидата и raw (стр. 350, 366) — но это обёртка, не сам builtin merge.
- **Проверка question_id.** Builtin проверяет совпадение `question_id` на уровне result и кандидата (стр. 175-180, 476-483, 848-854). Shadow про `question_id` не знает.

## Вердикт по совместимости

**Не эквивалентны по контракту и не дают побитово/семантически одинаковый результат на общем пространстве входов.**

Совпадение есть только на «счастливом» подмножестве: одинаковый `case_id`, кандидаты только `rag|ckb`, `score >= 0`, непустые `source_span_id/document_id/quote`, один и тот же span несёт одинаковый payload (или payload не важен), и порядок tie-break не задевается. На этом подмножестве обе реализации дедуплицируют один span в один результат и сохраняют оба источника.

Критичные несовместимости для продукта:
1. **Дедуп-ключ по span расходится** (builtin учитывает quote+doc+span; shadow — только span). Это меняет число кандидатов и может либо потерять различие, либо оставить дубликат span.
2. **Потеря payload при коллизии span.** Shadow теряет `document_id`/quote/конфликтующие metadata второго кандидата; builtin теряет metadata проигравшего, но выбирает победителя по score/tie-break. Ни один вариант не является «полным» merge.
3. **Отрицательный score:** builtin пропустит, shadow отклонит (разный режим fail-closed).
4. **Сортировка различается** (doc/span порядок, quote hash vs normalized quote, наличие source tie-break) — влияет на детерминизм top-N.
5. **Разные модели данных/полей** (`rag+ckb` vs `merged`, нет version_id/question_id/latency в shadow).

## Какая реализация безопаснее для продукта

**Для продукта безопаснее `C_shadow` как guard-rail (fail-closed) — но только как shadow/non-production путь, а не как замена.**

Почему:
- Явно fail-closed на отрицательном score, cross-case, пустом quote, невалидном source/ключе (`shadow_merge.py`, стр. 94-114). Builtin пропускает отрицательный score и допускает более широкий набор source.
- Явно маркирует результат `production_eligible=False` (стр. 60, 173) и по docstring ограничен shadow/benchmark/manual-preview (стр. 1-13).
- Дедуп по span-id предотвращает повтор одного и того же source span в выдаче — это ближе к требованию «одинаковый span не дублируется» для evidence.

Но `C_shadow` **не безопаснее** в части сохранности данных при коллизии: он молча сохраняет quote/document_id первого кандидата и не перезаписывает конфликтующие metadata (стр. 121-134). Для продуктового evidence это риск потери provenance/страницы/evidence_id. Также сортировка по hash quote (стр. 164) хуже для объяснимости/аудита, чем нормализованный quote.

**Итог:** для production-решений ни одна реализация не готова без фиксации контракта. Безопасная позиция — оставить shadow-merge только как `production_eligible=False` путь, а перед любым продуктовым использованием зафиксировать паритет и правила разрешения коллизий (особенно span+разный doc/quote/metadata).

## Тесты, нужные для фиксации паритета (список, без реализации)

1. **Negative score parity:** одинаковый вход с `score=-1.0` -> зафиксировать ожидаемое поведение (fail-closed в обеих реализациях или явная нормализация) + одинаковый тип ошибки/маппинг в `ShadowMergeProvider`.
2. **Same span, different quote:** rag/ckb с одним `source_span_id`, разным `quote` -> зафиксировать: дедуп или нет; какой quote сохраняется; сохраняется ли исходный quote обоих в metadata/audit.
3. **Same span, different document_id:** один span, разные `document_id` -> зафиксировать: дедуп или конфликт; запрещён ли silent loss `document_id`; какой `document_id` в результате.
4. **Same span, different metadata (page/evidence_id/version):** конфликтующие metadata при одном span -> зафиксировать стратегию (winner-by-score, merge-with-conflict-log, или fail-closed на конфликте критичных полей).
5. **Same span, score tie:** равный score, разные payload -> зафиксировать единый tie-break (и что именно считается «победителем» для quote/doc/metadata).
6. **Sort parity:** набор с tie по score и различиями в `source_span_id/document_id/quote` -> одинаковый порядок в builtin и shadow (включая порядок doc vs span и использование normalized quote, не hash).
7. **Source label parity:** множественные источники -> единое имя (`merged` vs `rag+ckb`) на уровне контракта/маппинга; вход `"merged"` как кандидат — разрешён или запрещён.
8. **Invalid record parity matrix:** пустой `source_span_id`, пустой `document_id`, пустой quote, отрицательный score, нечисловой score, неизвестный source, cross-case, cross-question -> одинаковая классификация accept/reject.
9. **Question/version propagation:** кандидат с `question_id`/`version_id` -> зафиксировать, проверяются/сохраняются ли поля (builtin проверяет/несёт, shadow теряет).
10. **Empty input parity:** пустые rag+ckb, отсутствие case_id, отсутствие одного из результатов в wrapper -> единое fail-closed поведение.
11. **Bridge parity (`ShadowMergeProvider`):** те же кейсы через `scripts/ckb_benchmark.py --merge-provider shadow` vs `builtin` -> убедиться, что обёртка не меняет семантику незаметно (особенно pre-validation и маппинг source/metadata).
12. **No-production guard:** результат shadow-пути всегда `production_eligible=False` и не попадает в production evaluator/pipeline (регрессионный контрактный тест на метаданные/флаг).

## Ограничения note

- Реальные метрики не считались; note основан только на статическом чтении кода.
- Код не менялся, тесты не запускались (машина под нагрузкой по условию задачи).
- Маркер: `synthetic; real_metrics_claimed=false`.