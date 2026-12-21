# Статус contamination: судебная практика

Дата фиксации: 2026-12-11 (по данным репозитория на момент чтения).  
Этот документ описывает только проверяемые факты. Числа и статусы приведены со ссылкой на конкретные файлы-источники.

## 1. Что проверено инструментом contamination

Источник: `data/manifest/training_manifest.json`, `backend/scripts/check_contamination.py`.

- Manifest: `data/manifest/training_manifest.json` (формат `courtdraft-training-manifest/v1`, `tool_version`: `contamination-check/1`, `checked_at`: `2026-12-11T12:52:09+00:00`, `contamination_status`: `CLEAN`).  
  Источник: `data/manifest/training_manifest.json`, строки 2-5.
- Train (законы): `../artifacts/corpus/official-unverified/finetune/cpt_laws.jsonl`, sha256 `e3692aa4c544abd1fc1d3c038db90f0ecacc9d4dbecd970cfc78ff739fc1b371`, records `2538`, purpose `finetune_laws`.  
  Источник: `data/manifest/training_manifest.json`, строки 7-12.
- Train (практика, finetune): `../artifacts/corpus/official-unverified/finetune/cpt_practice.jsonl`, sha256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` (пустой файл), records `0`, purpose `finetune_practice`.  
  Источник: `data/manifest/training_manifest.json`, строки 13-18.
- Eval (законы, holdout): `../artifacts/corpus/official-unverified/eval/laws_holdout.jsonl`, sha256 `8082e55fd491e327b6d4afe10c839f3b7d33924c8acc6c365ad286fcf62a46db`, records `282`.  
  Источник: `data/manifest/training_manifest.json`, строки 20-25.
- Gold (практика, RAG): `../artifacts/corpus/official-unverified/rag/practice.jsonl`, sha256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` (пустой файл), records `0`.  
  Источник: `data/manifest/training_manifest.json`, строки 28-32.

Итог по manifest: contamination по law-корпусу зафиксирован как `CLEAN` (train 2538 / eval 282 / overlap 0 по полям manifest; manifest не содержит полей overlap, но фиксирует `contamination_status: CLEAN` для проверенного набора).  
Источник статуса: `data/manifest/training_manifest.json`, строка 5.

Как считается статус (для интерпретации): `backend/scripts/check_contamination.py` сравнивает нормализованные текстовые отпечатки (sha256 от casefold + удаление пробелов) и ключи источников (`source` file+locator, `source_url` как fallback, `id/gold_id/source_id`); при отсутствии доказательства manifest возвращает `UNVERIFIED`; при `train_record_count == 0` или `eval_record_count + gold_record_count == 0` сравнение помечается `UNVERIFIED`; overlap > 0 => `CONTAMINATED`; иначе `CLEAN` (см. `evaluate()`, строки 410-459, и `_manifest_is_evidence()`, строки 308-323).

## 2. Текущий статус по практике: UNVERIFIED

Факт: в manifest практика представлена двумя файлами с `records: 0` (`cpt_practice.jsonl`, `rag/practice.jsonl`, обе sha256 пустого содержимого `e3b0c442...`).  
Источник: `data/manifest/training_manifest.json`, строки 13-18, 28-32.

Следствие (факт интерпретации по коду проверки): отдельного train/eval сплита по практике с непустыми записями в manifest нет, поэтому доказать отсутствие/наличие пересечения по практике нечем. Для непустой практики contamination по практике нельзя объявлять `CLEAN` без отдельного сравнения train/eval/gold по практике.

Важно: общий `contamination_status` в manifest равен `CLEAN`, но этот статус относится к фактически проверенному сравнению (law train/eval при наличии записей); practice train/gold в manifest пустые (0 записей). Поэтому статус contamination **по практике** — `UNVERIFIED` (нет доказательства), а не `CLEAN`.

## 3. Почему это не «чисто» (и не «грязно»)

- Практика импортирована в runtime-коллекцию RAG (`legal_cases`) для поиска, но это не то же самое, что train/eval сплит для проверки contamination.  
  Источник импорта: `docs/practice/PRACTICE_IMPORT_RESULT.md`, раздел «Импорт в Practice RAG», строки 35-55.
- Импортёр пишет в Qdrant коллекцию `legal_cases` (по умолчанию), payload включает `case_ref`, `court`, `articles/article`, `instance`, `region`, `official`, `kind`, `decision_date`, `summary/text`, `source_url`, `source_host` и др.  
  Источник: `backend/scripts/import_practice.py`, константа `DEFAULT_COLLECTION = "legal_cases"` (строка 68-69), `PracticeRecord.to_payload()` (строки 153-171), `_build_embeddings()` (строки 576-601).
- Дедупликация импорта — по `case_ref + decision_date + instance` (sha256 ключ), что предотвращает повторную загрузку, но не является train/eval сплитом и не доказывает отсутствие contamination.  
  Источник: `backend/scripts/import_practice.py`, `_dedupe_key()` (строки 316-325), проверка duplicate (строки 703-706); `docs/practice/PRACTICE_IMPORT_RESULT.md`, строки 47-48.
- Скрипт проверки contamination (`check_contamination.py`) работает с JSON/JSONL файлами и manifest-аргументами CLI (`--train/--eval/--gold/--manifest`), а не с runtime-индексом Qdrant. Значит, факт наличия практики в Qdrant сам по себе не создаёт проверяемого evidence для contamination.  
  Источник: `backend/scripts/check_contamination.py`, строки 461-544 (CLI/аргументы/вызов evaluate).

## 4. Что уже сделано (факты импорта практики)

