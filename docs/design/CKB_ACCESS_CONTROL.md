# CKB Access Control / Case Isolation Design (design-only)

Дата: 2026-06-12  
Статус: design baseline (без кода/конфигов/миграций)  
Основание: `docs/security/CKB_SECURITY_AUDIT.md`, `docs/audit/CKB_API_CLI_AUDIT.md`, `docs/architecture/CKB_GATE2_DECISION.md`, `docs/audit/CKB_LEGAL_RISK_DECISIONS.md`, `docs/audit/CKB_AUDIT_SYNTHESIS.md` (§2.2 EvidencePack), `backend/app/auth/access.py`, `backend/app/auth/rbac.py`, `backend/app/api/routes/cases.py`, `backend/app/api/routes/drafts.py`, `backend/app/api/routes/audit.py`, `backend/app/api/routes/case_knowledge.py`.

Ограничение источников: запрошенный «spec §2.2/§10/§12» как отдельный markdown-файл в репозитории не найден (в `docs/` есть `docs/ТЗ-на-специф-CourtDraft-AI.docx` и markdown-аудиты). Маппинг сделан на подтверждённые CKB-аудиты/решения и текущий код auth/routes. Юридические пороги/формулировки не вводятся.

## 1. Модель доступа

### 1.1 Режимы развёртывания (access model)

| Режим | Описание | Статус для CKB |
|---|---|---|
| Single-user local (offline demo/dev) | Один оператор на доверенной машине, без shared exposure. `AUTH_MODE=off` допустим только как локальный режим без сети/чужих пользователей; CKB данные считаются локальными. | **Единственный режим, совместимый с текущим baseline** при явной локальной эксплуатации. Не является разрешением на multi-user. |
| Local authenticated (single workstation, несколько учёток) | `AUTH_MODE=local`, Bearer access JWT, роли admin/lawyer/viewer. Доступ к case/CKB разрешается только после auth + case-scope проверки. | **BUILD_ONLY/internal design target** после закрытия P0-E и D-011. До этого пользовательские CKB endpoints не включаются. |
| Shared/LAN/multi-user/non-single-user | Любой доступ более чем одного недоверенного/разделяемого контура, LAN, общий сервер, shared workstation без строгой изоляции. | **BLOCKED (D-014, CKB_GATE2_DECISION)**. Нельзя включать CKB endpoints, query, materializer preview/export, shadow/manual preview. |

### 1.2 Принципы

- **Deny-by-default**: отсутствие явного разрешения = запрет. Для CKB это уже заложено в `create_case_knowledge_router(..., allow_endpoints=False)` и guard (`backend/app/api/routes/case_knowledge.py:52-90, 174-183`), но router не должен монтироваться до D-011.
- **Case-scope first**: любой CKB read/write/query/build/materialize/job/audit/export проверяет принадлежность объекта к `case_id` и право principal на этот case.
- **No silent fallback**: при отсутствии auth/case-scope/ownership данных доступ не «деградирует» в открытый режим; возвращается 401/403/404 по политике.
- **Local-only data boundary**: CKB не создаёт внешний канал данных; access control не заменяет local-only guard (`CKB_SECURITY_AUDIT`, C1/C2/H1).

## 2. Идентичность и поля доступа

### 2.1 Principal / role (CONFIRMED)

- `Principal` содержит `user_id`, `username`, `role` (`backend/app/auth/rbac.py:30-35`).
- `get_principal()` в `AUTH_MODE=off` возвращает `None`; в local требует Bearer access JWT, проверяет активного пользователя (`backend/app/auth/rbac.py:42-73`).
- `require_roles(*roles)` пропускает в off-mode, в local проверяет роль (`backend/app/auth/rbac.py:76-89`). `require_admin` используется в audit (`backend/app/api/routes/audit.py:10-15`).

### 2.2 Case ownership / student code (CONFIRMED gaps)

