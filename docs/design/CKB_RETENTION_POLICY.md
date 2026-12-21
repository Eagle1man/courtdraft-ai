# CKB Retention / Deletion / Backup Policy (design-only)

Дата: 2026-12-06  
Статус: **DRAFT (design-only, no code)**  
Область: `docs/design/CKB_RETENTION_POLICY.md` только. Код/миграции/конфиги/данные/скрипты не менялись. Git/сеть не использовались.

## 0. Основание и evidence

| Источник | Что подтверждено |
|---|---|
| `docs/architecture/CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md` (§2.1, §2A P0-A..P0-G, §4, §5, §10) | DB — SSOT; Markdown — derived/materialized; append-only history; публикация атомарная (`CURRENT` pointer + DB commit); case isolation/authz deny-by-default; OFF by default; `ACTIVE` запрещён. |
| `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md` (§2.3, §3.0, §8, §10, §12A, §13 D-013) | Append-only/supersession; version/canonical text SSOT; build/version manifests; D-013 (`backup/retention/RPO-RTO`) = NEEDS_OWNER, блокирует production-like shadow operation. |
| `docs/operations/CKB_OPERATIONS_AUDIT.md` | Нет backup/restore/runbook/retention/log rotation/CURRENT/checksum verification/orphan cleanup; case delete не чистит Qdrant/derived artifacts; audit JSONL растёт без ротации. |
| `docs/audit/CKB_STORAGE_AUDIT.md` | Replace-for-case разрушает историю (несовместимо с CKB truth); `jobs`/ingestion имеют lease/retry; нужен append-only + supersession для CKB. |
| `docs/security/CKB_SECURITY_AUDIT.md` (C3/C9/B3) | Audit не case-scoped; logs/manifests не должны содержать PII/текст документов; backup/restore практики вне runtime-кода не формализованы. |
| `backend/app/services/case_service.py` (`delete_case`) | Удаляет запись дела в DB (`CaseRepository.delete`) и пишет `case.deleted` в DB audit; комментарий подтверждает cascade на дочерние строки и `SET NULL` для audit_entries. |
| `backend/app/storage/case_files.py` (`save_original`, `resolve`, `delete_case_files`, `storage_summary`) | Originals хранятся в `storage_dir/originals/<case_id>/...`; `delete_case_files` рекурсивно удаляет каталог дела; retention/cleanup механизма нет. |
| `backend/app/api/routes/cases.py` (`delete_case`) | Текущий порядок: DB delete + audit -> `delete_case_files()`; Qdrant/vectors/derived artifacts не очищаются. |
| `scripts/*` (`start.ps1`, `stop.ps1`, `health.ps1`, `install.ps1`, `migration_smoke.py`, `postgres_smoke.py`) | Есть start/stop/health и migration smoke; backup/restore/retention scripts отсутствуют. |

Ограничение по spec: внешний `COURTDRAFT_CASE_KNOWLEDGE_WIKI_OPENCODE_SPEC.md` в репозитории не найден (подтверждено CKB_LEGAL_RISK_DECISIONS.md). Точные формулировки spec §2/§14/§21 в этой сессии не верифицированы по оригиналу; политика ниже опирается на подтверждённые ограничения AGENTS.md, CKB architecture/data contract и аудиты. Это **UNKNOWN** для буквального цитирования spec, но не блокирует design-only policy.

## 1. Принципы (обязательные)

1. **DB = source of truth; Markdown/Wiki = derived/materialized.** Удаление derived view не удаляет источник истины; восстановление derived view должно быть воспроизводимо из DB + source spans.
2. **Append-only для CKB truth/history.** Нельзя физически удалять/перезаписывать опубликованные исторические строки CKB: assertions/events/conflicts/questions/publications/build manifests/version mappings/audit decisions.
3. **Case isolation.** Любое удаление/экспорт/backup/restore выполняется в границах `case_id` (или явно как системная операция с audit).
4. **Local-only + PII-minimal.** Никакого облака. В логах/аудите/бэкап-манифестах — IDs, статусы, hash, counts, timestamps, correlation IDs; без текста документов и PII.
5. **No silent loss of evidence.** Нельзя удалять originals/source spans/evidence links, если на них ссылаются активные или исторические CKB records, legal-review/export artifacts, или действует legal hold.
6. **D-013 gate.** Конкретные production-like RPO/RTO, расписание backup, topology worker/DB, retention сроки для shared/LAN/prod-like эксплуатации, автоматический GC и restore drills **не активируются** до owner decision D-013.

