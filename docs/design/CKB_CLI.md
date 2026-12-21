# CKB CLI — контракт (design)

Статус: **design-only (GATE 2 PASS, GATE 3 не закрыт)**.  
Дата: 2026-06-12.  
Область: CLI-контракт для Case Knowledge Base / Wiki (`CKB`). Документ не вводит код, не подключает production wiring и не меняет runtime.

## Основание

Прочитано (источники фактов):
- `docs/audit/CKB_API_CLI_AUDIT.md` — конвенции API/CLI, auth/isolation/rate-limit риски, proposal для CKB.
- `docs/architecture/CKB_GATE2_DECISION.md` — PASS design с обязательными условиями; `ACTIVE` запрещён; D-011/D-013 BLOCKED/NEEDS_OWNER.
- `docs/architecture.md` §4 «Проблемы текущей машины...» — ограничения среды (8 GB RAM, CPU-only, local-only, без Docker/Postgres по умолчанию); влияет на лимиты/батчи CLI.
- `backend/scripts/demo.py`, `backend/scripts/*` (паттерны argparse/asyncio/exit code), `scripts/*.ps1` (паттерны проверок/health).
- `scripts/ckb_benchmark.py` — **уже существует** skeleton A/B/C (offline, manifest-driven, без production evaluator и без claims о реальных метриках CKB).
- `docs/design/FEATURE_FLAGS.md`, `docs/design/RUNTIME_ENABLEMENT_PLAN.md`, `docs/design/DB_ROLLOUT_POLICY.md` — default OFF, staged rollout, backup/rollback discipline.
- `docs/design/PHASE_2B_IMPLEMENTATION_PLAN.md` (паттерн dry-run/apply/idempotency/summary для backfill CLI).

Попытка прочитать «spec §11.1/§11.2»: в `docs/` найден `Док-ция-CourtDraft-AI.docx` (имя в выводе PowerShell искажено) и `docs/PLAN_ICEMAN_TZ_100.md`/`docs/audit/TZ_COVERAGE.md`; читаемого markdown-текста разделов §11.1/§11.2 в репозитории не обнаружено. Контракт ниже выведен из GATE2/API-CLI audit/архитектурных ограничений и явно помечает UNKNOWN там, где нужен текст исходного ТЗ.

## 1. Цель CLI

CKB CLI — локальный операторский/инженерный интерфейс для controlled build/query/preview/benchmark/validate/publish/rollback CKB **внутри одного case**. CLI не заменяет продуктовый API и не является production control plane.

Разрешённая роль (до отдельных owner decisions): internal/local diagnostics, reproducible build, offline benchmark skeleton, manual preview evidence.

## 2. Глобальные инварианты (обязательные)

1. **Local-only.** Никаких cloud/remote LLM/API вызовов. Уважать `ALLOW_CLOUD_LLM=false`, `EGRESS_MODE=local_only`, локальные provider settings.
2. **No secrets/PII.** Не печатать токены, `DATABASE_URL` с паролем, содержимое документов, персональные данные, сырой текст доказательств в логах/JSON по умолчанию. В логах/JSON — только IDs, хэши, счётчики, статусы, пути к локальным артефактам, коды ошибок.
3. **Case scope обязателен.** Любая команда работает в scope `--case-id <uuid>` (или явного локального manifest с case_id). Глобальные операции по всем делам запрещены по умолчанию; batch только через явный `--case-list <file>` и только для offline/internal команд, где это безопасно.
4. **Feature flag / mode gate.** Если `CASE_KNOWLEDGE_WIKI_ENABLED=false` (default), команды, которые читают/пишут CKB runtime state, завершаются с кодом `BLOCKED_BY_FLAG` без side effects (кроме `--help`/`status --config-only` где применимо). `ACTIVE` режим запрещён.
5. **No production wiring side effects.** CLI не регистрирует роуты, не включает флаги, не меняет default profile, не публикует в production snapshot.
6. **No generic render.** CLI не вызывает generic render/export pathway для формирования CKB evidence. Evidence preview использует только CKB-owned projection.
7. **Idempotency.** Повторный запуск с теми же входами не должен создавать дубликаты facts/assertions/events/links/snapshots без явного `--force`/новой build version. Повторный `publish` того же валидного snapshot — no-op.
8. **Dry-run по умолчанию для мутаций.** Команды с записью поддерживают `--dry-run`; фактическая запись только при явном `--apply`/`--execute` (для publish/rollback — отдельные explicit флаги).
9. **Resource limits.** Учитывать 8 GB RAM/CPU-only: `--limit`, `--max-docs`, `--max-chars`, `--batch-size`, `--timeout-seconds` имеют безопасные defaults.
10. **Fail-closed.** Missing case, missing canonical text, missing hash/page map, ambiguous anchor, unknown mode, cross-case reference, missing feature flag => ошибка/blocked, не silent fallback.

