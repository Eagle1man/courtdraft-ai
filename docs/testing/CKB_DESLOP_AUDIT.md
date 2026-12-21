# Аудит архитектурной связности CKB-модулей (D7)

- Дата: 2026-12-08
- Охват: `backend/app/services/ckb/shadow_merge.py` после D7 (commit `3d045b5`),
  связанные модули пакета `backend/app/services/ckb/`, мост в
  `scripts/ckb_benchmark.py`.
- Режим: только чтение; код не менялся, коммит не создавался.

## 1. Доступность инструмента

`deslop-please` в этом окружении **недоступен**. Проверено фактически:

| Проверка | Результат |
|---|---|
| `deslop-please --version` (PowerShell) | `CommandNotFoundException`: имя не распознано |
| `where.exe deslop-please` | пусто (не найден в PATH) |
| `python -m pip show deslop-please` | `WARNING: Package(s) not found: deslop-please` |
| `python -c "import deslop_please"` | `ModuleNotFoundError: No module named 'deslop_please'` |
| `backend/.venv/Scripts/...` | виртуального окружения в рабочем дереве нет |

Вывод линтера не выдумывался: результатов `deslop-please` в этом документе нет.
Вместо этого выполнен **ручной структурный аудит** по тем же четырём критериям
(`module-cycle`, `tangle`, `field-leak`, `shallow-module`), плюс отдельная
проверка дублирования и нормализации, о которой просила задача.

## 2. Что проверено

- Прочитаны целиком: `backend/app/services/ckb/shadow_merge.py`,
  `scripts/ckb_benchmark.py`, `backend/app/services/ckb/__init__.py`,
  `backend/tests/test_ckb_merge_parity.py` (импорты и точки вызова трёх путей).
- Граф импортов пакета `backend/app/services/ckb` (20 модулей) разобран AST:
  рёбра по `app.services.ckb.*`. Циклов нет. Рёбра:
  `build_pipeline -> canonical_text, consolidator, gap_resolver, source_verifier`;
  `health -> publisher, query_service`; `publisher -> wiki_materializer`;
  `query_port -> publisher, query_service`; `query_service -> publisher`;
  `reconciliation -> wiki_materializer`.
- `shadow_merge` не импортирует ни одного модуля проекта (только stdlib) и
  не импортируется production-кодом: только тесты и `scripts/ckb_benchmark.py`.
  Это лист графа, цикл через него невозможен.
- Диф D7: `git show 3d045b5` по трём файлам (`+178/-28` в `shadow_merge.py`,
  `+148/-43` в `ckb_benchmark.py`, `+476` в тестах).

## 3. Находки

Счёт по типам: `module-cycle` 0, `tangle` 4, `field-leak` 2,
`shallow-module` 1. Дополнительно 4 находки вне четырёх категорий
(3 логических, 1 документационная). Блокеров нет.

