# CKB merge: варианты решений по 4 открытым вопросам после D7

**Дата:** 2026-12-08  
**Статус:** решения по 4 вопросам приняты и реализованы в рабочем дереве (non-production CKB shadow/benchmark контур); CKB в production не включён, legacy-ветка не удалена. См. раздел «Принятые решения (2026-12-09)».  
**Основание:** D7 закрыт коммитом `3d045b5` («CKB merge parity: builtin, shadow и bridge сведены к общему контракту»): parity builtin/shadow/bridge, 12 тестов T1-T12 в `backend/tests/test_ckb_merge_parity.py`.  
**Связанные документы:** `docs/testing/CKB_HARNESS_REMEDIATION_PLAN.md` (разделы 4.1-4.2), `docs/research/CKB_SHADOW_MERGE_PARITY.md`, `docs/testing/CKB_GATE4_DECISION.md`, `docs/architecture/CKB_ADDITIONAL_RETRIEVAL_PATH.md`.

## Принятые решения (2026-12-09)

Решения зафиксированы и отражены в коде/тестах рабочего дерева (без production-wiring и без удаления legacy-контракта).

| # | Вопрос | Решение | Где зафиксировано |
|---|---|---|---|
| 1 | Legacy fallback `document_id + quote` при отсутствии `source_span_id` | **1A (deprecate -> strict):** `strict=False` оставлен как устаревающий legacy-контракт только для ручного shadow-preview; фактическое использование fallback выдаёт `DeprecationWarning`; harness/benchmark использует `strict=True`, где fallback запрещён. | `backend/app/services/ckb/shadow_merge.py`, `backend/tests/test_ckb_shadow_merge.py`, `backend/tests/test_ckb_merge_parity.py` |
| 2 | Формат ошибок (`ShadowMergeError` vs `BenchmarkError`) | **2A:** layer-local классы сохранены, но введён нейтральный семантический код `code` (`missing_source_span_id`, `cross_case`, `cross_question`, `missing_provenance`, `invalid_score` и др.); parity/bridge проверяют код, а не только текст/класс. | `backend/app/services/ckb/shadow_merge.py`, `scripts/ckb_benchmark.py`, `backend/tests/test_ckb_merge_parity.py` |
| 3 | Конфликт `version_id` на одном span | **Явная запись конфликта (не silent, не открытый вопрос):** при расхождении `version_id` фиксируется `metadata_conflicts`/`merge_conflicts=["version_id"]`, provenance не теряется; отдельный fail-closed только для cross-case/cross-question/некорректного payload. | `backend/app/services/ckb/shadow_merge.py`, `backend/tests/test_ckb_merge_parity.py`, `backend/tests/test_ckb_shadow_merge.py` |
| 4 | Source label `rag+ckb` vs `merged` | **4B:** канонический мультиисточниковый label = `merged` (в shadow и harness/bridge); составной label `rag+ckb` не используется. `sources` сохраняется как provenance. | `backend/app/services/ckb/shadow_merge.py`, `scripts/ckb_benchmark.py`, `backend/tests/test_ckb_merge_parity.py`, `backend/tests/test_ckb_benchmark_shadow_merge.py` |

Проверка: `python -m pytest tests/test_ckb_shadow_merge.py tests/test_ckb_merge_parity.py tests/test_ckb_benchmark_shadow_merge.py tests/test_ckb_benchmark.py tests/test_ckb_offline.py tests/test_docs_encoding.py -q` (зелёный, см. отчёт проверки).


## 0. Общие факты и инварианты

Легенда ссылок (далее в тексте — короткое имя файла):

- `shadow_merge.py` = `backend/app/services/ckb/shadow_merge.py`
- `ckb_benchmark.py` = `scripts/ckb_benchmark.py`
- `parity` = `backend/tests/test_ckb_merge_parity.py`
- `shadow_tests` = `backend/tests/test_ckb_shadow_merge.py`
- `bridge_tests` = `backend/tests/test_ckb_benchmark_shadow_merge.py`
- `bench_tests` = `backend/tests/test_ckb_benchmark.py`

Участники merge-контракта:

