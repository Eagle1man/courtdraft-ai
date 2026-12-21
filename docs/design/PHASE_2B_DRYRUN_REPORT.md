# PHASE 2B — Dry-run стенд (evidence links backfill)

Дата: 2026-12-05  
Контур: локальный стенд на временной SQLite БД (не `data/cases/courtdraft.db`).

## Цель

Проверить безопасный dry-run/apply сценарий для `scripts/backfill_evidence_links.py` на контролируемом наборе данных:
- часть фактов связана через `CaseFact.evidence_span_ids` (ID-match);
- часть фактов связана только через `legacy_source.quote` (quote fallback);
- есть контролируемые негативные случаи (ambiguous quote, missing span id).

## Созданные артефакты

- `scripts/seed_phase2b_stand.py` — создаёт временную SQLite БД стенда и печатает JSON-summary.
- `backend/tests/test_phase2b_stand_dryrun.py` — pytest-сценарий: seed -> dry-run -> apply -> повторный apply.
- `docs/design/PHASE_2B_DRYRUN_REPORT.md` — этот отчёт.

Реальная БД проекта `data/cases/courtdraft.db` не использовалась и не изменялась.

## Данные стенда (synthetic/PII-safe)

Сид создаёт:
- 1 case (`STAND-2B-001`)
- 4 evidence spans
- 4 facts:
  - `id_match`: `evidence_span_ids=[span_a]` + quote -> ожидается `linked_id_match`
  - `quote_exact`: `evidence_span_ids=[]`, quote совпадает со span_b -> ожидается `linked_exact`
  - `quote_ambiguous`: `evidence_span_ids=[]`, quote совпадает с двумя span -> ожидается `ambiguous_quote_match` (без линка)
  - `missing_span_id`: `evidence_span_ids=[несуществующий UUID]`, quote отсутствует -> ожидается `unresolved_span_ids` (без линка)

Команда сида (пример):

```powershell
$py = 'C:\Users\diorl\AppData\Local\Programs\Python\Python314\python.exe'
& $py .\scripts\seed_phase2b_stand.py --db-path $env:TEMP\phase2b_stand_manual\stand.db --force
```

Фактический summary сида (пример запуска):

```json
{
  "case_number": "STAND-2B-001",
  "counts": {
    "cases": 1,
    "spans": 4,
    "facts": 4,
    "facts_with_evidence_span_ids": 2,
    "facts_with_quote_only": 2
  }
}
```

## Команды backfill (фактический прогон)

Использовалась временная БД:
`sqlite+aiosqlite:///C:/Users/diorl/AppData/Local/Temp/phase2b_stand_manual/stand.db`

```powershell
$py = 'C:\Users\diorl\AppData\Local\Programs\Python\Python314\python.exe'
$env:DATABASE_URL = 'sqlite+aiosqlite:///C:/Users/diorl/AppData/Local/Temp/phase2b_stand_manual/stand.db'
$caseId = '<case_id из seed summary>'

# 1) Dry-run (по умолчанию безопасный режим)
& $py .\scripts\backfill_evidence_links.py --dry-run --case-id $caseId --limit 100

# 2) Apply
& $py .\scripts\backfill_evidence_links.py --apply --case-id $caseId --limit 100

# 3) Повторный apply (проверка идемпотентности)
& $py .\scripts\backfill_evidence_links.py --apply --case-id $caseId --limit 100
```

## Результаты

### 1. Dry-run

Exit code: `0`

Лог/summary:
- `mode=dry-run`
- `dry-run: no DB writes/commits will be performed`
- `BACKFILL_SUMMARY {'scanned_facts': 4, 'facts_with_id_candidates': 1, 'facts_with_fallback_quote': 2, 'linked_new': 2, 'skipped_existing': 0, 'invalid_span_ids': 0, 'missing_span_ids': 1, 'ambiguous': 1, 'unresolved': 1, 'not_found': 0, 'errors': 0, 'batches': 1, 'cases_touched': 1, 'reasons': {'ambiguous_quote_match': 1, 'linked_exact': 1, 'linked_id_match': 1, 'missing_span_id': 1, 'unresolved_span_ids': 1}}`

Проверка эффекта:
- `case_fact_evidence_links` до/после dry-run: `0 -> 0` (проверено тестом).

### 2. Apply

Exit code: `0`

`BACKFILL_SUMMARY ... linked_new=2, skipped_existing=0, ambiguous=1, unresolved=1, errors=0 ...`

Проверка эффекта:
- `case_fact_evidence_links`: `0 -> 2`
- Созданы ровно ожидаемые связи:
  - `fact_id_match -> span_a` (`quote_match_status=id_match`)
  - `fact_quote_exact -> span_b` (`quote_match_status=exact`)
- Ambiguous/missing не создали линков (остались в counters/reasons).

### 3. Повторный apply (идемпотентность)

Exit code: `0`

`BACKFILL_SUMMARY ... linked_new=0, skipped_existing=2, ambiguous=1, unresolved=1, errors=0 ...`

Проверка эффекта:
- `case_fact_evidence_links`: осталось `2`
- Набор связей не изменился (сравнение по `(fact_id, evidence_span_id, quote_match_status)` в тесте).

## Автотест

Команда:

```powershell
cd backend
C:\Users\diorl\AppData\Local\Programs\Python\Python314\python.exe -m pytest tests/test_phase2b_stand_dryrun.py -v
```

Результат:
- `3 passed, 17 warnings in 9.38s`
- warnings: сторонний `DeprecationWarning` из `langsmith` (`asyncio.iscoroutinefunction`) на Python 3.14; к коду стенда/backfill не относится.

## Ограничения

- Стенд проверен только на **SQLite** (временный файл, схема через `create_all`).
- **Postgres pending**: dry-run/apply на PostgreSQL не запускался в этом стенде (нет подтверждённого DSN/окружения в рамках задачи).
- Backfill по quote работает детерминированно только для контролируемых случаев; ambiguous/missing остаются unresolved/ambiguous (это ожидаемое fail-closed поведение).
- Скрипт backfill печатает summary как Python-dict repr (не JSON); тест парсит это безопасно (`json.loads` + fallback `ast.literal_eval`).
- Стенд не проверяет runtime dual-write/feature flags/ingestion интеграцию целиком — только backfill dry-run/apply/idempotency.