| # | Находка | Тип | Файл:строка | Серьёзность | Предложение |
|---|---|---|---|---|---|
| F1 | Служебные записи merge-слоя лежат в публичном `metadata` кандидата | field-leak | `shadow_merge.py:230-233,276-280,304`; `ckb_benchmark.py:317-322` | средне | Типизированное поле `conflicts` в результате, `metadata` оставить входным данным |
| F2 | Внутренний bucket — `dict[str, Any]` плюс параллельный `seen_from` | tangle | `shadow_merge.py:155,157,200-213,281` | средне | Приватный dataclass `_Bucket` с типизированными полями, `sources` внутри него |
| F3 | `_key` возвращает `tuple[str, ...]` с неявным тегом и разной арностью | field-leak | `shadow_merge.py:112-127` | косметика | Явный тип ключа (dataclass или размеченный union) |
| F4 | `merge_shadow_candidates` — одна функция на ~190 строк с семью обязанностями | tangle | `shadow_merge.py:130-323` | средне | Разделить валидацию, слияние в bucket и финализацию |
| F5 | Контракт merge продублирован в benchmark-скрипте | tangle | `ckb_benchmark.py:231-299,509-539,546-549` ↔ `shadow_merge.py:35-109,198-281` | средне | Одна реализация: bridge-вызов или общий `merge_contract`-модуль |
| F6 | Ленивый импорт backend через мутацию `sys.path` | tangle | `ckb_benchmark.py:354-369,402` | средне | Инъекция модуля/объекта в провайдер вместо глобального `sys.path` |
| F7 | Два контракта (`strict`/legacy) в одном публичном интерфейсе | shallow-module | `shadow_merge.py:130-153` (ветки `strict`: 114,136,152,161,170,198) | косметика | Две публичные функции над общим ядром или объект политики |
| L1 | В strict-ключе span не нормализуется, хотя проверяется через `strip()` | логика (вне таксономии) | `shadow_merge.py:116-118`; также `146` vs `162`; `ckb_benchmark.py:546-549` | средне | Один раз нормализовать `span`/`case_id` на входе и использовать везде |
| L2 | `NaN`/`inf` принимаются как score | логика (вне таксономии) | `shadow_merge.py:186-189`; `ckb_benchmark.py:955-958,1055` | средне | Требовать `math.isfinite(float(score))` |
| L3 | В legacy question_id сравнивается то stripped, то сырым | логика (вне таксономии) | `shadow_merge.py:170-171` vs `225-229` | косметика | Нормализовать question_id один раз и хранить нормализованным |
| D1 | Docstring `DeterministicMergeProvider` описывает старый ключ дедупа | документация (вне таксономии) | `ckb_benchmark.py:206-207` vs `546-549` | косметика | Обновить описание под фактический ключ `(case_id, source_span_id)` |

### F1. Записи merge-слоя в `metadata` (field-leak)

`merge_conflicts` и `metadata_conflicts` записываются внутрь
`bucket["metadata"]`, а затем `metadata=dict(bucket["metadata"])` уходит
потребителю (`shadow_merge.py:304`). Аналогично в скрипте:
`"merged_sources"`, `"merge_policy"`, `"production_eligible"` добавляются в тот же
словарь (`ckb_benchmark.py:317-322`). Санитизация `_RESERVED_METADATA_KEYS`
защищает от подмены, но схема остаётся нетипизированной: потребитель не отличает
входной payload от сгенерированных записей, кроме повторной проверки
зарезервированных ключей на каждом слое.

Предложение: добавить в `MergedShadowCandidate`/`ShadowMergeResult` явное
поле, например `conflicts: MergeConflicts` (dataclass с
`document_id: tuple[str, ...]`, `quote: tuple[str, ...]`,
`version_id: tuple[str, ...]`, `metadata: dict[str, tuple[Any, ...]]`), а
`metadata` оставить только входным данным. Тогда санитизация нужна один раз на
границе, а не как контракт по соглашению.

### F2. Нетипизированный bucket и параллельное состояние (tangle)

`merged: dict[tuple[str, ...], dict[str, Any]]` (`:155`) смешивает строки,
float, source и словари; поля читаются через `.get()` (`:219-262`).
`seen_from` (`:157`, `:281`) дублирует ключи `merged` и обязан обновляться
синхронно с ним.

Предложение: приватный `@dataclass(slots=True) class _Bucket` с полями
`case_id: str`, `source_span_id: str`, `document_id: str`, `quote: str`,
`score: float`, `question_id: str`, `version_id: str`,
`winner_source: Literal["rag","ckb"]`, `sources: set[str]`,
`merge_conflicts: dict[str, list[Any]]`,
`metadata_conflicts: dict[str, list[Any]]`, `metadata: dict[str, Any]`.
`seen_from` исчезает.

### F4. God-функция (tangle)

`merge_shadow_candidates` (`:130-323`) одновременно: валидирует аргументы
(`:146-153`), валидирует каждого кандидата (`:159-198`), выбирает ключ
(`:198`), инициализирует bucket (`:199-215`), ведёт учёт конфликтов
(`:217-233`), выбирает winner по tie-break (`:235-262`), сливает metadata
(`:264-280`) и собирает/сортирует результат (`:283-316`). Каждая
ответственность меняется по своей причине, а тестировать их вместе дорого.