1. **Builtin:** `DeterministicMergeProvider.merge` — `ckb_benchmark.py:213-351`.
2. **Shadow:** `merge_shadow_candidates` — `shadow_merge.py:130-323`.
3. **Bridge:** `ShadowMergeProvider.merge` — `ckb_benchmark.py:384-479`; конвертирует `EvidenceCandidate` в `ShadowCandidate` (`ckb_benchmark.py:404-425`), вызывает shadow в strict-режиме (`ckb_benchmark.py:428-435`, `strict=True` на строке 432), маппит `ShadowMergeError` в `BenchmarkError` (`ckb_benchmark.py:436-437`) и `rag+ckb` в `merged` (`ckb_benchmark.py:441-442`).

Общий инвариант, который не должен измениться ни одним решением:

- Shadow-результат всегда `production_eligible=False` (`shadow_merge.py:86`, docstring `shadow_merge.py:15`); bridge и builtin проставляют `production_eligible: False` в metadata/raw (`ckb_benchmark.py:321`, `349`, `457`, `476`); регрессия закреплена T12 (`parity:445-476`).
- Parity-пакет T1–T12 (`parity:244-476`) сравнивает builtin, `merge_shadow_candidates(strict=True)` и bridge на одном входе; для ошибок требуется одинаковый reason-token, но классы ошибок сознательно layer-local (`parity:227-241`).
- Production wiring CKB отсутствует; это non-production shadow/benchmark контур (`docs/testing/CKB_GATE4_DECISION.md:12-30`).

---

## 1. Судьба legacy fallback в `shadow_merge`

### 1.1 Суть и почему возник

D7 ввёл strict harness-контракт, но функция сохранила второй, «legacy» контракт с fallback-ключом `document_id + normalized quote` для кандидатов без `source_span_id`. Вопрос: оставлять ли два контракта навсегда или legacy нужно объявить deprecated и удалить.

### 1.2 Фактическое текущее поведение

- Параметр `strict` по умолчанию `False`: `shadow_merge.py:136`.
- Два контракта описаны в docstring модуля: `shadow_merge.py:17-22`, и функции: `shadow_merge.py:143-144`.
- `_key`:
  - `strict=True`: требуется непустой `source_span_id`, ключ `("span", case_id, span)`: `shadow_merge.py:114-118`;
  - `strict=False` и есть span: тот же span-ключ со strip: `shadow_merge.py:119-120`;
  - `strict=False` без span: fallback `("quote", case_id, document_id, sha256(normalized_quote))` при непустых `document_id` и quote: `shadow_merge.py:121-124`;
  - иначе `ShadowMergeError`: `shadow_merge.py:125-127`.
- В strict-режиме дополнительно обязательны `question_id` (`shadow_merge.py:152-153`) и `document_id` (`shadow_merge.py:195-196`).
- Bridge всегда вызывает strict: `ckb_benchmark.py:431-432`. Других вызовов `merge_shadow_candidates` в репозитории нет: кроме bridge (`ckb_benchmark.py:428`) его вызывают только `parity` (`parity:142-148`, `402`, `412`) и `shadow_tests`.
- Legacy fallback закреплён тестом `test_quote_fallback_key_merges_identical_document_quote` (`shadow_tests:79-96`); отсутствие span и doc+quote — тестом `shadow_tests:111-114`.
- Legacy-контракт задокументирован как реализованная возможность в `docs/architecture/CKB_ADDITIONAL_RETRIEVAL_PATH.md:46`, при этом тот же документ запрещает использовать Markdown-цитату без `source_span_id` (`docs/architecture/CKB_ADDITIONAL_RETRIEVAL_PATH.md:28`).

### 1.3 Варианты

#### 1A. Deprecate legacy: предупреждение сейчас, смена default и удаление fallback позже