## 3. Расположение и naming (контракт)

Предлагаемая раскладка (HYPOTHESIS, согласована с существующим паттерном):
- `backend/scripts/ckb_build.py`
- `backend/scripts/ckb_status.py`
- `backend/scripts/ckb_query.py`
- `backend/scripts/ckb_preview.py`
- `backend/scripts/ckb_validate.py`
- `scripts/ckb_benchmark.py` — **уже есть** (skeleton). Не ломать текущий offline/manifest контракт; расширять обратно совместимо.
- `backend/scripts/ckb_publish.py` (или `ckb_publish.py --action publish|rollback`, но раздельные команды предпочтительнее для fail-closed UX).

Единая обёртка `ckb <subcommand>` может быть добавлена позже; до GATE 3 не обязательна. Контракт ниже описывает команды как логические subcommands.

## 4. Общие флаги

| Флаг | Тип | Default | Применение | Примечание |
|---|---|---:|---|---|
| `--case-id UUID` | string | required для case-команд | build/status/query/preview/validate/publish/rollback | Обязательный scope. |
| `--db-url URL` | string | из env `DATABASE_URL` | все DB-команды | Не печатать в выводе; маскировать пароль. |
| `--mode {off,build_only,shadow,manual_preview}` | enum | `build_only` для build/validate, `manual_preview` для preview | build/preview/query | `active` запрещён (hard error). |
| `--dry-run` | bool | true для мутаций | build/validate/publish/rollback | Никаких DB writes/commits/publication side effects. |
| `--apply` / `--execute` | bool | false | build/materialize мутации | Явное подтверждение записи. Для publish/rollback использовать `--execute --confirm <token>` (см. ниже). |
| `--limit N` | int | 100 | query/preview | Максимум возвращаемых items. |
| `--max-docs N` | int | 50 | build/validate | Ограничение документов case. |
| `--max-chars N` | int | профайл/setting | build | Ограничение текста на документ/чанк. |
| `--batch-size N` | int | 10 | build/backfill-like ops | Контроль RAM/CPU. |
| `--timeout-seconds N` | int | 300 | build/query/validate | Локальный timeout процесса. |
| `--version-id ID` | string | latest eligible | query/preview/validate/publish/rollback | Явная версия build/snapshot. |
| `--format {json,text}` | enum | `json` | все | Машиночитаемый JSON по умолчанию. |
| `--output PATH` | path | stdout | все | Пишет JSON/summary в файл; путь должен быть локальным. |
| `--quiet` | bool | false | все | Подавляет прогресс, оставляет итоговый JSON. |
| `--verbose` | bool | false | все | Диагностика без PII/секретов/сырого текста. |
| `--no-color` | bool | true in non-tty | text mode | Стабильный CI/pipe вывод. |
| `--force` | bool | false | build/publish | Только для безопасных explicit сценариев; не обходит валидацию. |
| `--actor TEXT` | string | `local-cli` | мутирующие команды | Идентификатор оператора для audit record; не PII по умолчанию. |

## 5. Контракт команд

### 5.1 `ckb build`

