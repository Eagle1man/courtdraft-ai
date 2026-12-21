# Пробелы корпуса норм (законодательство)

Дата проверки: 2026-12-11 (по фактическому состоянию `artifacts/corpus/official-unverified/rag/laws.jsonl`).

Проверка выполнена скриптом `backend/scripts/law_coverage.py` (без сети, только чтение корпуса).

## Что проверялось

Корпус: `artifacts/corpus/official-unverified/rag/laws.jsonl` (JSONL, 1 запись = статья/часть нормы).

Критичные нормы вынесены в константу `CRITICAL_NORMS` в `backend/scripts/law_coverage.py` и сгруппированы по отраслям:

- **ГК РФ** (заём, проценты, неосновательное обогащение, расходы): 98, 131, 132, 333, 395, 807, 809, 810.
- **ГПК РФ** (решение суда, форма/содержание иска, расходы): 194, 195, 196, 197, 198, 199.
- **УК РФ** (составы из реестра/типовых сценариев): 111, 158, 159.
- **УПК РФ** (приговор, `norm_basis` шаблона `criminal_judgment`): 297, 299, 302, 304, 305, 307, 308, 309, 310.

Список не расширялся «похожими» нормами: только нормы из задачи/шаблонов/реестров.

## Фактическое покрытие
## Фактическое покрытие

Итого в корпусе: **2820 строк** (проверено `law_coverage.py`, 2026-12-11).

| Кодекс в корпусе | Строк | Уникальных статей | Источник |
|---|---:|---:|---|
| ГК РФ | 1544 | 1544 | локальная выгрузка пользователя (RTF, ГАРАНТ) |
| ГПК РФ | 499 | 499 | локальная выгрузка пользователя (ODT, ГАРАНТ) |
| УК РФ | 352 | 352 | `uk-upk-2026-11-27.jsonl` (actual.pravo.gov.ru) |
| УПК РФ | 425 | 425 | `uk-upk-2026-11-27.jsonl` (actual.pravo.gov.ru) |

Критичные нормы: **покрыто 26 / 26, пробелов 0**.

### Важно про редакции ГК/ГПК

- ГК и ГПК добавлены из локальной выгрузки пользователя, а не из
  постатейного официального источника. Поэтому у них `edition` =
  «Локальная выгрузка из файла пользователя (ГАРАНТ), требует проверки
  редакции специалистом», `effective_from=2026-03-01` — это дата снимка,
  а не подтверждённая редакция статьи.
- `source_url` у ГК/ГПК — общий `https://pravo.gov.ru/`, без постатейного
  локатора. Для юридически значимой ссылки нужен официальный источник с
  проверкой редакции (см. «Что осталось»).
- В тексте ГК встречаются редакционные пометки ГАРАНТ о том, что пункт
  изменён («Пункт 1 изменен с …»). Это не норма, а метаданные; они не
  удаляются, чтобы не терять сведения об изменениях.
- Утратившие силу статьи ГПК (ст. 379–391, 435) пропущены: нормативного
  текста у них нет, а `import_laws.py` не принимает заглушки.

## Что осталось (осознанно не сделано)

1. **Реестры ГК/ГПК** (`artifacts/corpus/official-unverified/registry/*.json`)
   не собраны: импорт выполнен без `--registry`. Поэтому постатейная сверка
   `title`/`edition` с реестром для ГК/ГПК сейчас не выполняется.
2. **Официальный постатейный источник** для ГК/ГПК не подключён: нет
   `source_url` на конкретную статью и подтверждённой редакции. Нужна
   официальная выгрузка (pravo.gov.ru) или сверка с ней специалистом.
3. **`actual.pravo.gov.ru`** не входит в allowlist `import_laws.py`
   (`pravo.gov.ru`, `publication.pravo.gov.ru`, `vsrf.ru`), поэтому
   переиспользовать URL из УК/УПК для ГК/ГПК нельзя без решения по
   allowlist.