- **Плюсы:** один поддерживаемый контракт в перспективе; strict-путь уже покрыт parity; fallback перестаёт быть неявным.
- **Минусы:** на время депрекации остаются две ветки и предупреждения; удаление — отдельный breaking change.
- **Обратная совместимость:** полная на этапе предупреждения; ломается на этапе смены default/удаления для внешних вызовов без `strict`.
- **Parity:** не меняется — bridge уже strict (`ckb_benchmark.py:432`), parity вызывает strict (`parity:142-148`).
- **Production guard:** не меняется (`shadow_merge.py:86`; T12 `parity:445-476`).
- **Объём правок/тестов:** мало кода (default/docstring/предупреждение), затронут весь `shadow_tests` при смене default, обновление документации.

#### 1B. Оставить два явных контракта (status quo, возможно с переименованием)

- **Плюсы:** ничего не ломается; ручной shadow-preview без span сохраняется; обратная совместимость максимальная.
- **Минусы:** два поведения в одной функции навсегда; legacy не участвует в parity и проверяется только `shadow_tests`; риск дрейфа и случайного неявного fallback.
- **Обратная совместимость:** полная.
- **Parity:** не меняется; legacy остаётся вне parity-контракта.
- **Production guard:** не меняется.
- **Объём правок/тестов:** нулевой, если не добавлять тесты на явность выбора.

#### 1C. Единственный strict-контракт сразу: удалить `strict` и fallback

- **Плюсы:** самая простая и безопасная модель; нет неявного fallback; код `_key` и проверки упрощаются.
- **Минусы:** немедленный breaking change; если ручной preview span-less кандидатов нужен продукту, возможность теряется.
- **Обратная совместимость:** ломается для всех вызовов без `strict=True` (внешние потребители неизвестны).
- **Parity:** не меняется по смыслу, но тесты, передающие `strict=True`, придётся поправить под новую сигнатуру.
- **Production guard:** не меняется.
- **Объём правок/тестов:** средний: `shadow_merge.py:112-127`, `136`, `152-153`, `161-168`, `170-172`, `195-196`; `ckb_benchmark.py:432`; `parity:9-10`, `142-148`, `402`, `412`; все 10 тестов `shadow_tests`; документация.

### 1.4 Что сломается и какие файлы/тесты менять

| Вариант | Что сломается | Файлы/тесты (только перечень) |
|---|---|---|
| 1A (предупреждение) | Функционально ничего; появятся warnings | `shadow_merge.py` (default/docstring), `shadow_tests` (warning-ассерты), `docs/architecture/CKB_ADDITIONAL_RETRIEVAL_PATH.md` |
| 1A (смена default) | Вызовы без `question_id` и fallback-тест | `shadow_merge.py:136`, `shadow_tests:16-36`, `40`, `48`, `55`, `70`, `94`, `108`, `114`, `119`, `124`, `131`, `144`, `shadow_tests:79-96`, документация |
| 1B | Ничего | Опционально `shadow_tests` (новые тесты явности), документация |
| 1C | Все вызовы без strict и тесты strict-сигнатуры | `shadow_merge.py:112-127,136,152-153,161-168,170-172,195-196`; `ckb_benchmark.py:432`; `parity:9-10,142-148,402,412`; `shadow_tests` (все 10); `docs/architecture/CKB_ADDITIONAL_RETRIEVAL_PATH.md:46` |

### 1.5 Рекомендация

**1A (deprecate legacy)**, если ручной preview span-less кандидатов не является продуктовой необходимостью. Аргументы: в репозитории нет ни одного вызова legacy-пути вне тестов; bridge и parity уже работают только в strict; архитектурный документ запрещает цитату без `source_span_id` (`docs/architecture/CKB_ADDITIONAL_RETRIEVAL_PATH.md:28`). Это частично продуктовое решение: если preview без span нужен человеку, выбирать **1B**; технически безопаснее **1A**.

### 1.6 Критерий проверки реализации

- Вызов по умолчанию (без явного legacy-флага) отклоняет кандидата без `source_span_id`.
- В репозитории нет вызовов legacy без явного `strict=False` (или эквивалентного явного флага).
- Fallback-тест либо удалён, либо явно помечен как legacy и вызывает `strict=False`.
- T1–T12 остаются зелёными, T12 по-прежнему не видит `production_eligible=True`.

---

## 2. Иерархия ошибок: layer-local `ShadowMergeError` vs общий базовый класс