Назначение: построить CKB build/snapshot для одного case (ingest/index/extract/verify/materialize candidate) в режиме `BUILD_ONLY`/`SHADOW` по design.

Команда:
```text
ckb build --case-id <uuid> [--mode build_only|shadow] [--dry-run|--apply]
          [--max-docs N] [--max-chars N] [--batch-size N]
          [--version-id <id>] [--force] [--format json]
```

Поведение:
- Проверяет feature flag, mode != `active`, доступность локальной DB, существование case.
- Считает входной fingerprint (case_id + document versions/hashes + config profile + extractor version).
- `--dry-run` (default): не пишет в БД, возвращает план (что будет создано/переиспользовано).
- `--apply`: создаёт/переиспользует build record; пишет только CKB-owned tables/artifacts; публикует **не** делает (кроме отдельной publish команды).
- Idempotency: тот же fingerprint + та же версия extractor/profile => `status=noop`, существующий `build_id/version_id`.
- `--force` разрешает новый build при том же case, но не разрешает cross-case mix, не отключает verify и не включает `ACTIVE`.

Выход JSON (минимум):
```json
{
  "command": "ckb.build",
  "status": "ok|noop|blocked|error",
  "case_id": "uuid",
  "mode": "build_only",
  "dry_run": true,
  "build_id": "uuid|null",
  "version_id": "string|null",
  "fingerprint": "sha256:...",
  "stats": {"documents_seen": 0, "documents_processed": 0, "facts": 0, "events": 0, "gaps": 0, "conflicts": 0},
  "warnings": [],
  "errors": []
}
```

Exit codes: `0` ok/noop, `2` usage/config, `3` blocked by flag/mode/policy, `4` not found, `5` validation failed, `6` partial/failed build.

### 5.2 `ckb status`

Назначение: показать состояние CKB для case (feature gate, последний build, published snapshot, validation/publish readiness).

Команда:
```text
ckb status --case-id <uuid> [--version-id <id>] [--format json]
```

Поведение:
- Read-only. Не создаёт build.
- Показывает: config gate, effective mode, latest build status, latest validated build, published snapshot (если есть), counts, last error code (без PII).
- Если flag OFF — возвращает `status=blocked`/`feature_enabled=false` с понятным `reason`, exit `3` (или `0` с `--config-only`; см. UNKNOWN).

Выход JSON (минимум):
```json
{
  "command": "ckb.status",
  "status": "ok|blocked|error",
  "case_id": "uuid",
  "feature_enabled": false,
  "mode": "off",
  "latest_build": {"build_id": null, "version_id": null, "state": "NONE"},
  "published_snapshot": null,
  "readiness": {"can_query": false, "can_preview": false, "can_publish": false},
  "warnings": [],
  "errors": []
}
```

Exit codes: `0` ok, `2` usage, `3` blocked by flag/mode, `4` case not found, `6` internal/read error.

### 5.3 `ckb query`

Назначение: выполнить локальный read-only запрос к CKB snapshot/build для одного case и вернуть evidence candidates с provenance.

Команда:
```text
ckb query --case-id <uuid> --query "<text>" [--version-id <id>]
          [--mode shadow|manual_preview] [--limit N] [--format json]
```

Поведение:
- Read-only. Не мутирует DB.
- Требует существующий eligible snapshot/build (обычно validated/published по mode policy; до GATE 3 — только internal/shadow/manual_preview).
- `--query` не логируется в raw виде по умолчанию; в JSON/log — `query_hash` и длина. `--verbose` может печатать нормализованный запрос только в локальный stdout, не в audit/log file (HYPOTHESIS, требует security review).
- Ответ содержит только provenance references (`document_id`, `version_id`, `source_span_id`, `page`, offsets/anchor ids, hash) и безопасные excerpts/snippets только если явно разрешено `--include-snippets` (default OFF) и после PII policy review; по умолчанию snippets отсутствуют.