- `can_access_case(case, user, settings)` существует, но фактически не используется вне `auth/access.py` (`backend/app/auth/access.py:11-24`, подтверждено security audit и rg). Политика неполная: admin разрешён; non-admin разрешён только если `case.owner_id == user.id`; `owner_id is None` => deny для non-admin в local mode (кроме off-mode, где всё разрешено).
- `cases` routes используют router-level `get_principal` и `Writer=require_roles("admin","lawyer")` для write, но read/list/get/upload/list_documents/get_document проверяют `student_code` query против `case.student_code` и возвращают 404 при несовпадении (`backend/app/api/routes/cases.py:56, 85, 227-314, 370-456, 606-748`). Это не эквивалент owner/tenant isolation.
- `drafts` и `claims` в просмотренных секциях не показывают явный RBAC/case-access guard (`backend/app/api/routes/drafts.py:120` только `SessionDep`; `claims.py` без auth deps по API audit). Для CKB это непереносимый паттерн.

### 2.3 Целевая модель полей (design)

| Поле | Назначение | Правило |
|---|---|---|
| `case.id` | Первичный scope key | Обязателен во всех CKB операциях. |
| `case.owner_id` | Владелец case | Для non-admin в local mode обязателен для положительного решения; `NULL` не даёт доступ non-admin (текущее поведение) до отдельного owner-decision по legacy cases. |
| `case.student_code` | Учебный/операционный код | Может использоваться только как дополнительный фильтр/контекст UI, **не** как единственный механизм авторизации. |
| `principal.user_id` | Субъект доступа | Сравнивается с `owner_id`/membership policy. |
| `principal.role` | RBAC | Роль не заменяет case-scope. Admin не получает обход case-scope для CKB query/materializer по умолчанию, кроме явно аудитируемых admin-операций обслуживания. |
| `tenant_id` / `workspace_id` | Будущий контур | UNKNOWN/нет в текущей модели. До появления — не заявлять multi-tenant isolation. |

## 3. Deny-by-default матрица

| Контур | Default | Разрешение только если |
|---|---|---|
| CKB API router mount | OFF / not mounted | Flag gate + D-011 resolved + auth/case-scope guard реализован и покрыт тестами. |
| CKB endpoint runtime | 403 | `allow_endpoints` явно разрешён внутренним тестовым/controlled контуром **и** CKB feature enabled/mode допустим; production mount всё равно запрещён до D-011. |
| CKB build | deny | Authenticated writer/admin по политике проекта + case access + case not archived + feature enabled + internal-only phase. |
| CKB status/query/preview | deny | Authenticated principal + case access + published/allowed version scope + no raw markdown/file bypass. |
| CKB materializer output | deny | Case access + published snapshot only (для preview/query) + path scoped to case/wiki_version. |
| Jobs | deny | Job record привязан к `case_id` и `kind`; чтение/отмена/ретрай только при case access. |
| Audit read | admin only, but case-scope required for CKB-sensitive views | Admin role + явный case filter/authorization policy; не раскрывать чужие case details без scope. |
| Shared/LAN exposure | deny | Никогда до D-011/D-014 owner decisions; текущий статус BLOCKED. |

## 4. Case-scope по контурам

### 4.1 API

- **Существующий риск (CONFIRMED):** `can_access_case` не применяется; routes смешивают `student_code` и отсутствие проверок (`cases.py`, `drafts.py`, `claims.py`, `audit.py`).
- **Требование для CKB:** единый guard, применяемый до чтения/записи CKB данных:
  1. resolve principal (401 если local mode и нет валидного токена);
  2. load case by `case_id` (404 если нет/архив по политике);
  3. проверить `can_access_case`/service-level equivalent (403/404 по принятой политике утечки существования; рекомендовано 404 для чужого case, но решение должно быть единым);
  4. проверить feature flag/mode (403/404/409 — единообразно);
  5. выполнять запрос только с `case_id` filter.
- **CKB router сейчас:** endpoints deny-by-default и не смонтированы (`case_knowledge.py:8-17, 52-90, 174-190`), но handler signatures не принимают principal и не вызывают case-access check. Это безопасно только пока router не mounted/не enabled; при будущей интеграции это blocker.

### 4.2 CLI

- CLI-команды CKB (`build/query/benchmark` по API/CLI audit proposal) должны требовать явный `--case-id` (или безопасный batch режим с отдельным admin-controlled input).
- CLI не должен обходить case-scope: он использует тот же service/repository слой, где `case_id` обязателен.
- CLI не печатает тексты документов/PII/query bodies по умолчанию; только IDs, counts, statuses, пути артефактов.
- Benchmark/diagnostic CLI без case context не читает case CKB snapshots; offline fixtures отделены от production case data.

### 4.3 Jobs