### 2.1 Суть и почему возник

Merge живёт в двух развязанных слоях: backend-модуль и standalone benchmark-скрипт. У каждого слоя свой класс ошибки, bridge их маппит. Вопрос: является ли это осознанным контрактом или временной развилкой, которую надо свести к общему базовому классу.

### 2.2 Фактическое текущее поведение

- Backend: `class ShadowMergeError(ValueError)` — `shadow_merge.py:46-47`.
- Harness: `class BenchmarkError(ValueError)` — `ckb_benchmark.py:71-72`.
- Bridge ловит `module.ShadowMergeError` и поднимает `BenchmarkError(str(exc)) from exc` — `ckb_benchmark.py:436-437`.
- Parity это фиксирует явно: docstring — «Exception classes are layer-local by design… The bridge must map ShadowMergeError to BenchmarkError» (`parity:12-16`); `_reject` проверяет `BenchmarkError`/`ShadowMergeError`/`BenchmarkError` (`parity:237-241`).
- Развязка слоёв: benchmark-скрипт не импортирует backend в начале (`ckb_benchmark.py:1-28`), а добавляет `backend` в `sys.path` только лениво внутри `_load_shadow_merge_module` (`ckb_benchmark.py:354-369`). Backend-модуль импортирует только stdlib (`shadow_merge.py:25-29`).
- Отчёт harness записывает имя класса ошибки в `error_type` (`ckb_benchmark.py:1843-1851`).

### 2.3 Варианты

#### 2A. Оставить layer-local классы + явный маппинг bridge (status quo)

- **Плюсы:** нет общей зависимости; standalone-режим benchmark не требует backend; каждый слой владеет своей ошибкой; маппинг уже проверен parity.
- **Минусы:** два класса с одинаковой сигнатурой; кросс-слойный catch возможен только по `ValueError`; имя класса в отчёте зависит от пути.
- **Обратная совместимость:** полная.
- **Parity:** сохраняется, маппинг закреплён `parity:237-241`.
- **Production guard:** не затрагивается.
- **Объём правок/тестов:** нулевой.

#### 2B. Общий базовый класс в общем модуле

- **Плюсы:** один класс для catch в обоих слоях; единая идентичность ошибки; проще будущим потребителям.
- **Минусы:** нужен общий модуль и общий import path. Если базовый класс в backend, benchmark обязан импортировать backend даже в builtin-режиме (сейчас backend-path появляется только на `ckb_benchmark.py:365-366`). Если в scripts, backend начинает зависеть от скрипта. Если в новом нейтральном пакете, оба слоя должны получить его на `sys.path`/в установке.
- **Обратная совместимость:** MRO меняется, но `ValueError` можно сохранить; ломается изоляция импортов.
- **Parity:** можно ужесточить до одного общего класса.
- **Production guard:** не затрагивается.
- **Объём правок/тестов:** высокий: новый модуль, импорты в двух слоях, настройка пути, тесты импортной изоляции, `parity:227-241`.

#### 2C. Без общего класса: общий семантический код ошибки (атрибут `code`/`reason`)

- **Плюсы:** нет общей зависимости; кросс-слойная семантика проверяема по коду; bridge может сохранять код при маппинге.
- **Минусы:** две иерархии остаются; контракт держится соглашением, а не типами; больше кода, чем 2A.
- **Обратная совместимость:** аддитивная.
- **Parity:** можно проверять одинаковый `code` на всех трёх путях.
- **Production guard:** не затрагивается.
- **Объём правок/тестов:** средний: `shadow_merge.py:46`, `ckb_benchmark.py:71`, `436-437`, `parity:227-241`.

### 2.4 Что сломается и какие файлы/тесты менять

| Вариант | Что сломается | Файлы/тесты (только перечень) |
|---|---|---|
| 2A | Ничего | Ничего |
| 2B | Изоляция импортов или слоёв; MRO-ожидания | `shadow_merge.py:46`, `ckb_benchmark.py:71` и путь импорта `354-369`/`1-28`, новый общий модуль, `parity:227-241`, тесты импортной изоляции, конфигурация пакетов |
| 2C | Тесты, ожидающие только классы без кодов | `shadow_merge.py:46`, `ckb_benchmark.py:71,436-437`, `parity:227-241` |