## Как воспроизвести

```powershell
cd D:\courtdraft-ai-t1079\backend

# ГК (RTF) и ГПК (ODT) -> staging JSONL
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\convert_gk_rtf_to_jsonl.py `
  --input "<ГК РФ .rtf>" --output ..\artifacts\corpus\official-unverified\staging\gk_rf.jsonl `
  --report ..\artifacts\corpus\official-unverified\staging\gk_convert_report.json
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\convert_gpk_odt_to_jsonl.py `
  --input "<ГПК РФ .odt>" --output ..\artifacts\corpus\official-unverified\staging\gpk_rf.jsonl `
  --report ..\artifacts\corpus\official-unverified\staging\gpk_convert_report.json

# Импорт в корпус (без --registry: реестров ГК/ГПК нет)
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\import_laws.py `
  --input ..\artifacts\corpus\official-unverified\staging\gk_rf.jsonl `
  --corpus ..\artifacts\corpus\official-unverified\rag\laws.jsonl
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\import_laws.py `
  --input ..\artifacts\corpus\official-unverified\staging\gpk_rf.jsonl `
  --corpus ..\artifacts\corpus\official-unverified\rag\laws.jsonl

# Переиндексация legal_laws (локальный Qdrant) и покрытие
$env:QDRANT_MODE='local'; $env:QDRANT_PATH='data/qdrant/civil'
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\rebuild_laws_index.py --mode local --recreate --verify
D:\courtdraft-ai\backend\.venv\Scripts\python.exe scripts\law_coverage.py --json
```

Код возврата `law_coverage.py`: `0` — все критичные нормы покрыты; `3` — есть пробелы; `2` — ошибка входа.

## Обновление 2026-12-12

Факт-срез по коду и данным (без переимпорта):

- `artifacts/corpus/official-unverified/rag/laws.jsonl`: **2820** записей (строк JSONL). Разбивка по `code`: ГК — 1544, ГПК — 499, УК — 352, УПК — 425 (проверено чтением файла).
- ГК/ГПК импортированы из локальной выгрузки пользователя (ГАРАНТ): ГК — RTF (`Гражданский кодекс Российской Федерации ГК РФ части первая вторая третья и четве.rtf`), ГПК — ODT (`Гражданский процессуальный кодекс Российской Федерации от 14 ноября 2002 г N 138.odt`). Это зафиксировано в `source.file` записей и в конвертерах `backend/scripts/convert_gk_rtf_to_jsonl.py`, `backend/scripts/convert_gpk_odt_to_jsonl.py`.
- Поля provenance у ГК/ГПК (по конвертерам и выборке записей): `edition` = «Локальная выгрузка из файла пользователя (ГАРАНТ), требует проверки редакции специалистом»; `source_url` = `https://pravo.gov.ru/` (общий URL портала, не постатейный локатор); `effective_from` = `2026-03-01`, `effective_to` = `null` (дата снимка выгрузки, не подтверждённая редакция статьи).
- Allowlist источников в `backend/scripts/import_laws.py` (`ALLOWED_SOURCE_HOSTS`): `pravo.gov.ru`, `publication.pravo.gov.ru`, `vsrf.ru`. Хост `actual.pravo.gov.ru` (и другие поддомены/хосты вне allowlist) не допускаются валидатором (`invalid:source_host`) — поэтому постатейный официальный источник для ГК/ГПК не собран импортом.
- Следствие: корпус пригоден для RAG-поиска, но не является официально подтверждённым по редакции и по постатейному источнику; маркер «требует проверки редакции специалистом» сохраняется у записей ГК/ГПК.
- Для снятия ограничения нужно: получить постатейные официальные ссылки на разрешённом хосте (или осознанно расширить allowlist в `backend/scripts/import_laws.py`), подтвердить редакцию на дату релевантного события, перезаполнить `effective_from`/`effective_to` и повторить импорт; при необходимости собрать реестры ГК/ГПК и импортировать с `--registry`.