Выход JSON (минимум):
```json
{
  "command": "ckb.query",
  "status": "ok|blocked|error",
  "case_id": "uuid",
  "version_id": "string",
  "query_hash": "sha256:...",
  "limit": 10,
  "items": [
    {
      "rank": 1,
      "score": 0.0,
      "source": "ckb",
      "document_id": "uuid",
      "source_span_id": "string",
      "page": 1,
      "provenance": {"hash": "sha256:...", "anchor_id": "..."}
    }
  ],
  "warnings": [],
  "errors": []
}
```

Exit codes: `0` ok (включая пустой результат), `2` usage, `3` blocked, `4` case/snapshot not found, `5` invalid query/mode, `6` runtime error.

### 5.4 `ckb preview`

Назначение: собрать human-review preview evidence pack для case/version (manual review only).

Команда:
```text
ckb preview --case-id <uuid> [--version-id <id>] [--limit N]
            [--dry-run|--apply] [--output <path>] [--format json]
```

Поведение:
- Default `--dry-run`: формирует preview в памяти/в stdout, не сохраняет артефакт.
- `--apply`: сохраняет локальный артефакт в разрешённый локальный путь (`data/ckb_previews/<case_id>/...` или явно заданный `--output` внутри repo/data dir); не публикует.
- Preview **не** использует generic render. Только CKB-owned read model/adapter.
- Никакого auto-approval, no truth finalization.

Выход JSON: метаданные preview (`preview_id`, `case_id`, `version_id`, `item_count`, `artifact_path|null`, `pii_redacted=true`).

Exit codes: как у query/build по классу ошибки.

### 5.5 `ckb benchmark`

Назначение: offline A/B/C benchmark skeleton (RAG vs CKB vs deterministic merge).

Фактическое состояние: `scripts/ckb_benchmark.py` уже существует (manifest-driven, fixture provider / DI). Он **не** измеряет реальное качество CKB и не трогает production evaluator/gold.

Команда (текущий/целевой совместимый контракт):
```text
python scripts/ckb_benchmark.py --manifest <path.json> --mode A|B|C|all
  [--rag-results <path.json>] [--ckb-results <path.json>]
  [--output <path.json>] [--fail-on-invalid] [--format json]
```

Поведение:
- Offline only. Никаких сетевых вызовов, никаких production endpoints.
- Входы — локальные manifest/results JSON. Case IDs берутся из manifest; cross-case смешение в одном candidate/result запрещено (валидатор уже это подразумевает).
- Результат помечается как `status=HYPOTHESIS` / skeleton, если нет реального CKB pipeline.
- Не обновляет gold labels, не публикует метрики как credibility claim.

Выход JSON: версия manifest/result, mode(s), per-case metrics stubs, `blocked_claims`/warnings о D-012.

Exit codes: `0` success, `2` invalid args/manifest, `5` validation error when `--fail-on-invalid`, `6` runtime error.

### 5.6 `ckb validate`

Назначение: проверить build/snapshot на инварианты P0-A/B/C/G перед preview/publish.

Команда:
```text
ckb validate --case-id <uuid> [--version-id <id>] [--dry-run] [--format json]
```

Проверки (fail-closed):
- case scope / no cross-case refs;
- canonical text hash/page map present;
- source spans/anchors resolve to canonical text;
- no unresolved conflicts/questions blocking publish;
- no `ACTIVE`/production wiring flags;
- no auto-approved truth transitions;
- provenance completeness;
- version/snapshot integrity.

Выход JSON:
```json
{
  "command": "ckb.validate",
  "status": "ok|failed|blocked",
  "case_id": "uuid",
  "version_id": "string",
  "checks": [{"name": "canonical_hash", "status": "pass|fail|warn", "code": "..."}],
  "publish_allowed": false,
  "errors": []
}
```

Exit codes: `0` all required checks passed, `3` blocked by flag/mode, `4` not found, `5` validation failed, `6` runtime error.

### 5.7 `ckb publish`

Назначение: атомарно пометить **уже валидированный** internal snapshot как published для разрешённого non-production режима (manual preview/shadow read model) по publish protocol.

