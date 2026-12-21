# CKB Legacy Backfill Dry-Run (synthetic fixture)

Дата проверки: 2026-12-06  
Скрипт: `backend/scripts/ckb_backfill_dry_run.py`  
Тест: `backend/tests/test_ckb_backfill_dry_run.py`  
Фикстура: `backend/tests/fixtures/ckb_pipeline/minimal_case.json`

## Что делает

Dry-run harness загружает synthetic legacy case fixture в **временную SQLite БД** (`tempfile`), прогоняет существующий `run_ckb_build(...)` (детерминированный CKB build pipeline, read-only по legacy данным), собирает отчёт и удаляет temp DB после завершения.

- Production DB/файлы не используются.
- CKB publish/wiki publish не вызывается.
- Pipeline запускается в режиме `build_only` (как в существующем build pipeline).
- Никаких изменений storage/pipeline/production-кода.

## Что проверено

Прогон на `minimal_case.json` (1 case, 1 document, 2 pages, без spans/facts/events):

- Загрузка фикстуры в temp SQLite: OK.
- Первый запуск `run_ckb_build`: `reused_existing_build=false`.
- Созданы CKB rows: `documents=1`, `versions=1`, `canonical_texts=1`, `build_runs=1`.
- Hashes/fingerprint присутствуют:
  - `source_text_hash=2268c7a1fcbfd2507ca5f00f643960d4a5e097ef4a477c4663a9965af41dc6e6`
  - `canonical_text_hash=605d2a77e0cec6dc05788b3593592817cf74542875ddeb383716cdc56226f02f`
  - `canonical_text_version=ckb_canonical_v1:605d2a7...`
  - `input_snapshot_hash=8a543252b873948b...`
- Spans/assertions/events/questions/mappings в minimal fixture: `0` (ожидаемо, в фикстуре нет legacy spans/facts/events).
- Idempotency повторного запуска (тот же case, тот же `idempotency_key`): `same_build_run_id=true`, `same_input_snapshot_hash=true`, `same_counts=true`, `second_reused_existing_build=true`.
- Case isolation: отдельный control-case в той же temp DB не получил CKB rows (`versions/spans/assertions/events/mappings/build_runs=0`).

Fail-closed тест (`backend/tests/test_ckb_backfill_dry_run.py`): synthetic case с 2 плохими legacy spans (неверный quote + out-of-bounds offsets).

- `spans_total=2`
- `spans_verified=0`
- `spans_invalid + spans_unverified + spans_ambiguous = 2`
- Idempotency и case isolation также выполняются.

## Команды проверки

```powershell
cd backend
python -m pytest tests/test_ckb_backfill_dry_run.py -q
python -m ruff check scripts/ckb_backfill_dry_run.py tests/test_ckb_backfill_dry_run.py
python scripts/ckb_backfill_dry_run.py --fixture tests/fixtures/ckb_pipeline/minimal_case.json
```

Фактический результат: `3 passed`, `ruff: All checks passed!`, dry-run JSON отчёт сформирован.

## Ограничения

- Harness использует только synthetic fixture и временную SQLite БД; это не proof для real DB/real cases.
- Проверяется существующий `run_ckb_build` (projection pipeline), а не отдельный production backfill job с checkpoint/resume/rollback по mappings на реальной БД.
- Минимальная фикстура не покрывает реальные drift-кейсы из аудита (truncated quote до 2000, duplicate quote ambiguity, OCR bbox/no-bbox, missing pages, text.find drift, cross-document conflicts, partial failure/resume).
- Отчёт содержит UUID и hashes, но не содержит тексты документов/quotes; при расширении отчёта нельзя добавлять PII/сырой текст дела.
- Скрипт не делает schema migration, не пишет mapping-rollback артефакты для production и не валидирует legacy snapshots по реальному case_id.
- Результат не означает готовность CKB к publish/shadow/prod exposure.

## Что нельзя применять к real DB без D-013/owner

- Нельзя запускать этот harness как реальный backfill на production/shared DB.
- Нельзя применять import/apply к real DB без owner decision D-013 (production-like/shadow readiness) и без прохождения D-011/D-014/D-015 gates.
- Нельзя трактовать dry-run как разрешение на publish CKB wiki, включение feature flag, dual-write, или запись CKB IDs обратно в legacy таблицы.
- Перед любым real DB apply нужны: утверждённый scope (P0-A/B/C only по умолчанию), dry-run отчёт на целевых case_id, plan rollback по mappings, case-scope authz/PII-safe audit, и отдельное owner approval.