- Job payload/state хранит `case_id`, `kind`, `actor/principal` (минимально ID/role), `status`, timestamps, error code.
- Переходы `QUEUED/RUNNING/PARTIAL/VALIDATING/PUBLISHED/FAILED/CANCELLED` (как предложено в API/CLI audit) применимы к CKB job state; существующий `JobRecord.state` строковый, но нельзя ломать semantics draft/facts jobs.
- Worker берёт job только по ID из контролируемой очереди; все reads/writes внутри job фильтруются по `case_id` из job record, а не из пользовательского payload без сверки.
- Polling endpoint возвращает job только если principal имеет доступ к case job'а. Иначе 404.
- Retry/cancel не создают cross-case побочных эффектов и не переиспользуют чужие snapshots/artifacts.

### 4.4 Query

- `CkbRepository` уже case-scoped (`_get_case_scoped`, все get/list фильтруют по `case_id`) — CONFIRMED (`backend/app/db/ckb_repository.py:62-297`).
- `CkbQueryService` / query endpoints должны принимать только `case_id` из авторизованного контекста; `wiki_version_id` дополнительно проверяется на принадлежность case (repository уже делает это).
- Query возвращает только данные опубликованной/разрешённой версии текущего case. Нельзя искать по всем cases.
- Response не содержит raw document text по умолчанию; только IDs/statuses/counts/citations references, разрешённые design-контрактом.

### 4.5 Materializer / publisher

- Materializer пишет только в case-scoped storage path (`case_id` + `wiki_version_id`/build id), без пользовательского path input.
- Publication pointer/current version обновляется только внутри case (`CkbPublicationPointer.case_id`, repo filter) — CONFIRMED.
- Preview/materialized view не публикует staging/чужой case; только published snapshot текущего case.
- Любой путь файла резолвится через storage root + safe join; path traversal/absolute path reject.

## 5. Audit logging

### 5.1 Текущее состояние (CONFIRMED)

- Audit chain хранит IDs/metadata (`actor`, `role`, `action`, `case_id`, `entity_type/id`, `run_id`, `status`, hash chain), без текстов документов (`backend/app/audit/chain.py:56-73`).
- `/api/audit` требует admin, но не case-scoped и отдаёт записи по всем cases; фильтры actor/case_id опциональны (`backend/app/api/routes/audit.py:14-36`).
- `main.py` пишет audit events для request-level операций (`backend/app/main.py` по security audit).

### 5.2 Требования для CKB

- Логировать минимум: `ckb.build.requested/started/completed/failed/cancelled`, `ckb.publish.requested/succeeded/failed`, `ckb.query.denied`, `ckb.preview.denied`, `ckb.access.denied`, `ckb.job.transition`.
- Каждая CKB audit record содержит `case_id`, `actor`, `role`, `action`, `status`, `entity_type/id` (build/wiki_version/job), `run_id`/job id; без query text, без document text, без PII.
- Deny events фиксируются без утечки чужих данных в detail (достаточно case_id запроса и reason code).
- Для local multi-user режима audit read должен быть ограничен: admin-only остаётся минимальным RBAC, но нужен case-scope/tenant-scope фильтр или отдельный policy decision; до этого audit API считается рискованным для shared exposure (C3/B3).
- Audit log не используется как механизм обхода access control («посмотреть в audit, что было в чужом case»).

## 6. Cross-case link denial

- Любая ссылка/ID из другого case считается недействительной в контексте текущего case: `document_version_id`, `source_span_id`, `wiki_build_id`, `wiki_version_id`, `job_id`, `snapshot_id`.
- Repository-level guard уже отклоняет cross-case IDs (`CkbCaseScopeError`) — CONFIRMED (`backend/app/db/ckb_repository.py:71-88, 105-168, 227-245`).
- API/service слой обязан не превращать cross-case mismatch в fallback-поиск по глобальному ID. Ошибка должна быть case-scoped denial/not-found.
- Materializer/query не агрегирует данные из нескольких cases. Batch операции возможны только как последовательность независимых case-scoped jobs без shared mutable state.
- EvidencePack/adapter для CKB не может подтягивать source spans/assertions из другого case даже при совпадении document hash.
- Export/preview URLs или file paths не принимают произвольный case_id/path от клиента без проверки доступа к указанному case.

## 7. Что можно в BUILD_ONLY без endpoints