## 2. Retention matrix (design policy)

| Класс данных | SSOT/derived | Default retention (design) | Удалять можно | Удалять нельзя | Условия / примечания |
|---|---|---|---|---|---|
| Originals (`storage_dir/originals/<case_id>/...`) | Source evidence files (input) | До явного удаления case или окончания согласованного срока хранения case; минимум до истечения legal hold/export/review потребности. | Да, только при case hard-delete после проверок (см. §3) или по утверждённой case-retention policy. | Нельзя удалять при active legal hold, open review/export, или если есть неперепривязанные CKB records без альтернативного source snapshot. | Сейчас удаляются `delete_case_files()`. Перед hard-delete нужен preflight (см. §3.2). |
| Primary DB case data (`cases`, documents, chunks, trace/facts/events/disputes/participants, jobs states) | SSOT | По политике хранения дела. | Да, при case hard-delete (DB cascade) после проверок. | Нельзя частично удалять rows, от которых зависит целостность case history, кроме штатного replace-for-case в существующих non-CKB контурах до миграции на CKB contract. | Для CKB-truth replace-for-case запрещён (CKB_STORAGE_AUDIT). |
| DB audit entries (`audit_entries`) | SSOT audit metadata | Дольше/не короче срока хранения case; рекомендуемый default: retain indefinitely locally или до отдельного compliance decision (D-013/D-010). | Только после отдельной compliance-approved purge policy (не реализовано). | Нельзя удалять как часть обычного case delete. | Сейчас case delete пишет `case.deleted`, а FK становится `SET NULL` — это допустимо как минимальный след; массовый purge без policy запрещён. |
| Audit JSONL chain (`data/audit/audit.jsonl`) | SSOT operational audit log | Append-only, retain indefinitely until owner-approved rotation/archive policy. | Только архивирование/ротация с сохранением hash-chain проверяемости (future, D-013). | Нельзя truncate/ad-hoc edit; нельзя удалять записи, нужные для расследования/chain verification. | Сейчас нет ротации (OPS AUDIT). Любая ротация должна сохранять `prev_hash` continuity. |
| CKB DB records (`ckb_*` manifests/builds/versions/assertions/events/questions/conflicts/mappings/source spans) | SSOT | История хранится append-only. | Физическое удаление только при case hard-delete всей case DB (если нет legal hold) или при вручную утверждённой аварийной процедуре восстановления. | Нельзя удалять отдельные historical/superseded/rejected/rolled_back rows. Нельзя «чистить историю» для упрощения UI. | Logical delete/supersession only. |
| CKB published wiki snapshots (`data/ckb/<case_id>/snapshots/<wiki_version_id>/...`) | Derived/materialized | Хранить минимум: текущий published (`CURRENT`) + предыдущий rollback snapshot + snapshots, на которые есть audit/export references. | GC разрешён только для orphan/staged/неопубликованных/просроченных по policy snapshots после проверок (§5). | Нельзя удалять `CURRENT`, последний валидный published, предыдущий rollback target, и любой snapshot, на который ссылается export/audit/legal hold. | D-013 нужен для auto-GC schedule и объёмных лимитов. |
| CKB staging dirs (`.../.staging/<wiki_build_id>/`) | Derived temporary | Короткий TTL (design default: 7–30 дней) после failed/abandoned build; 0 после успешной публикации кроме диагностики. | Да, после quarantine window и если build не referenced as current/published. | Нельзя удалять staging активного build/lock. | Нужен reconcile job (future). |
| CKB build logs/manifests (metadata) | SSOT operational metadata | Retain with case/build history; минимум как у CKB DB history. | Только вместе с case hard-delete/approved purge. | Нельзя удалять published/rolled_back build manifests, нужные для provenance. | Логи без PII. |
| CKB questions/gaps | SSOT review metadata | Retain append-only; открытые вопросы не удалять до resolution/supersession. | Только logical close/answer/supersede. | Нельзя физически удалять unresolved/blocking questions. | Unresolved questions block dependent publication (P0-G). |
| Benchmark artifacts (A/B/C runs, reports, manifests) | Derived evaluation artifacts | Хранить для воспроизводимости baseline/сравнения; default: минимум до следующего принятого baseline + 1 предыдущий (или по D-013). | Да, если есть воспроизводимый manifest+hash и artifact не является единственным evidence accepted benchmark. | Нельзя удалять артефакты, на которые ссылается accepted gate/report без замены. Нельзя удалять/переписывать gold source-of-truth. | Metadata only, no PII/raw case text outside approved sanitized fixtures. |
| Qdrant vectors/index (`memory/local/server`) | Derived index | Rebuildable; retain пока существует case/index. | Да, при case delete, reindex, rebuild, corruption recovery. | Нельзя удалять без возможности rebuild, если индекс требуется для active workflow; нельзя оставлять orphan vectors после case hard-delete. | Сейчас delete path не чистит Qdrant (GAP). |
| Runs/traces (`data/runs`) | Derived diagnostics | Короткий TTL по D-013 (design default: 30–90 дней) при условии отсутствия PII. | Да, по TTL/size budget после scrub/review. | Нельзя хранить PII/document text; нельзя удалять runs, pinned к active incident/legal hold. | Текущее содержимое/формат UNKNOWN. |
| App/script logs (`backend/.logs/*`, `.logs/*`, stdout) | Derived diagnostics | Короткий TTL (design default: 14–30 дней) + rotation. | Да, по rotation. | Нельзя писать PII/document text; нельзя удалять до завершения active incident window без копии. | Сейчас ротации нет. |
| Response cache / temp files | Derived | TTL/size-bounded. | Да, свободно при rebuild/restart. | Нельзя кешировать PII-bearing payloads beyond policy. | File cache path optional (`RESPONSE_CACHE_PATH`). |
| Backup archives/manifests | Derived copies of SSOT+selected derived | По D-013; минимум 1 last-known-good + 1 previous (design). | Старые backup sets по retention window. | Нельзя удалять последний успешный проверенный backup set. | Backup manifest must include checksums and component list. |

