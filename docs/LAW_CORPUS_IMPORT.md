# Импорт официальных норм в корпус (offline)

Инструмент: `backend/scripts/import_laws.py`.

Назначение: безопасно пополнить `artifacts/corpus/official-unverified/rag/laws.jsonl`
готовыми официальными выгрузками (в первую очередь ГК РФ и ГПК РФ), чтобы закрыть
пробелы покрытия, которые фиксирует `law_coverage.py`.

Инструмент работает **только локально** и **ничего не скачивает**.

## Что инструмент делает

- читает входной JSONL/JSON с записями норм;
- валидирует обязательные поля, код, даты, источник, текст;
- проверяет дубликаты (во входе и в уже существующем корпусе);
- при `--registry` сверяет `title`/`edition` с реестром;
- по умолчанию добавляет принятые записи в `laws.jsonl` атомарно (temp + replace);
- пишет JSON-отчёт без текстов норм.

## Что инструмент НЕ делает

- **не скачивает** нормы из сети и не обращается к внешним API;
- **не генерирует и не переписывает** тексты норм;
- **не снимает** статус `official-unverified` и не повышает юридический статус источника;
- **не строит** векторный индекс автоматически;
- **не меняет** существующие записи корпуса (только добавляет новые валидные записи);
- не удаляет/не перезаписывает реестры в `artifacts/corpus/official-unverified/registry/`.

Если официального текста/редакции нет или данные не проходят проверку — запись
отклоняется. Это ожидаемое поведение: лучше честный пробел, чем неподтверждённая норма.

## Откуда брать официальные выгрузки

Использовать только официальные источники и только вручную подготовленные выгрузки:

- портал правовой информации: `https://pravo.gov.ru` / `https://publication.pravo.gov.ru`
  (официальная публикация правовых актов; для кодексов — проверять актуальную редакцию);
- Верховный Суд РФ: `https://vsrf.ru` (только материалы, опубликованные на официальном сайте).

Для каждой записи нужно сохранить происхождение (`source_url` на разрешённый хост или
`source.locator` внутри выгрузки), дату редакции/действия и название статьи.

Не использовать неофициальные зеркала/агрегаторы как источник текста нормы для импорта
в этот корпус.

## Формат входа

Поддерживаются:

- `.jsonl` — один JSON-объект на строку;
- `.json` — массив объектов, либо объект реестра вида `{ "code": "...", "articles": [...] }`.

### Обязательные поля (rag/плоская запись)

| Поле | Требование |
|---|---|
| `code` | Код из allowlist: `ГК`, `ГПК`, `УК`, `УПК`, `СК`, `КАС`, `АПК`, `ТК`, `НК` |
| `article` | Номер статьи (непустой) |
| `text` | Текст нормы (непустой, не плейсхолдер, без HTML, без prompt injection) |
| `title` | Название статьи |
| `effective_from` | ISO-дата (`YYYY-MM-DD`), не в будущем |
| `effective_to` | ISO-дата или `null`; если дата — не раньше `effective_from` |
| `part` | Часть/пункт (строка), по умолчанию `""` |
| источник | `source_url` (https, хост из allowlist) **или** `source.locator` |

Дополнительно рекомендуется: `edition`, `source.file`, `source.sha256`.

Пример JSONL-записи:

```json
{"code":"ГК","article":"395","part":"","title":"Ответственность за неисполнение денежного обязательства","text":"...официальный текст...","edition":"ред. 2024-01-01","effective_from":"2024-01-01","effective_to":null,"source_url":"https://pravo.gov.ru/proxy/ips/?docbody=&nd=102000000","source":{"file":"gk_rf.txt","locator":"art:395","sha256":"..."}}
```

## Правила валидации

- **Код**: только allowlist (`ГК, ГПК, УК, УПК, СК, КАС, АПК, ТК, НК`).
- **Даты**: `effective_from` — валидная ISO-дата, не в будущем; `effective_to` — `null`
  или ISO-дата не раньше `effective_from`.
- **Текст**: непустой, не плейсхолдер (`TODO`, `TBD`, `текст отсутствует` и т.п.),
  без HTML-тегов/сущностей, без признаков prompt injection.
- **Источник**: `source_url` только `https` и только хост из allowlist
  (`pravo.gov.ru`, `publication.pravo.gov.ru`, `vsrf.ru`); либо непустой `source.locator`.
- **Дедуп**: ключ `code + article + part + effective_from + edition`.
  Повтор во входе или уже существующая запись в корпусе -> `duplicate`.
- **Реестр** (`--registry`): для записи должна быть найдена статья в реестре,
  `title` и `edition` должны совпасть (нормализация пробелов/регистра).

Отклонённые записи не записываются в корпус; в отчёте фиксируются только
`code`, `article`, `reason` (без текста нормы).

## Команды

Запускать из `backend/` (или с корректным `sys.path` проекта):

```powershell
cd D:\courtdraft-ai-t1079\backend

# Проверка без записи (dry-run)
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\import_laws.py `
  --input D:\data\gk_official.jsonl `
  --corpus ..\artifacts\corpus\official-unverified\rag\laws.jsonl `
  --registry ..\artifacts\corpus\official-unverified\registry `
  --dry-run `
  --report ..\artifacts\import_laws_report.json `
  --json

# Реальный импорт (атомарная запись)
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\import_laws.py `
  --input D:\data\gk_official.jsonl `
  --corpus ..\artifacts\corpus\official-unverified\rag\laws.jsonl `
  --registry ..\artifacts\corpus\official-unverified\registry `
  --report ..\artifacts\import_laws_report.json
```

Коды возврата:

- `0` — нет отклонённых записей;
- `3` — есть отклонённые записи (отчёт содержит причины);
- `2` — ошибка входа/формата/чтения (корпус не меняется).

`--dry-run` никогда не пишет в корпус и не создаёт temp-файл корпуса.

## После импорта: индекс и проверка покрытия

1. Проверить покрытие критичных норм:

```powershell
cd D:\courtdraft-ai-t1079\backend
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\law_coverage.py --json
```

Ожидание: для добавленных статей `present=true`, `gaps_count` уменьшается.

2. Перестроить/обновить корпусный индекс по обычному пайплайну проекта
   (использовать существующий скрипт сборки индекса, без сетевых загрузок):

```powershell
cd D:\courtdraft-ai-t1079
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\build_corpus_index.py
```

Конкретные параметры сборки индекса зависят от окружения; перед запуском сверить
аргументы `scripts/build_corpus_index.py --help`.

3. Зафиксировать provenance/отчёт импорта рядом с артефактами корпуса (без текстов норм)
   и не менять `official-unverified` статус до отдельной юридической верификации.