Команда:
```text
ckb publish --case-id <uuid> --version-id <id> --execute --confirm PUBLISH_<case_id>_<version_id>
            [--mode manual_preview] [--format json]
```

Поведение:
- **Запрещено по умолчанию.** Требует: feature enabled, mode in {`manual_preview`} (HYPOTHESIS; `shadow` read publish только по owner decision), D-011/D-013 не нарушены, `ckb validate` pass, explicit confirm token.
- `--dry-run` показывает план публикации без записи.
- No-op если target version уже CURRENT published.
- Никогда не включает `ACTIVE`, не трогает production router/wiring, не публикует unresolved facts/conflicts.

Exit codes: `0` published/noop, `2` bad args/missing confirm, `3` blocked by policy/flag/mode/D-011/D-013, `4` not found, `5` validation not passed, `6` publish transaction error.

### 5.8 `ckb rollback`

Назначение: откатить CURRENT published snapshot на предыдущий валидный published snapshot для того же case.

Команда:
```text
ckb rollback --case-id <uuid> --to-version-id <id> --execute --confirm ROLLBACK_<case_id>_<version_id>
             [--format json]
```

Поведение:
- Только внутри того же case.
- Target version должна существовать, быть validated/published-eligible и принадлежать тому же case.
- Dry-run показывает текущий и целевой snapshot.
- Если нет безопасного target — fail-closed (`5`/`4`).
- Rollback не удаляет audit/history; только переключает CURRENT pointer по publish protocol.

Exit codes: `0` rolled back/noop, `2` bad args/missing confirm, `3` blocked, `4` not found, `5` unsafe target, `6` transaction error.

## 6. Exit codes (единый контракт)

| Code | Имя | Значение |
|---:|---|---|
| 0 | `OK` | Успех или безопасный no-op/idempotent result. |
| 2 | `USAGE_ERROR` | Неверные аргументы/конфиг/неизвестный mode. |
| 3 | `BLOCKED_BY_POLICY` | Feature flag OFF, `ACTIVE` запрещён, D-011/D-013 блок, missing explicit confirm, production wiring guard. |
| 4 | `NOT_FOUND` | Case/build/version/snapshot/manifest не найден. |
| 5 | `VALIDATION_FAILED` | Нарушены инварианты данных/провенанса/case-scope/publish preconditions. |
| 6 | `RUNTIME_ERROR` | DB/IO/внутренняя ошибка выполнения. |
| 7 | `PARTIAL` | Зарезервировано: частичный build (`PARTIAL`) создан, но есть non-fatal issues; требует review. Не использовать до явной поддержки в коде. |

Примечание: `scripts/ckb_benchmark.py` сейчас использует более простой стиль (`BenchmarkError` => non-zero). При расширении сохранить обратную совместимость и документировать mapping.

## 7. JSON output контракт

Все команды поддерживают `--format json` (default). Общий envelope:

```json
{
  "schema_version": "ckb.cli.v1",
  "command": "ckb.<name>",
  "status": "ok|noop|blocked|failed|partial|error",
  "exit_code": 0,
  "ts": "2026-06-12T00:00:00Z",
  "case_id": "uuid|null",
  "version_id": "string|null",
  "dry_run": true,
  "warnings": [],
  "errors": [{"code": "...", "message": "...", "details": {}}]
}
```

Правила:
- stdout = один JSON объект (или JSON Lines только для `--stream`, если будет добавлен позже; по умолчанию не использовать).
- stderr = только диагностические сообщения при `--verbose`; не дублировать secrets/PII.
- `errors[].details` не содержит raw document text, PII, secrets.
- Пути в output — локальные/относительные или безопасные абсолютные; не раскрывать temp secrets.

## 8. Idempotency и состояние