## 3. Case deletion policy

### 3.1 Current state (CONFIRMED)

Текущий `DELETE /api/cases/{id}` (`backend/app/api/routes/cases.py`):
1. Проверяет существование case.
2. Вызывает `CaseService.delete_case()` — пишет `case.deleted` в DB audit и удаляет case row (cascade на дочерние таблицы по FK).
3. Вызывает `delete_case_files()` — удаляет `storage_dir/originals/<case_id>`.
4. Возвращает 204.

Gaps (CONFIRMED): не чистит Qdrant vectors, не чистит derived caches/runs/CKB snapshots/wiki publication pointers, не учитывает legal hold/export/active jobs, не проверяет внешние индексы.

### 3.2 Target case deletion contract (design)

#### Delete modes

| Mode | Когда допустим | Поведение |
|---|---|---|
| **Soft-delete / archive (preferred future)** | Обычная операционная «уборка» без юридического уничтожения. | Case помечается archived/deleted_in_ui, новые writes/jobs блокируются, originals/indexes/snapshots сохраняются до retention window. *Не реализовано; требует schema/API decision.* |
| **Hard-delete (destructive)** | Явный admin action после проверок; no legal hold. | Удаляет DB case graph + originals + derived indexes/snapshots/caches для case. Исторический audit trail остаётся как metadata event без PII. |

До появления soft-delete текущий hard-delete считается **операционно рискованным** и должен использоваться только в dev/single-user сценариях или после ручного preflight.

#### Hard-delete preflight (mandatory design)