Разрешено только при `default OFF`, feature flag gated, без router mount в `main.py`, без shared/LAN:

- Внутренние service/repository функции, вызываемые тестами или контролируемым internal harness в том же trust boundary.
- Case-scoped DB build/materialization pipeline в `BUILD_ONLY` (по GATE 2: additive CKB schema/migrations/functions, DB-only build pipeline).
- Unit/integration tests с локальными фикстурами, проверяющие case-scope, deny-by-default, publication protocol.
- CLI/скрипт локальной сборки только если он использует тот же case-scope guard, не слушает сеть, не пишет PII в логи и не включается по умолчанию.
- Генерация внутренних артефактов/manifest в case-scoped storage для отладки, без пользовательского HTTP доступа.

Не считается «без endpoints»: любой FastAPI route, background HTTP handler, websocket, debug route, static mount, generic file render, даже если «временно».

## 8. Что BLOCKED до D-011

По `CKB_GATE2_DECISION.md` (D-011 NEEDS_OWNER): BUILD_ONLY/internal без endpoints; shared/LAN и SHADOW/MANUAL_PREVIEW блокированы.

До закрытия D-011 запрещено:

- Монтировать `case_knowledge` router в `app.main` или любой другой app factory.
- Включать user-facing CKB endpoints (`/build`, `/status`, `/query`, `/preview`, evidence-pack, export).
- Давать SHADOW/MANUAL_PREVIEW доступ пользователям через UI/API/CLI-серверный режим.
- Открывать CKB на shared/LAN/remote bind.
- Ослаблять `allow_endpoints=False` / runtime guard ради «внутреннего быстрого доступа».
- Добавлять обходной endpoint, который читает CKB данные через существующие generic case/document routes.

## 9. Явные запреты (что нельзя делать)

1. **Generic render bypass:** нельзя отдавать CKB markdown/артефакты через generic render/download/file endpoint без case-scope + publication-state проверки. Нельзя принимать произвольный путь/имя файла от клиента.
2. **IDOR через object ID:** нельзя разрешать чтение по `wiki_version_id/build_id/job_id/source_span_id` без проверки принадлежности к `case_id` текущего запроса.
3. **Auth off = open CKB:** нельзя трактовать `AUTH_MODE=off` как разрешение для shared/LAN. Off-mode допустим только в явно локальном single-user контуре.
4. **Role-only access:** роль `admin/lawyer` не заменяет case-scope. Нельзя делать `if admin: return all cases/wiki`.
5. **student_code-only auth:** `student_code` query не является секретом и не заменяет аутентификацию/owner check.
6. **Cross-case search/materialization:** нельзя строить общий индекс/ответ по нескольким cases в user-facing контуре.
7. **Audit leakage:** нельзя возвращать audit записи чужих cases через неполный фильтр; нельзя писать в audit тексты документов/PII/query.
8. **Silent enablement:** нельзя включать CKB через default config, скрытый fallback, или «если router смонтирован — значит можно».
9. **Background job bypass:** нельзя запускать job, который читает case данные без передачи/проверки case_id и без проверки доступа инициатора.
10. **Raw markdown serving:** preview/query не должны отдавать сырой markdown/полный текст документа как обходной канал; текущий preview уже ограничен counts/IDs и это нужно сохранить.

## 10. Gaps (текущее состояние)

| Gap | Evidence | Риск | Приоритет |
|---|---|---|---|
| `can_access_case` не используется в routes/services | `backend/app/auth/access.py:11-24`; security audit C1/B1 | IDOR/cross-case access при local/shared использовании | P0 |
| `AUTH_MODE=off` по умолчанию | `backend/app/config.py` (security audit C2/B2), `rbac.py:42-45`, `access.py:12-15` | CKB открыт всем, кто имеет доступ к API/UI | P0 |
| `cases` endpoints используют `student_code` query, не owner check | `backend/app/api/routes/cases.py:56,274-748` | слабая изоляция, утечка существования/данных | P0 |
| `drafts`/`claims` без явного RBAC/case-access guard (по аудиту) | `backend/app/api/routes/drafts.py:120`; CKB_API_CLI_AUDIT | обход через смежные endpoints | P0 |
| Audit API не case-scoped | `backend/app/api/routes/audit.py:14-36`; security audit C3/B3 | утечка метаданных по чужим cases | P0/P1 |
| CKB query service/handlers не принимают principal/case access | `backend/app/api/routes/case_knowledge.py:116-172, 193-255` | при ошибочном mount будет прямой read surface | P0 |
| Legacy `owner_id=NULL` semantics неопределены | `access.py:17-23`; security audit UNKNOWN | либо ложный deny, либо ложный allow при неверной доработке | P1 |
| Нет tenant/workspace модели | код/аудиты не показывают tenant_id | нельзя заявлять multi-tenant | P1 |