| Команда | Идемпотентность |
|---|---|
| `build --dry-run` | Полностью идемпотентна, no writes. |
| `build --apply` | Идемпотентна по fingerprint (`case + doc versions + profile + extractor version`): повтор => `noop` + existing build/version. `--force` создаёт новый build только с новым build_id/version и audit reason. |
| `status/query/preview --dry-run` | Read-only/noop. |
| `preview --apply` | Идемпотентна по `(case_id, version_id, preview_profile)` при фиксированном output path policy; повтор => тот же artifact или новый immutable artifact с детерминированным именем. |
| `validate` | Read-only; может записывать validation report только при явном `--apply-report` (не в MVP контракте). |
| `publish` | Повтор того же `CURRENT` version => `noop`. Другой version требует validate pass и transaction. |
| `rollback` | Повтор rollback на уже `CURRENT` target => `noop`. |

CKB status model (design target): `QUEUED|RUNNING|PARTIAL|VALIDATING|PUBLISHED|FAILED|CANCELLED`.  
Mapping к существующей job-модели (`PENDING/RUNNING/DONE/FAILED`) допустим только через adapter/отдельный CKB status endpoint; не менять semantics существующих draft/facts jobs (см. R2 в audit).

## 9. Security / privacy / ops ограничения

- **AuthZ модель CLI:** локальный операторский контур. CLI не обходит RBAC приложения; при работе через service/repo layer использует тот же case-scope check. Для shared/LAN exposure CLI-операции, вызывающие API, подчиняются D-011.
- **Case isolation:** запрет cross-case reads/writes/merge/export; любая найденная cross-case ссылка => `VALIDATION_FAILED`.
- **No PII/secrets:** redaction по умолчанию; не выводить `query` raw, snippets, document text, evidence quote text, bearer tokens, DB passwords.
- **Local-only:** no cloud LLM, no remote legal sources, no telemetry.
- **Resource safety:** дефолтные лимиты для 8 GB CPU-only; большие кейсы обрабатывать батчами.
- **Audit:** мутирующие команды пишут audit record (actor, case_id, version_id, command, dry_run/apply, result, error_code) без PII.

## 10. Что запрещено (явно)

- `mode=ACTIVE` / любой флаг или команда, активирующая CKB в продуктовый runtime.
- Production wiring: регистрация CKB router, включение в default runtime profile, использование CKB как mandatory step в `DraftService`/RAG/evaluator/orchestrator.
- Generic render/export для CKB evidence/preview.
- Авто-merge/auto-truth/auto-approve конфликтов или фактов.
- Public/shared/LAN exposure CKB endpoints/CLI HTTP wrappers до D-011.
- Production-like shadow ops до D-013.
- Облачные вызовы, передача документов/PII наружу.
- Cross-case операции без явного offline-safe batch контракта.

## 11. BLOCKED / owner decisions

| ID | Статус | Влияние на CLI |
|---|---|---|
| D-011 | NEEDS_OWNER/BLOCKED for exposure | `build/status/query/preview/validate` допустимы только internal/local; publish/rollback и любой HTTP exposure на shared/LAN запрещены до решения. |
| D-012 | NEEDS_OWNER | `ckb benchmark` остаётся skeleton; нельзя публиковать credibility claims/quality uplift без approved protocol. |
| D-013 | NEEDS_OWNER/BLOCKED | Production-like shadow ops запрещены; shadow только локальный/internal, не как ops-контур. |
| D-014 | BLOCKED | Любой non-single-user exposure запрещён. |
| D-015 | BLOCKED | Markdown-as-source и auto-publish unresolved facts запрещены. |
| GATE 3 | NOT PASSED | P0-A..G code closure отсутствует; команды mutating/publish/rollback остаются design-only до реализации и тестов. |

## 12. Примеры

Примеры иллюстрируют контракт. До GATE 3/P0-A..G команды могут быть не реализованы; текущий реализованный артефакт — только `scripts/ckb_benchmark.py` (skeleton).

### 12.1 Build (dry-run, затем apply)