Перед удалением case:
- Проверить authz (admin/owner per D-011; deny-by-default).
- Проверить `legal_hold=false` (future field/process; пока UNKNOWN — manual confirmation required).
- Проверить отсутствие active jobs: draft/facts/document_ingestion/CKB build/publish for case.
- Зафиксировать delete manifest (metadata only): `case_id`, `case_number`, actor, timestamp, counts (docs/originals/vectors/snapshots), reason, confirmation token.
- Экспортировать/подтвердить отсутствие необходимости export (см. §4.2).

#### Hard-delete execution order (target)

1. **Quiesce**: запретить новые writes/jobs для case; дождаться завершения/отмены active jobs.
2. **Audit intent**: append `case.delete_requested` (metadata).
3. **Derived indexes**: удалить Qdrant points/vectors по `case_id` для всех case-scoped collections (documents/evidence/CKB shadow indexes). Capability уже есть (`VectorStore.delete_by_case`), но route её не вызывает — это gap.
4. **Derived CKB artifacts**: удалить/квартировать `data/ckb/<case_id>/` snapshots/staging/manifests (derived). Если snapshot referenced by external export, требуется explicit confirmation.
5. **Originals**: удалить `storage_dir/originals/<case_id>/`.
6. **DB transaction**: удалить case row; каскады очищают case-scoped rows. `audit_entries.case_id` становится NULL, но событие остаётся.
7. **Caches/runs/temp**: best-effort purge case-keyed entries (если появятся).
8. **Audit completion**: append `case.deleted` (metadata only, no PII). Если DB row удалён, completion event пишется в file audit chain; DB audit entry может отсутствовать по design текущей схемы — acceptable only if file audit event recorded.

#### Failure semantics

- Если шаг 3/4/6 fail: вернуть ошибку, не считать case удалённым; повторяемый cleanup job должен быть idempotent.
- Если DB удалён, а FS/Qdrant cleanup fail: состояние = **partial delete**; создать incident + retryable cleanup record. Нельзя молча игнорировать.
- Нельзя удалять audit trail для «маскировки» partial delete.

## 4. Legal hold and export

### 4.1 Legal hold (design)

Legal hold — manual administrative state, блокирующий destructive actions.

| Scope | Effect |
|---|---|
| Case hold | Запрещает hard-delete case, originals, CKB snapshots, Qdrant cleanup, audit purge, backup pruning for that case. |
| Document/version hold | Запрещает удаление конкретного original/version/span mapping. |
| Snapshot/build hold | Запрещает GC published/staged snapshot/build manifest. |
| Audit/legal review hold | Запрещает rotation/purge logs/runs/benchmark artifacts referenced by incident/review. |

Минимальные поля (future): `hold_id`, `case_id`, optional `document_id/wiki_version_id/build_id`, `reason`, `created_by`, `created_at`, `released_at`, `status`. До реализации — процессный контроль (manual checklist) и D-013/D-010/D-011 decision.

### 4.2 Export before delete

Перед hard-delete или по запросу review/export:
- Экспортировать case metadata + document manifest + verification/audit references (metadata only) и, если разрешено policy, originals.
- Для CKB: экспортировать published manifest, page index, checksums, `wiki_version_id`, source_span refs; Markdown snapshot экспортируется как derived package вместе с manifest.
- Export package must include: export timestamp, actor, case_id, schema/component versions, checksums, PII warning, and «НЕ ЯВЛЯЕТСЯ СУДЕБНЫМ АКТОМ» where user-visible.
- Экспорт не создаёт новую SSOT; imported copies помечаются как export artifacts.

## 5. CKB snapshot GC / rollback retention

### 5.1 What cannot be GC'ed

Нельзя удалять:
- текущий `CURRENT` published snapshot;
- последний DB-committed published version;
- предыдущий rollback target (N-1 published/validated rollback-safe snapshot);
- любой snapshot/version, на который ссылается audit/export/legal hold/benchmark acceptance record;
- build manifests/history rows, нужные для provenance/supersession chain.

### 5.2 What can be GC'ed (future, controlled)