Источники: `docs/practice/sudact_sources.jsonl`, `docs/practice/PRACTICE_IMPORT_RESULT.md`, `artifacts/corpus/sudact_import/sudact_fetch_report.json`, `artifacts/corpus/sudact_import/import_report.json`.

- Список источников: 18 дел (`real-11` … `real-28`) в `docs/practice/sudact_sources.jsonl` (18 строк/записей).  
  Источник: `docs/practice/sudact_sources.jsonl` (18 записей); `docs/practice/PRACTICE_IMPORT_RESULT.md`, строки 5-8.
- Хосты источников в списке: `sudact.ru` (16 URL) и `www.zakonrf.info` (2 URL: `real-17`, `real-26`).  
  Источник: `docs/practice/sudact_sources.jsonl`, строки 1-18 (подсчёт по полю `url`).
- Забор (fetch): `total=18`, `fetched=18`, `issues=0`.  
  Источник: `artifacts/corpus/sudact_import/sudact_fetch_report.json` (`{"fetched":18,"issues":[],"total":18}`); также `docs/practice/PRACTICE_IMPORT_RESULT.md`, строка 29.
- Импорт в Practice RAG (`legal_cases`): `parsed=18`, `imported=18`, `duplicates=0`, `rejected=0`, `errors=0`, `dry_run=false`.  
  Источник: `artifacts/corpus/sudact_import/import_report.json`; также `docs/practice/PRACTICE_IMPORT_RESULT.md`, строки 46-48.
- Повторный импорт того же набора даёт `duplicates=18` (дедуп по `case_ref + decision_date + instance`).  
  Источник: `docs/practice/PRACTICE_IMPORT_RESULT.md`, строки 47-48.
- В локальном индексе (по отчёту импорта): `data/qdrant/civil`, коллекция `legal_cases`, **18 дел → 196 чанков**; проверены поля payload (`case_ref`, `court`, `region`, `decision_date`, `article`, `official=true`, `source_url`).  
  Источник: `docs/practice/PRACTICE_IMPORT_RESULT.md`, строки 50-55.
- Ограничения импорта (из отчёта): эмбеддинги при локальном импорте были `mock`; `kind=UNKNOWN` (скрипт не угадывает сторону); практика — 18 гражданских дел судов общей юрисдикции; персональные данные — только локально (`data/`, `artifacts/`).  
  Источник: `docs/practice/PRACTICE_IMPORT_RESULT.md`, строки 57-64.

Уточнение по allowlist: в фактическом отчёте импорта отклонений по allowlist нет (`rejected=0`). Команда импорта запускалась с `--allow-host sudact.ru --allow-host zakonrf.info`; при этом в списке источников присутствуют 2 URL на `www.zakonrf.info` и 16 на `sudact.ru`, все 18 были импортированы.  
Источник: `docs/practice/PRACTICE_IMPORT_RESULT.md`, строки 40-46; `artifacts/corpus/sudact_import/import_report.json`; `docs/practice/sudact_sources.jsonl`.

## 5. Что требуется, чтобы объявить practice contamination CLEAN

Объявлять `CLEAN` по практике можно только после проверяемого evidence. Минимальные требования:

1. **Построить детерминированный train/eval сплит по практике** (отдельно от law). Зафиксировать правило сплита (какие записи/доля/ключ сплита) в воспроизводимом артефакте/скрипте; не вручную «на глаз».
2. **Сформировать реальные файлы** для проверки (например train и eval/gold JSONL по практике) и убедиться, что они непустые там, где ожидаются записи. Формат должен читаться `check_contamination.py` (JSON/JSONL объекты с извлекаемыми полями).  
   Источник формата/извлечения: `backend/scripts/check_contamination.py`, строки 62-225.
3. **Записать в `data/manifest/training_manifest.json`** фактические записи по практике: пути, `sha256`, `records`, `purpose` для train/eval/gold файлов практики (не пустые заглушки с `records: 0`, если сплит реально построен).  
   Текущие пустые заглушки: `cpt_practice.jsonl` и `rag/practice.jsonl` (`records: 0`). Источник: `data/manifest/training_manifest.json`, строки 13-18, 28-32.
4. **Перезапустить `backend/scripts/check_contamination.py`** с явными `--train/--eval/--gold/--manifest` (manifest передаётся как evidence) и сохранить вывод отчёта.  
   Источник CLI: `backend/scripts/check_contamination.py`, строки 461-544.
5. **Приложить вывод проверки** (JSON-отчёт с `status`, `comparison_status`, `manifest_evidence.ok`, счётчиками записей и overlap). Для статуса `CLEAN` нужно: `manifest_evidence.ok == true`, overlap count == 0, и непустые сравниваемые наборы.  
   Источник логики: `backend/scripts/check_contamination.py`, строки 424-459, 540-544.
6. **Не смешивать evidence**: runtime-импорт в Qdrant (`legal_cases`) фиксировать отдельно; contamination evidence — только по файлам/manifest/выводу проверки.

## 6. Явное правило проекта

- Нельзя объявлять contamination `clean` без проверки (evidence = manifest + фактическое сравнение).  
  Основание в коде: отсутствие manifest evidence делает статус `UNVERIFIED` (`_manifest_is_evidence()`, `evaluate()`). Источник: `backend/scripts/check_contamination.py`, строки 308-323, 437.
- До появления проверяемого train/eval evidence по практике практика в eval-приёмке **не используется** как подтверждённо чистая (статус по практике: `UNVERIFIED`).
- Любой будущий отчёт о `CLEAN` по практике должен содержать: путь manifest, пути train/eval/gold файлов практики, sha256/records, команду запуска проверки, JSON-вывод `check_contamination.py`.