```powershell
$py = '.\.venv\Scripts\python.exe'
$env:PYTHONPATH = (Resolve-Path .\backend).Path
$env:CASE_KNOWLEDGE_WIKI_ENABLED = 'false'  # default: команда должна вернуть BLOCKED_BY_POLICY

# Dry-run (no DB writes)
& $py .\backend\scripts\ckb_build.py --case-id 11111111-1111-1111-1111-111111111111 --mode build_only --dry-run --format json

# Apply только после review dry-run и при включённом локальном флаге
$env:CASE_KNOWLEDGE_WIKI_ENABLED = 'true'
& $py .\backend\scripts\ckb_build.py --case-id 11111111-1111-1111-1111-111111111111 --mode build_only --apply --max-docs 50 --batch-size 10 --format json

# Повтор того же apply => noop (тот же fingerprint/version)
& $py .\backend\scripts\ckb_build.py --case-id 11111111-1111-1111-1111-111111111111 --mode build_only --apply --format json
```

Ожидаемый результат:
- dry-run: `exit 0`, `dry_run=true`, `build_id=null` или плановый ID, без writes.
- apply: `exit 0`, `status=ok|noop`, `version_id` задан.
- при `CASE_KNOWLEDGE_WIKI_ENABLED=false`: `exit 3`, `status=blocked`, `errors[0].code=FEATURE_DISABLED`.

### 12.2 Status / Query / Preview

```powershell
# Status (read-only)
& $py .\backend\scripts\ckb_status.py --case-id 11111111-1111-1111-1111-111111111111 --format json

# Query (read-only, no raw query in logs; JSON содержит query_hash)
& $py .\backend\scripts\ckb_query.py --case-id 11111111-1111-1111-1111-111111111111 `
  --query "какие доказательства подтверждают дату передачи?" `
  --mode manual_preview --version-id <version_id> --limit 10 --format json

# Preview (dry-run по умолчанию; generic render запрещён)
& $py .\backend\scripts\ckb_preview.py --case-id 11111111-1111-1111-1111-111111111111 `
  --version-id <version_id> --dry-run --format json
```

Ожидаемый результат:
- `status` без published/validated snapshot для query/preview => `exit 4` или `5` (по контракту), не silent empty success с fabricated data.
- query JSON содержит provenance references, но не сырой текст документов/PII.

### 12.3 Validate / Publish / Rollback (internal-only)

```powershell
# Validate
& $py .\backend\scripts\ckb_validate.py --case-id 11111111-1111-1111-1111-111111111111 --version-id <version_id> --format json

# Publish (design-only until GATE 3 + owner decisions; explicit confirm required)
& $py .\backend\scripts\ckb_publish.py --case-id 11111111-1111-1111-1111-111111111111 `
  --version-id <version_id> --dry-run --format json

& $py .\backend\scripts\ckb_publish.py --case-id 11111111-1111-1111-1111-111111111111 `
  --version-id <version_id> --execute --confirm PUBLISH_11111111-1111-1111-1111-111111111111_<version_id> --format json

# Rollback
& $py .\backend\scripts\ckb_rollback.py --case-id 11111111-1111-1111-1111-111111111111 `
  --to-version-id <previous_version_id> --execute --confirm ROLLBACK_11111111-1111-1111-1111-111111111111_<previous_version_id> --format json
```

Ожидаемый результат:
- без `--execute --confirm ...` мутация не выполняется.
- при D-011/D-013 не снятых или mode не разрешён: `exit 3 BLOCKED_BY_POLICY`.
- при невалидированном snapshot: `exit 5 VALIDATION_FAILED`.

### 12.4 Benchmark (существующий skeleton)

```powershell
# Реально существующая команда (offline skeleton)
& $py .\scripts\ckb_benchmark.py --manifest .\benchmarks\ckb_manifest.json --mode all `
  --rag-results .\benchmarks\rag_results.json --ckb-results .\benchmarks\ckb_results.json `
  --output .\benchmarks\ckb_bench_result.json --fail-on-invalid
```