### 2.5 Рекомендация

**2A (оставить как есть).** Это техническое решение, не продуктовое: единственная кросс-слойная граница уже инкапсулирована bridge, а оба класса наследуют `ValueError` (`shadow_merge.py:46-47`, `ckb_benchmark.py:71-72`), поэтому общий catch уже возможен. Общий базовый класс (2B) покупается ценой нарушения изоляции слоёв; 2C стоит вводить только если появится второй кросс-слойный потребитель.

### 2.6 Критерий проверки реализации

- Bridge никогда не выпускает `ShadowMergeError` наружу: тест с `pytest.raises(BenchmarkError)` и проверкой, что брошенное исключение не является `ShadowMergeError`.
- Прямой вызов shadow по-прежнему даёт `ShadowMergeError`.
- Backend не импортирует `scripts`/benchmark-модуль; benchmark в builtin-режиме загружается без backend в `sys.path`.
- `parity:227-241` остаётся зелёным.

---

## 3. Политика при конфликте версии (`version_id` у двух кандидатов одного span)

### 3.1 Суть и почему возник

При дедупликации по span два кандидата могут нести разные `version_id`. Сейчас merge фиксирует это в `merge_conflicts`, но выбирает winner и продолжает работу. Вопрос: достаточно ли явной записи конфликта или это должно быть fail-closed ошибкой, потому что версия документа критична для provenance.

### 3.2 Фактическое текущее поведение

- Shadow: при разных версиях (и хотя бы одной непустой) пишет `version_id` в `merge_conflicts`: `shadow_merge.py:221-224`; сам bucket получает `version_id` winner-а через take-логику `shadow_merge.py:255-261`, итоговое поле — `shadow_merge.py:303`.
- Builtin: то же самое — `ckb_benchmark.py:254-257`; winner-поля — `ckb_benchmark.py:281-299`, `version_id` результата — `ckb_benchmark.py:316`.
- `_record_conflict` добавляет оба значения, включая пустую строку: `shadow_merge.py:101-109` (аналогично `ckb_benchmark.py:531-539`).
- Тест: T9 проверяет случай «version есть только у проигравшего»: `parity:377-384`; ожидается `version_id == ""` и конфликт `["", "v7"]` (`parity:383-384`).
- Для сравнения: конфликт `question_id` на одном span в shadow уже fail-closed: `shadow_merge.py:225-229`; в builtin такой конфликт отсекается валидацией кандидата `ckb_benchmark.py:937-948`.
- `version_id` кандидата не сверяется с версией кейса/манифеста в `validate_candidate` (`ckb_benchmark.py:924-969`); версия проверяется только у gold span манифеста (`ckb_benchmark.py:680-682`). Кейс `gold-09` намеренно содержит две версии одного документа (`backend/tests/fixtures/ckb_gold/manifest.json:716-725`) и version-qualified span ids (`backend/tests/fixtures/ckb_gold/manifest.json:767-788`).
- При ошибке merge весь кейс уходит в `errors`, отчёт получает `status=failed`: `ckb_benchmark.py:1843-1857`.

### 3.3 Варианты

#### 3A. Оставить явный conflict record (status quo)

- **Плюсы:** ничего не ломается; parity зелёный; кейс не теряется целиком; конфликт виден в metadata.
- **Минусы:** запись конфликта никто не обязан читать; winner может быть выбран из другой версии; при игнорировании metadata ambiguity остаётся.
- **Обратная совместимость:** полная.
- **Parity:** не меняется (T9 уже закрепляет).
- **Production guard:** не меняется.
- **Объём правок/тестов:** нулевой.

#### 3B. Fail-closed при любом различии версий (включая пустую)