Предложение: `_validate_candidate(candidate, expected_case, expected_question,
strict) -> None`; `_merge_into(bucket, candidate) -> None`;
`_finalize(merged) -> tuple[MergedShadowCandidate, ...]`. Публичная функция
становится коротким сценарием.

### F5. Дублирование контракта между `shadow_merge.py` и `ckb_benchmark.py` (tangle)

Подтверждено дифом `3d045b5`: D7 добавил в скрипт копии helper-ов
`_norm_quote` (`ckb_benchmark.py:509-511` ↔ `shadow_merge.py:89-90`),
`_RESERVED_METADATA_KEYS` (`:516-524` ↔ `:35-43`),
`_sanitize_metadata` (`:527-528` ↔ `:97-98`),
`_record_conflict` (`:531-539` ↔ `:101-109`), а также повторяет политику
слияния (`:231-299` ↔ `:198-281`) и ключ дедупа (`:546-549` ↔ `:112-118`).
Docstring `ShadowMergeProvider` (`:375-379`) утверждает, что реализация одна,
но `DeterministicMergeProvider` остаётся второй копией.

Почему дефект: один контракт в двух местах; parity держится только тестами
(`test_ckb_merge_parity.py`), а любое исправление в одной копии молча
разойдётся с другой.

Предложение: либо `DeterministicMergeProvider` тоже делегирует в
`shadow_merge` (как bridge, с маппингом результата), либо вынести общий чистый
контракт в небольшой модуль (нормализация quote, reserved-ключи,
`record_conflict`, ключ дедупа), который импортируют оба, и удалить копии из
скрипта.

### F6. Импорт через мутацию `sys.path` (tangle)

`_load_shadow_merge_module` (`:354-369`) при каждом вызове проверяет и
вставляет `backend` в глобальный `sys.path`, затем импортирует `app.*` внутри
`merge()` (`:402`). Это скрытая глобальная зависимость от порядка импортов:
скрипт перестаёт быть standalone, поведение зависит от состояния процесса,
а тестирование провайдера требует реального дерева репозитория.

Предложение: передавать модуль/фабрику явно:
`ShadowMergeProvider(shadow_module=...)`; разрешение пути выполнить один раз
в `main()` с явной ошибкой, а не в глубине `merge()`. Идеальный вариант —
установленный пакет backend без `sys.path`-хаков.

### F7. Двойной контракт в одном интерфейсе (shallow-module, спорно)

`strict` ветвится в шести местах (`:114,136,152,161,170,198`), а docstring
описывает фактически два API. Публичная поверхность (`merge_shadow_candidates`
с 6 параметрами, две dataclass-модели по 10 полей) растёт быстрее ядра
функциональности.

Предложение: `merge_shadow_candidates` (legacy) и
`merge_harness_candidates` (strict) как две тонкие обёртки над общим
`_merge(..., policy)`; `MergePolicy` с полями
`require_span/require_document/require_question/allow_quote_fallback`.

### L1. Нормализация span в strict-режиме

`_key` проверяет `span.strip()` (`:116`), но в ключ кладёт сырой `span`
(`:118`). `"sp-1"` и `" sp-1 "` пройдут валидацию и станут двумя bucket-ами:
дедуп по span не сработает, конфликт между ними не будет зафиксирован.
Аналогично `expected_case` нормализуется (`:146`), а `candidate.case_id`
сравнивается сырым (`:162`). В скрипте ключ тоже использует сырой span
(`ckb_benchmark.py:546-549`), поэтому parity сохраняется, но контракт
«дедуп по case_id+source_span_id» нарушается одинаково в обоих путях.

Предложение: на входе кандидата вычислить
`case = (candidate.case_id or "").strip()`,
`span = (candidate.source_span_id or "").strip()`,
`question = str(candidate.question_id or "").strip()` и использовать только
эти значения в валидации, ключе и сохраняемых полях.

### L2. `NaN`/`inf` как score