Можно удалять только при отсутствии hold/reference:
- `.staging/*` после failed/cancelled/expired build quarantine window;
- orphan snapshots not referenced by DB version rows (after reconcile);
- old published snapshots beyond retention window, если сохранены `CURRENT` + rollback target + required audit references;
- local rebuildable derived indexes/caches.

### 5.3 GC algorithm (design)

1. Reconcile DB `ckb_wiki_versions`/CURRENT pointer/FS snapshot dirs.
2. Build keep-set: current, previous rollback, hold-referenced, export-referenced, audit-pinned, acceptance-pinned.
3. Mark candidates (staged/orphan/expired) — no delete yet.
4. Quarantine window (D-013; design default 7 days).
5. Delete candidates with audit metadata event (`ckb.snapshot_gc_deleted`, counts/hashes only).
6. Verify CURRENT and rollback target readable.

D-013 required for: auto-schedule, quotas, multi-worker lock, shared storage, restore interaction.

## 6. Backup / restore / RPO-RTO (options)

### 6.1 Backup scope

Минимальный согласованный backup set для case/CKB контура:

| Component | Must include | Notes |
|---|---|---|
| Primary DB | SQLite file + WAL/SHM consistent copy, or PostgreSQL dump/snapshot | Для SQLite нужен согласованный snapshot (service quiesced/checkpoint). |
| Originals | `storage_dir/originals/` | Source evidence; largest PII surface. |
| Qdrant local index | `qdrant_path/` when `QDRANT_MODE=local` | Rebuildable, но backup ускоряет restore; memory mode не backupable. |
| Audit JSONL | `data/audit/audit.jsonl` (+ chain continuity) | Append-only metadata. |
| CKB snapshots/manifests | `data/ckb/<case_id>/snapshots` + manifest/index files | Derived but needed for fast restore/rollback. |
| Config/secrets metadata | `.env`/secret refs outside git, schema version, code revision | Secrets not in git; store separately. |
| Runs/cache | Optional | Usually exclude; include only for incident/debug with PII review. |

### 6.2 RPO/RTO options (decision table)

| Option | RPO (design target) | RTO (design target) | Complexity | Requires D-013 | Notes |
|---|---:|---:|---|---|---|
| **O0 Dev/manual (current realistic)** | 24h–∞ (no guarantee) | hours/manual | Low | No for dev-only; Yes for any promise | Manual copy after stop; no drills. Acceptable only for local dev. |
| **O1 Local scheduled file backups** | 24h | 1–4h | Low/Med | Yes | Nightly quiesced backup of DB+originals+audit+qdrant+ckb snapshots; weekly restore smoke. |
| **O2 Local frequent snapshots + WAL-safe DB** | 1–4h | 30–120 min | Med | Yes | Frequent file snapshots; PostgreSQL preferred for prod-like. Requires documented restore drill. |
| **O3 Production-like managed DB + object/file backup** | <=15–60 min | <=60 min | High | Yes | Out of current local-only scope; only after topology/auth/isolation decisions. |

**Policy:** до D-013 система не заявляет production-like RPO/RTO. Документированные числа выше — options, not commitments.

### 6.3 Restore procedure (design minimum)

1. Stop API/workers/writes.
2. Restore DB to target revision-compatible state.
3. Restore originals, audit JSONL, Qdrant local data (or rebuild), CKB snapshot dirs.
4. Verify config/env/paths/versions; run Alembic compatibility check (`alembic current`, smoke).
5. Reconcile DB CURRENT vs filesystem CURRENT; prefer DB-committed published version.
6. Verify `/api/health`, `/api/ready`, case/document open, source span resolution, CKB CURRENT readability, audit chain verify.
7. Record restore manifest (timestamp, source backup, operator, checksums, outcome).

### 6.4 Backup/restore integrity

- Backup manifest: component paths, sizes, SHA-256 checksums, created_at, code revision, Alembic head/current, DB dialect.
- Restore drill: periodic (D-013) on clean environment; log pass/fail.
- No restore from untrusted/unchecked backup without checksum verification.

## 7. PII / log retention