- **Плюсы:** максимальная строгость provenance; никакой неоднозначности.
- **Минусы:** `version_id` по умолчанию пустой (`shadow_merge.py:61`, `ckb_benchmark.py:86`), поэтому «неизвестно vs v7» тоже станет фатальным; целый кейс выпадает из отчёта (`ckb_benchmark.py:1843-1857`).
- **Обратная совместимость:** ломается.
- **Parity:** нужно синхронно менять обе реализации и T9.
- **Production guard:** не меняется, но кейс не доходит до результата.
- **Объём правок/тестов:** средний: `shadow_merge.py:221-224`, `ckb_benchmark.py:254-257`, `parity:366-384`, новые `_reject`-кейсы.

#### 3C. Fail-closed только когда обе версии непустые и различаются; пустая версия — «неизвестно», пишется в конфликт

- **Плюсы:** реальный mismatch ловится; отсутствие версии не превращается в ложную ошибку; баланс между 3A и 3B.
- **Минусы:** пустая версия маскирует потенциальный конфликт; поведение сложнее объяснять.
- **Обратная совместимость:** ломается только для реальных v1/v2-коллизий.
- **Parity:** нужно синхронно менять обе реализации и T9 (разделить на два теста).
- **Production guard:** не меняется; при ошибке кейс выпадает.
- **Объём правок/тестов:** средний, как 3B.

#### 3D. Не сливать кандидатов при конфликте версий: ключ дедупа учитывает `version_id`

- **Плюсы:** нет потери данных и нет падения кейса; обе версии остаются в выдаче.
- **Минусы:** в результате могут появиться два кандидата с одним `source_span_id`; `duplicates_removed` и число кандидатов меняются; downstream должен уметь различать их по версии.
- **Обратная совместимость:** ломается по числу кандидатов.
- **Parity:** нужно менять обе реализации, ключи и T9.
- **Production guard:** не меняется.
- **Объём правок/тестов:** выше среднего: `shadow_merge.py:112-127`, `ckb_benchmark.py:546-549`, `parity:366-384`, canonical rows.

### 3.4 Что сломается и какие файлы/тесты менять

| Вариант | Что сломается | Файлы/тесты (только перечень) |
|---|---|---|
| 3A | Ничего | Ничего |
| 3B | T9 и любые кейсы с пустой версией у одной из сторон | `shadow_merge.py:221-224`, `ckb_benchmark.py:254-257`, `parity:366-384`, новые reject-кейсы в `parity:227-241` |
| 3C | T9 (нужно разделить на mismatch/missing) | То же, что 3B |
| 3D | T9, ожидания по числу кандидатов и `duplicates_removed` | `shadow_merge.py:112-127`, `ckb_benchmark.py:546-549`, `parity:174-215,366-384`, `bridge_tests` |

### 3.5 Рекомендация

**3C** как safer default для provenance: реальное расхождение v1/v2 на одном span не должно разрешаться молчаливым winner-ом, но пустой `version_id` не должен считаться конфликтом. Это продуктовое решение: если `version_id` — справочная metadata, а не идентичность evidence, правильнее **3A**. Критерий выбора: может ли цитата с неверной версией документа считаться юридически некорректной; если да — 3C, если версия проверяется отдельно downstream — 3A.

### 3.6 Критерий проверки реализации

- Для входа v1 vs v2 на одном span все три пути (builtin, shadow, bridge) отклоняют кейс с одинаковым reason-token.
- Для входа `""` vs `v7` merge успешен, `version_id` winner-а определён детерминированно, а конфликт присутствует в `merge_conflicts`.
- Существующие gold-кейсы, включая two-version `gold-09`, не меняют ожидаемого результата; T12 остаётся зелёным.

---

## 4. Единый source label: `rag+ckb` vs `merged`

### 4.1 Суть и почему возник

Shadow-слой маркирует кандидата из двух источников как `rag+ckb`, harness-схема знает только `merged`. Bridge маппит одно в другое. Вопрос: унифицировать ли label в следующем schema bump или оставить два контракта с явным маппингом.

### 4.2 Фактическое текущее поведение