## 11. Test matrix (design)

| ID | Сценарий | Ожидание |
|---|---|---|
| AC-01 | `AUTH_MODE=off`, single-user local, CKB router not mounted | CKB endpoints отсутствуют; существующие case endpoints работают как сейчас. |
| AC-02 | `AUTH_MODE=local`, нет токена | 401 на все CKB endpoints/jobs/audit-sensitive reads. |
| AC-03 | `AUTH_MODE=local`, невалидный/неактивный пользователь | 401. |
| AC-04 | local, роль viewer/lawyer без доступа к case | 403 или 404 по единой политике; нет утечки данных. |
| AC-05 | local, owner case | доступ к своему case разрешён (в пределах роли). |
| AC-06 | local, admin | admin не обходит чужой case-scope для CKB query/materializer без явной audited admin policy; поведение зафиксировано тестом. |
| AC-07 | `owner_id is NULL` legacy case, non-admin | deny (текущее правило) до отдельного owner decision. |
| AC-08 | cross-case `wiki_version_id`/`build_id`/`source_span_id` | 404/403 case-scope error, без fallback в другой case. |
| AC-09 | job status/read by чужой principal | 404/403; job payload не раскрывается. |
| AC-10 | job payload подменён на чужой `case_id` | worker/service отвергает mismatch. |
| AC-11 | materializer path traversal (`../`, absolute path) | reject; запись только внутри case-scoped storage root. |
| AC-12 | preview/query response | нет raw markdown/document text/file path bypass; только разрешённые IDs/counts/statuses/citations. |
| AC-13 | generic render/download endpoint пытается отдать CKB artifact чужого case | deny. |
| AC-14 | audit log при denied CKB access | записаны actor/role/action/case_id/status; нет PII/query/document text. |
| AC-15 | audit API с `case_id` фильтром | не возвращает записи других cases; non-admin запрещён. |
| AC-16 | feature flag OFF | router not mounted / endpoint unavailable; no side effects. |
| AC-17 | flag ON but D-011 not resolved / allow_endpoints false | 403 deny-by-default. |
| AC-18 | shared/LAN config/profile | CKB endpoints/jobs/materializer не стартуют/не монтируются (policy gate). |
| AC-19 | concurrent builds for same case | duplicate guard; no cross-case contamination. |
| AC-20 | CLI `ckb_query/build` without `--case-id` | отказ/ошибка использования; нет глобального сканирования cases. |

## 12. UNKNOWN / owner decisions

- **UNKNOWN:** точная политика legacy cases с `owner_id=NULL` при `AUTH_MODE=local` (текущий код deny для non-admin, но решение не зафиксировано продуктово).
- **UNKNOWN:** единая политика ответа на чужой case (`403` vs `404`) для предотвращения утечки существования.
- **UNKNOWN:** нужен ли admin доступ к чужим case CKB данным для support/аудита и под каким audit workflow.
- **UNKNOWN:** появится ли tenant/workspace модель; сейчас её нет, поэтому multi-tenant не заявляется.
- **BLOCKED D-011:** пользовательские CKB endpoints, shadow/manual preview, любое non-internal exposure.
- **BLOCKED D-014:** любой non-single-user/shared/LAN exposure.
- **UNKNOWN:** фактическая привязка principal к draft/claim routes (аудит указывает на drift) — требует отдельной проверки перед интеграцией CKB.

## 13. Итог

CKB access control в текущем состоянии **не готов к user-facing exposure**. Технический baseline уже содержит полезные заготовки (RBAC primitives, `can_access_case`, case-scoped CKB repository, deny-by-default CKB router factory), но они не собраны в единый обязательный контур. Безопасная следующая граница — только internal BUILD_ONLY при single-user/local, flag OFF по умолчанию, без mount router, без shared/LAN, с обязательным case-scope guard на всех будущих API/CLI/jobs/query/materializer путях.