- **Запрещено в logs/audit/manifests/run artifacts:** текст документов, PII, prompts/responses с пользовательскими данными, сырые excerpts сверх безопасного policy-reviewed минимума (по умолчанию не хранить).
- **Audit DB/JSONL:** metadata only (actor, role, action, case_id, run_id/build_id/wiki_version_id, status, hashes/counts/timestamps). Retain append-only.
- **Operational logs:** only technical events/errors; rotate and purge by TTL/size (D-013). При инциденте — копия до разбора, затем обычный TTL.
- **Runs/traces/cache:** считать потенциально PII-bearing до доказанного scrub; default short TTL, no external export.
- **Backup media:** содержит PII из originals/DB и должен храниться локально с теми же ограничениями доступа, что и primary data. Не копировать в облако.
- **Debug/exports:** only with explicit human action and local destination; include PII warning.

## 8. Что нельзя удалять (explicit)

| Нельзя удалять | Почему | Допустимое действие |
|---|---|---|
| CKB historical/superseded/rejected/rolled_back DB rows | Append-only history, auditability, rollback, provenance (P0-D/P0-G, §2.3 contract). | Создать новую запись с `superseded_by`/status change. |
| Published manifest/build records, referenced by `CURRENT` or audit/export | Воспроизводимость и объяснимость публикации. | Supersede/publish new version. |
| `CURRENT` published snapshot и его DB current row | Активный read path. | Атомарная публикация нового CURRENT с rollback chain. |
| N-1 rollback-safe snapshot | Восстановление после плохой публикации. | GC только после появления нового подтверждённого rollback target. |
| Unresolved questions/gaps, blocking publication | P0-G fail-closed. | Resolve/defer/supersede логически. |
| Audit chain events / audit_entries metadata | Юридически значимый/операционный след; hash chain integrity. | Append corrective event; archive only by approved policy preserving chain. |
| Legal-hold scoped originals/snapshots/backups/logs | Риск уничтожения evidence. | Release hold explicitly, then follow policy. |
| Accepted benchmark/gold artifacts referenced by reports | Воспроизводимость оценки. | Версионировать новым artifact set. |

## 9. Что требует D-013 (explicit)

D-013 (NEEDS_OWNER) блокирует production-like shadow operation и должен определить:

1. **Deploy topology:** in-process vs separate CKB build/query worker, single-node vs multi-process, lock owner for publish/GC.
2. **Backup schedule and scope:** что именно входит в обязательный backup set, частота, storage location, encryption-at-rest/operator access.
3. **RPO/RTO commitments:** выбор O0/O1/O2/O3, допустимая потеря данных, окно восстановления.
4. **Restore drills:** периодичность, ответственный, критерий успешности.
5. **Retention windows:** originals, DB, audit JSONL, CKB snapshots/staging, logs, runs, caches, benchmark artifacts, backups.
6. **GC automation:** кто запускает GC, quarantine window, size budgets, alerts on orphan/stale CURRENT.
7. **Qdrant mode for ops:** memory/local/server; backup/rebuild strategy; orphan cleanup SLA.
8. **Shared/LAN policy:** только после D-011 + D-014 lift conditions; backup media access control.

До D-013 разрешён только local dev/manual mode (O0) без RPO/RTO обещаний.

## 10. Owner decisions / related gates

| ID | Status | Влияние на retention/deletion/backup |
|---|---|---|
| D-013 | NEEDS_OWNER | Основной gate: topology, backup/restore, retention, RPO/RTO, GC, drills. |
| D-011 | NEEDS_OWNER | Кто имеет право delete/export/restore/hold/release; case-scope authz. |
| D-010 | NEEDS_OWNER | Human review workflow и audit obligations для publish/delete/hold decisions. |
| D-014 | BLOCKED | Shared/LAN до hardening; запрещает считать локальные dev-настройки достаточными. |
| D-015 | BLOCKED | Markdown/export snapshot не становится SSOT; удаление derived не компенсируется «wiki как истина». |

## 11. Риски