- Shadow: `ShadowSource = Literal["rag", "ckb", "rag+ckb"]` (`shadow_merge.py:31`); label собирается из `sources` (`shadow_merge.py:286-292`).
- Внутренняя несогласованность shadow: сортировка использует строку `"merged"` для мультиисточника (`shadow_merge.py:308-316`, строка 314), хотя наружу отдаётся `rag+ckb` (`shadow_merge.py:288`).
- Harness: `ALLOWED_SOURCES = {"rag", "ckb", "merged"}` (`ckb_benchmark.py:34`); builtin ставит `merged` (`ckb_benchmark.py:302-303`); bridge маппит по `item.sources`, а не по `item.source` (`ckb_benchmark.py:441-442`).
- Валидация harness принимает `merged` только на выходе (`allow_merged_source=True`, `ckb_benchmark.py:959-967`), structural validity тоже знает `merged` (`ckb_benchmark.py:1149`).
- Parity не сравнивает сырые label-и, а пересчитывает канонический `merged` из `sources` перед сравнением: `parity:174-193` (строка 187) и `parity:196-215` (строка 209); T7 проверяет `merged` на выходе и запрет `merged` на входе (`parity:331-339`).
- Тесты, закрепляющие разные label-и: `shadow_tests:54-66` (строка 62, `rag+ckb`), `bridge_tests:65-79` (строка 74, `merged`), `bench_tests:149-150` (`merged`).
- Версии harness-схемы: `RESULT_VERSION = "ckb-bench-result-v1"`, `METRICS_VERSION = "ckb-metrics-v1"` (`ckb_benchmark.py:31-32`). У shadow-результата отдельной schema-версии нет.

### 4.3 Варианты

#### 4A. Оставить два label-а с документированным маппингом (status quo)

- **Плюсы:** ничего не ломается; parity уже канонизирует; bridge работает.
- **Минусы:** две словарные единицы для одного смысла; внутренняя несогласованность `shadow_merge.py:314`; потребитель сырого shadow-результата не увидит harness-label без маппинга.
- **Обратная совместимость:** полная.
- **Parity:** не меняется.
- **Production guard:** не меняется.
- **Объём правок/тестов:** нулевой.

#### 4B. Унифицировать в shadow на `merged` в следующем schema bump

- **Плюсы:** самый малый объём: harness-схема и `ALLOWED_SOURCES` уже используют `merged`; bridge-маппинг можно удалить/сделать identity; сортировка `shadow_merge.py:314` уже использует `merged`.
- **Минусы:** меняется backend-модель `ShadowSource`; ломается тест `shadow_tests:62`; нужен явный version bump/объявление контракта.
- **Обратная совместимость:** ломается для потребителей `ShadowCandidate.source` (известных потребителей в репозитории нет, кроме тестов).
- **Parity:** не меняется по смыслу; канонизация в `parity:187,209` становится тривиальной.
- **Production guard:** не меняется.
- **Объём правок/тестов:** малый: `shadow_merge.py:31,286-292`, `ckb_benchmark.py:441-442`, `shadow_tests:62`, документация.

#### 4C. Унифицировать в harness на `rag+ckb`

- **Плюсы:** label остаётся описательным, shadow не меняется.
- **Минусы:** нужно менять harness-схему: `ALLOWED_SOURCES` (`ckb_benchmark.py:34`), builtin (`ckb_benchmark.py:303`), bridge (`ckb_benchmark.py:442`), валидацию (`ckb_benchmark.py:959-967`, `1149`), тесты и, вероятно, `RESULT_VERSION` (`ckb_benchmark.py:31`).
- **Обратная совместимость:** сильнее ломает harness-отчёты, чем 4B.
- **Parity:** тесты и канонизация требуют правок (`parity:187,209,331-339`).
- **Production guard:** не меняется.
- **Объём правок/тестов:** средний: `ckb_benchmark.py:31,34,303,442,959-967,1149`, `bench_tests:149-150`, `bridge_tests:74`, `parity:187,209,331-339`.

#### 4D. Считать каноном `sources`, а поле `source` объявить deprecated display-полем

