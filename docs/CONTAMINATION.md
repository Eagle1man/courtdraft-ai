# Contamination check (train ↔ eval/gold)

## Что это

Contamination (утечка) — ситуация, когда записи из обучающего/подготовительного
набора попадают в eval или gold-набор. Тогда метрики на eval/gold перестают быть
доказательством качества: модель могла видеть те же тексты или те же источники.

В этом проекте contamination проверяется детерминированно скриптом
`backend/scripts/check_contamination.py` (без сети, stdlib-only). Проверка
сравнивает **фактические файлы**, а не предположения.

## Что сравнивается

Для каждой записи извлекается:

- **fingerprint текста** — SHA-256 от нормализованного текста (lowercase +
  удаление всех пробельных символов);
- **ключи источника** — `source_url` и/или `source.file + source.locator`
  (а также `id`/`gold_id`, если они есть).

Пересечение train↔eval/gold фиксируется по тексту и/или по ключу источника.
Совпадение по любому из этих признаков считается overlap.

В отчёт и манифест **не записываются тексты норм, ФИО, номера дел** — только
id, SHA-256, пути, счётчики и статус.

## Статусы

- `CLEAN` — есть валидный manifest-доказательство, train и eval/gold не пусты,
  пересечений не найдено.
- `CONTAMINATED` — есть валидный manifest-доказательство, найдено хотя бы одно
  пересечение train↔eval или train↔gold (по тексту или source locator).
- `UNVERIFIED` — доказательство недостаточно: отсутствует/пуст/битый manifest
  обучающих данных, или пуст train-набор, или пуст eval/gold-набор. Это
  fail-closed статус: отсутствие доказательства не означает чистоту.

Дополнительно отчёт содержит `comparison_status` — фактический результат
сравнения отпечатков (CLEAN/CONTAMINATED/UNVERIFIED по данным), отдельно от
fail-closed поля `status`.

## Почему пустой practice-корпус = UNVERIFIED, а не CLEAN

`artifacts/corpus/official-unverified/finetune/cpt_practice.jsonl` сейчас пуст
(0 записей). Пустой файл не доказывает отсутствие утечки practice-данных: он
означает, что проверяемый набор не задан / не собран. Поэтому статус не может
быть CLEAN «по отсутствию данных» — только UNVERIFIED, пока нет проверяемого
манифеста и непустого набора.

## Формат training manifest

`data/manifest/training_manifest.json` (формат `courtdraft-training-manifest/v1`)
содержит только факты о файлах:

- `train_files[]`: `path`, `sha256`, `records`, `purpose`;
- `eval_sets[]`: `path`, `sha256`, `records`;
- `gold_sets[]`: `path`, `sha256`, `records`;
- `contamination_status`, `checked_at`, `tool_version`.

SHA-256 и число записей считаются по реальным файлам скриптом.

## Как обновлять

Из каталога `backend/` (или с указанием путей):

```powershell
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\check_contamination.py `
  --train ..\artifacts\corpus\official-unverified\finetune\cpt_laws.jsonl `
  --train ..\artifacts\corpus\official-unverified\finetune\cpt_practice.jsonl `
  --eval  ..\artifacts\corpus\official-unverified\rag\laws.jsonl `
  --eval  ..\artifacts\corpus\official-unverified\rag\practice.jsonl `
  --manifest ..\data\manifest\training_manifest.json `
  --write-manifest ..\data\manifest\training_manifest.json
```

Первый запуск без существующего manifest даёт `status=UNVERIFIED` (fail-closed),
но пишет manifest и показывает фактическое сравнение (`comparison_status` и
`overlaps`). Повторный запуск с существующим manifest даёт фактический
fail-closed статус по доказательству.

Коды возврата: `0` = CLEAN, `3` = CONTAMINATED, `4` = UNVERIFIED, `2` = ошибка
входных данных.

## Ограничения

- Проверка текстовая/по source locator; она не ловит семантический пересказ.
- Для gold-наборов в формате JSONL (факты с `span.quote`) сравнивается цитата.
- Результат действителен только для тех файлов, которые перечислены в manifest.
  Новый train/eval файл = обновить manifest и перезапустить проверку.