Проверки `isinstance(score, (int, float))` и `float(score) < 0` пропускают
`float("nan")` и `float("inf")` (`shadow_merge.py:186-189`;
`ckb_benchmark.py:955-958`, приведение `float(item["score"])` на `:1055`).
Для `NaN` все сравнения ложны: tie-break недетерминирован, `max()` в
`:262` может вернуть непредсказуемый операнд, `-item.score` в сортировке
даёт нестабильный порядок.

Предложение: `if not math.isfinite(float(candidate.score))` → ошибка
валидации (и то же в `validate_candidate` скрипта).

### L3. Несогласованная нормализация question_id в legacy-режиме

При `expected_question` кандидат сравнивается stripped (`:170-171`), но при
коллизии bucket-значение и `candidate.question_id` сравниваются сырыми
(`:225`). Кандидат `" q1 "` пройдёт первую проверку и упадёт на второй.
Предложение: нормализовать question_id один раз и хранить в bucket
нормализованным.

### D1. Устаревший docstring

`DeterministicMergeProvider` (`ckb_benchmark.py:206-207`) обещает дедуп по
`(case_id, document_id, source_span_id, normalized_quote)` и «lexical-min
source_span stability», а `_candidate_dedupe_key` (`:546-549`) возвращает
`(case_id, source_span_id)`. Предложение: привести docstring к контракту
D7/4.1 (коллизии по span фиксируются как конфликты).

## 4. D7: связность «было → стало»

Затронутый узел: `shadow_merge` и его мост в benchmark.

```
Было (до 3d045b5):
  shadow_merge  --stdlib-->      [изолированный лист; 182 строки, 1 контракт]
  ckb_benchmark --ничего-->      [standalone-скрипт; своя merge-политика]

Стало (после 3d045b5):
  shadow_merge  --stdlib-->      [лист; 332 строки, 2 контракта (strict/legacy),
                                  2 dataclass-модели расширены question_id/version_id,
                                  слияние теперь фиксирует конфликты в metadata]
  ckb_benchmark --sys.path---->  backend/app --> shadow_merge   [новое межслоевое ребро]
  ckb_benchmark --копия------->  [вторая реализация того же merge-контракта]
```

По пунктам:

- **Новые импорты.** Внутри `backend/app` D7 новых рёбер не добавил:
  `shadow_merge` по-прежнему импортирует только stdlib. Но в скрипте появилась
  зависимость `scripts -> backend` через `sys.path` (F6). Это движение
  наружу от «standalone» к «требует дерево репозитория».
- **Протечки полей через metadata.** Да: merge-слой теперь пишет служебные
  ключи в `metadata` (F1), а защита держится на санитизации по зарезервированному
  списку, который продублирован в двух файлах (F5).
- **Дублирование логики.** Да, D7 увеличил его: добавились копии helper-ов и
  повтор политики конфликтов/tie-break (F5). Это подтверждается дифом, а не
  только чтением текущего файла.
- **Циклы.** Нет; единственное новое ребро направлено `scripts -> backend`
  и обратного импорта нет.

## 5. Что дефектом не является

- `module-cycle`: циклов в пакете `ckb` нет (20 модулей, AST-разбор), у
  `shadow_merge` вообще нет импортов проекта.
- Сам факт второго контракта `strict=True` полезен: legacy-поведение сохранено,
  а harness получил fail-closed проверки (span/document/question).
- `production_eligible=False` зафиксирован и в `ShadowMergeResult`, и в
  metadata/mode C отчёта; путь действительно не production.
- Санитизация зарезервированных ключей metadata работает и покрыта parity-тестами.
- BOM в `backend/app/services/ckb/access.py` (замечен при AST-разборе) — не
  дефект связности; Python BOM в начале файла допускает. Это гигиеническое
  замечание вне охвата D7.

## 6. Итог

- `deslop-please`: **недоступен**, зафиксировано честно; авторезультатов нет.
- Находки: `module-cycle` 0, `tangle` 4, `field-leak` 2, `shallow-module` 1,
  вне таксономии 4 (3 логических, 1 документационная).
- Блокеров нет. Все находки — долг поддерживаемости/типизации; самая
  практичная к исправлению первой: F5 (устранить вторую копию merge-контракта),
  затем L1 и L2 (дедуп по нормализованному span и проверка конечности score).