- **Плюсы:** убирает дублирование смысла; parity уже сравнивает `sources`; bridge уже выводит label из `sources` (`ckb_benchmark.py:441-442`).
- **Минусы:** поле остаётся в API до удаления; нужно решение, когда удалять; меняются тесты, читающие `source`.
- **Обратная совместимость:** аддитивно-депрекационная.
- **Parity:** можно упростить, сравнивая только `sources`.
- **Production guard:** не меняется.
- **Объём правок/тестов:** малый-средний: `shadow_merge.py:31,73`, `shadow_tests:62`, `bridge_tests:74`, `bench_tests:149-150`, документация.

### 4.4 Что сломается и какие файлы/тесты менять

| Вариант | Что сломается | Файлы/тесты (только перечень) |
|---|---|---|
| 4A | Ничего | Ничего |
| 4B | Ожидание `rag+ckb` в shadow | `shadow_merge.py:31,286-292`, `ckb_benchmark.py:441-442`, `shadow_tests:62`, документация |
| 4C | Harness-схема и все ожидания `merged` | `ckb_benchmark.py:31,34,303,442,959-967,1149`, `bench_tests:149-150`, `bridge_tests:74`, `parity:187,209,331-339` |
| 4D | Тесты, читающие `source` как контракт | `shadow_merge.py:31,73`, `shadow_tests:62`, `bridge_tests:74`, `bench_tests:149-150`, документация |

### 4.5 Рекомендация

**4A сейчас, 4B в следующем schema bump** (с `sources` как каноническим provenance). Это в основном техническое решение о схеме: `merged` уже является словарём harness (`ckb_benchmark.py:34`) и уже используется во внутренней сортировке shadow (`shadow_merge.py:314`), поэтому 4B даёт минимальную диффузию. Если `source` планируется удалить, 4D совместим с 4B как переходный шаг. Выбор момента bump-а — за владельцем схемы.

### 4.6 Критерий проверки реализации

- Один label используется и при формировании `source`, и в сортировке (нет расхождения `shadow_merge.py:288` vs `314`).
- Bridge не содержит маппинга label-ов (или он identity) — если реализован 4B.
- Тест сравнивает сырые label-и shadow и bridge без канонизации (`parity:187,209` можно удалить/упростить).
- При изменении harness-схемы (4C) обновлён `RESULT_VERSION` (`ckb_benchmark.py:31`); при 4B версия harness-отчёта не меняется, потому что bridge-выход остаётся `merged`.
- T7 (`parity:331-339`) и T12 (`parity:445-476`) остаются зелёными.

---

## 5. Сводная таблица

| # | Вопрос | Рекомендация | Блокирует ли что-то | Кому решать |
|---|---|---|---|---|
| 1 | Легаси fallback в `shadow_merge` | **1A** deprecate → strict; **1B**, если span-less preview нужен продукту | Не блокирует parity/D7; блокирует консолидацию контракта `shadow_merge` | Product owner (нужен ли preview без span) + backend maintainer |
| 2 | Иерархия ошибок | **2A** оставить layer-local + маппинг bridge; 2C только при втором кросс-слойном потребителе | Ничего не блокирует | Backend/tech lead |
| 3 | Конфликт `version_id` на одном span | **3C** fail-closed для двух непустых разных версий; **3A**, если версия — справочная metadata | Не блокирует parity; влияет на доверие к provenance C-отчётов | Product/provenance owner + backend |
| 4 | Source label `rag+ckb` vs `merged` | **4A** сейчас, **4B** (`merged`) в следующем schema bump; `sources` — канон | Не блокирует parity; для 4B нужен явный schema/contract bump shadow-слоя | Владелец схемы / tech lead |

## 6. Что этим документом не решается

- Не меняется решение GATE 4: CKB остаётся internal/local BUILD_ONLY, без mounted endpoints, SHADOW/MANUAL_PREVIEW runtime и production claims (`docs/testing/CKB_GATE4_DECISION.md:12-30`, `:80-94`).
- Не закрываются D1 (oracle leakage остаётся) и человеческие решения/сопровождение по D3/D4/D5/D8, перечисленные в `docs/testing/CKB_HARNESS_REMEDIATION_PLAN.md:28-46`.
- Ни один вариант не разрешает включать `production_eligible=True`: это инвариант вне обсуждения (`shadow_merge.py:86`, T12 `parity:445-476`).