Ожидаемый результат:
- exit `0` при валидном manifest/results; exit `2/5` при invalid input.
- JSON содержит режимы A/B/C и metric stubs; не содержит claims о production quality.
- Никаких production evaluator/gold mutations.

## 13. Риски

| Риск | Влияние | Митигация в контракте |
|---|---|---|
| Case isolation drift (существует в части API) | Утечка данных между делами | `--case-id` обязателен; deny-by-default case check; cross-case refs => validation fail; no global dump. |
| PII/secret leakage через CLI output | Нарушение local-only/PII правил | JSON по умолчанию без raw text/snippets/query; маскирование DB URL; audit без PII. |
| Случайная активация в runtime | Поведение продукта меняется до GATE 3 | feature flag OFF; mode `active` запрещён; publish/rollback blocked by policy; no router wiring. |
| D-011/D-013 нарушение через «удобный» CLI | Shared/LAN exposure / production-like shadow ops | internal/local only; explicit owner-decision gate; no HTTP wrapper. |
| Несовместимость со статус-моделью jobs | Путаница операторов/сломанный polling | отдельный CKB status enum + adapter mapping; не переиспользовать draft job semantics без явного слоя. |
| Дубли build/snapshot | Рост БД, неоднозначный CURRENT | fingerprint idempotency; no-op publish/rollback; explicit `--force`. |
| 8 GB CPU/RAM перегруз | Зависание/ошибки на больших делах | `--max-docs/--max-chars/--batch-size/--timeout-seconds`, safe defaults, batching. |
| Benchmark credibility overclaim (D-012) | Ложная уверенность в качестве | skeleton/offline only; warnings/blocked_claims; no production evaluator/gold changes. |
| Generic render/unsafe preview | Неконтролируемый экспорт evidence | preview только через CKB-owned projection; generic render запрещён. |
| Неполная реализация P0-A..G | Некорректные provenance/anchors/publish | validate fail-closed; mutating commands blocked until GATE 3 closure. |

## 14. UNKNOWN / требуется подтверждение

1. **Spec §11.1/§11.2 текст не подтверждён в читаемом md.** В репозитории есть `docs/PLAN_ICEMAN_TZ_100.md`, `docs/audit/TZ_COVERAGE.md` и docx ТЗ; точные формулировки §11.1/§11.2 не извлечены (docx бинарный, имя в shell искажено). Нужно сверить финальные имена команд/формат вывода с исходным ТЗ.
2. **Официальный CLI entrypoint.** Сейчас паттерн — отдельные `python backend/scripts/*.py` и `python scripts/*.py`. Нужен ли единый `python -m app.ckb`/`ckb` console_script — UNKNOWN.
3. **CKB DB schema/publish tables.** До реализации SUBAGENT 7/P0-A/C/D нет подтверждённых таблиц/репозиториев; `build_id/version_id/snapshot_id` в контракте — design placeholders.
4. **Status storage.** Нужен ли отдельный CKB status endpoint/таблица или адаптер поверх `JobRecord` — UNKNOWN (audit рекомендует не ломать существующий job contract).
5. **`CANCELLED` операция.** В текущем jobs API отмена не подтверждена; включать ли `ckb cancel` в GATE 3 — UNKNOWN.
6. **Read policy для local mode.** Точная политика доступа для read-only query/preview в `AUTH_MODE=local/off` при shared machine не унифицирована в существующих routes; для CKB нужен единый case-access guard.
7. **Preview snippets.** Можно ли показывать текстовые excerpts в preview после redaction — UNKNOWN; по умолчанию запрещено.
8. **Publish/rollback в non-single-user контуре.** Блокировано D-011/D-014 до owner decision.

## 15. Критерий готовности контракта к реализации (pre-GATE 3)

- Подтверждены имена команд/флагов с owner/TZ.
- Зафиксирован enum статусов и mapping к job model.
- Согласован case-access guard (reuse `can_access_case`/central helper).
- Определён формат audit record без PII.
- P0-A..G закрыты кодом и тестами.
- D-011/D-013 решены до любого exposure/publish beyond local internal.