| Риск | Severity | Основание | Митигация (design) |
|---|---|---|---|
| Hard-delete оставляет orphan vectors в Qdrant | HIGH | `delete_case()` удаляет DB+files, но не вызывает `delete_by_case`; capability есть в `rag/store.py` и используется в ingestion/masking. | Добавить idempotent Qdrant cleanup в delete contract; reconcile job. |
| Hard-delete удаляет source evidence без preflight/legal hold/export | HIGH | Текущий route сразу удаляет DB и originals. | Soft-delete/archive preferred; hard-delete preflight + hold + export manifest. |
| Потеря данных при отсутствии backup/restore | HIGH | OPS AUDIT: backup/restore scripts/runbook отсутствуют. | D-013 decision; минимум O1 local scheduled backups. |
| Audit JSONL растёт без ротации, но truncation ломает chain | MEDIUM | `audit/chain.py` append-only; OPS AUDIT отмечает отсутствие rotation. | Archive with chain continuity, never in-place edit; verify chain after archive. |
| GC удалит snapshot, нужный для rollback/audit | HIGH | P0-D требует CURRENT/previous reconciliation. | Keep-set + quarantine + DB/FS reconcile + explicit references. |
| Replace-for-case в legacy контурах уничтожает историю | HIGH | CKB_STORAGE_AUDIT; несовместимо с CKB truth. | CKB truth tables append-only; legacy replace-for-case не применять к CKB tables. |
| PII leak через logs/runs/backups | HIGH | Security audit C9; project constraints. | Metadata-only logs/audit; local-only encrypted/controlled backups; no cloud. |
| Partial delete (DB gone, files/vectors remain or vice versa) | MEDIUM | Нет transactional boundary между DB/FS/Qdrant. | Delete manifest + retryable idempotent cleanup steps. |
| Restore приводит к DB/FS CURRENT mismatch | MEDIUM | P0-D reconciliation scenario. | DB-committed version is authority; freeze serving on ambiguity; repair runbook. |

## 12. Tests (design-only)

1. **Case hard-delete cleanup:** delete case with docs/vectors/CKB staging -> DB rows absent, originals absent, Qdrant case vectors absent, audit records `case.delete_requested/completed` present (metadata only).
2. **No orphan vectors:** after delete/search index contains no points for `case_id`.
3. **Idempotent delete:** repeat delete on already-deleted/partially-deleted case returns controlled result; no crash/leak.
4. **Legal hold blocks delete:** case/snapshot/document hold prevents hard-delete and GC.
5. **Append-only CKB history:** attempts to delete superseded/published CKB rows are rejected by service contract/tests.
6. **Snapshot GC keep-set:** GC never removes CURRENT, N-1 rollback, hold/export-referenced snapshot; removes only quarantined candidates.
7. **Publish/reconcile after restore:** DB current points to existing snapshot; mismatch triggers freeze/incident, not silent serving.
8. **Audit chain after archive:** rotation/archive preserves hash chain; `verify_chain()` passes.
9. **Backup/restore smoke:** restore from backup yields passing health/ready, readable case/docs, valid CKB CURRENT, valid audit chain.
10. **PII redaction:** logs/audit/manifests/backup manifests contain no document text/PII markers.
11. **Partial delete recovery:** simulate FS failure after DB delete -> cleanup job completes remaining steps.
12. **RPO/RTO drill (D-013):** measured restore time/data loss within selected option.

## 13. UNKNOWN / required decisions

- Точные формулировки внешнего spec §2/§14/§21 не верифицированы в репозитории (файл spec отсутствует).
- Формальные сроки retention (дни/месяцы/годы) для дел, originals, audit, snapshots, logs, runs, backups — не определены.
- Наличие/расположение production PostgreSQL backups, расписания и restore drills — UNKNOWN.
- Legal hold модель (DB fields/process/API) — не реализована.
- Soft-delete/archive схема и API — не реализованы.
- Qdrant server snapshot/backup procedure при `QDRANT_MODE=server` — UNKNOWN.
- Содержит ли `data/runs` PII/тексты документов — UNKNOWN (каталог создаётся, запись не аудирована).
- Критерии acceptance GATE 4/7 — не найдены в docs.
- D-013 owner decision (topology/backup/retention/RPO-RTO) — отсутствует.
