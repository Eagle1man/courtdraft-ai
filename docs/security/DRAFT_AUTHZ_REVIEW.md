# Аудит авторизации и привязки principal к кейсам / draft-маршрутам

Дата аудита: 2026-03-13 (локальный аудит кода/тестов, без изменения кода).  
Область: `backend/app/api/routes/*` (доступ к кейсам/документам/черновикам), `backend/app/auth/*`, `backend/app/config.py`, auth/access-тесты.

## Ограничения и оговорки

- Это аудит MVP, local-only, не юридическое заключение.
- «Не найдено» ≠ «безопасно»: проверка выполнена точечно (чтение кода + `rg` + 1 точечный прогон pytest по `auth/access/rbac/principal`).
- Факты ниже подтверждаются ссылками `файл:строка` на текущий репозиторий.

## Что проверено

- Маршруты: `cases.py`, `drafts.py`, `passport.py`, `masking.py`, `criminal.py`, `claims.py`, `facts.py`, `case_knowledge.py`, `core.py`, `agents.py`, `hitl.py`, `audit.py`, `auth.py`, `feedback.py`, `demo.py`, `distillation.py`, `speech.py`, `system.py` (по authz-признакам: `Depends/get_principal/require_roles/student_code/_ensure_access/can_access_case`).
- Auth-модули: `app/auth/rbac.py`, `app/auth/access.py`, `app/auth/dependencies.py`, `app/auth/service.py`, `app/auth/jwt.py`, `app/auth/sessions.py`.
- Конфиг auth: `app/config.py` (`AUTH_MODE`, `auth_allow_bootstrap_admin`, JWT/CSRF/audit/rate-limit настройки).
- Модели/схема доступа: `app/models/entities.py` (`Case.owner_id`, `Case.student_code`, `User`, `UserSession`), `app/services/ckb/access.py` (есть policy, но не подключена к роутерам).
- Тесты: `tests/test_ckb_access.py`, `tests/test_document_access.py`; поиск auth/access/rbac/principal тестов.

Команды проверки (лёгкие):

```powershell
cd D:\courtdraft-ai-t1079\backend
D:\courtdraft-ai\backend\.venv\Scripts\python.exe -m pytest -q -k "auth or access or rbac or principal" --maxfail=1
```

Результат: `52 passed, 5 warnings` (в т.ч. `DeprecationWarning` из `slowapi`, `PytestUnhandledThreadExceptionWarning` от `aiosqlite` в teardown одного теста; падений тестов не было).

Дополнительно: `rg` по маршрутам/auth на признаки зависимостей и проверок доступа.

## Таблица находок

| ID | Severity | Файл:строка | Что не так | Сценарий злоупотребления | Чем подтверждено (тест/код) | Рекомендация |
|---|---|---|---|---|---|---|
| A-01 | critical | `backend/app/api/routes/drafts.py:492-503,669-739,762-769,816-829,879-906,946-961,1010-1028,1111-1188,1236-1259,1291-1317,1316-1355,1345-1405,1376-1453`; `backend/app/main.py:289` | Draft-маршруты не имеют auth dependency и не проверяют доступ к делу/черновику. Роутер подключён без `Depends(get_principal)`/ролей. Доступ к ресурсу идёт по `case_id`/`draft_id`/`job_id`. | При доступе к API (особенно если `AUTH_MODE=off` или сервис доступен в сети) любой клиент, знающий/перебравший UUID, может читать/создавать/менять черновики, версии, gaps/ответы, экспортировать DOCX, запускать reverify, получать claims/evidence. | Код роутов/подключения; `rg` не нашёл auth-зависимостей в `drafts.py`. Тестов authz на drafts-маршруты не найдено. | Добавить единый guard на draft router: аутентификация (local), роль (минимум writer/admin по мутирующим операциям), и проверка принадлежности `draft/case/job` текущему principal/владельцу кейса. |
| A-02 | high | `backend/app/api/routes/cases.py:30,56,220-235,270-314,366-443,601-753`; `backend/app/main.py:269`; `backend/app/auth/rbac.py:38-83` | На уровне router есть только `get_principal` (аутентификация при local). Ownership/scope кейса не проверяется. Для чтения/списка/деталей/документов проверка только по query `student_code` (и только если он передан и у кейса задан). `owner_id` не устанавливается и не проверяется. | Аутентифицированный пользователь (role проходит) может получить доступ к чужому кейсу/документам по UUID, если `student_code` не задан у кейса или атакующий угадает/получит код. При `AUTH_MODE=off` principal не требуется, доступ фактически контролируется только знанием UUID/кода. | Код `cases.py` (`_ensure_case_visible`, проверки `student_code`), `main.py` (только `get_principal`), `rbac.py` (нет case-scope). `can_access_case` нигде не используется (`rg`). | Ввести case-scope guard (на базе `owner_id` + роль admin override) и применять ко всем case/document endpoints. Не принимать `student_code` как authorization source от клиента в local-auth режиме; если нужен режим стенда, отделить его явным feature-флагом. |
| A-03 | high | `backend/app/api/routes/passport.py:161-175,181-357`; `backend/app/api/routes/masking.py:48-53,142-351`; `backend/app/api/routes/criminal.py:143-176` | Маршруты passport-ai/masking/criminal используют `_ensure_ai_case`/`_ensure_access`, которые проверяют только совпадение `student_code` из query с `case.student_code`. Нет principal/role dependency и нет привязки к пользователю. | Любой клиент с доступом к API может читать/менять паспорт, запускать анализ, применять masking, скачивать masked-файл, запускать criminal-анализ по UUID+подобранному/известному коду. В off/demo это фактически открыто по IDOR-каналу. | Код `_ensure_access`/`_ensure_ai_case` и обработчиков; отсутствие `Depends(get_principal/require_roles)`. Тестов authz на эти маршруты не найдено. | Подключить те же auth + case-scope guards, что и для cases/drafts. Для masking/download/criminal-analyze дополнительно требовать роль writer/admin. Убрать доверие к query `student_code` как механизму авторизации. |
| A-04 | high | `backend/app/api/routes/claims.py:18-72`; `backend/app/api/routes/facts.py:42-143`; `backend/app/api/routes/core.py:60-177` | Case-scoped endpoints без проверки доступа к конкретному делу: `claims`/`facts` не требуют auth/case-scope; `core.messages` принимает `case_id` и стримит генерацию/сохраняет сообщение, но проверяет только роль writer (нет проверки принадлежности кейса). `core.search/render` требуют writer, но не case-scoped (по дизайну), однако это расширяет поверхность при слабом разграничении. | Пользователь с ролью writer (или любой в off-режиме для claims/facts) может обращаться к чужому `case_id` (читать/триггерить генерацию, создавать сообщения/стримы). | Код роутов: claims/facts без principal; `core.py:25,116-177` требует Writer, но не валидирует case ownership. | Для всех `/{case_id}/...` маршрутов добавить обязательный case-scope check до чтения/генерации/записи. Для `messages` — проверка case access до `stream()`. |
| A-05 | medium | `backend/app/auth/access.py:11-24`; `backend/app/auth/dependencies.py:11-44`; `backend/app/models/entities.py:211-216`; `backend/app/api/routes/cases.py:253-267` | Есть зачатки модели владельца (`Case.owner_id`, `can_access_case`, `get_current_user_optional`), но они не подключены: `can_access_case` не используется, `get_current_user_optional` всегда возвращает `None` (stub), при создании дела `owner_id` не проставляется. | Создаётся ложное ощущение, что owner-модель действует; реальные маршруты остаются на student_code/без scope. Будущие изменения могут ошибочно опираться на неработающий guard. | Код access/dependencies/entities/cases; `rg` по `can_access_case(` / `get_current_user_optional` без вызовов вне определений. | Либо удалить/пометить как неиспользуемое и не полагаться, либо довести до рабочего контура: назначать `owner_id` при создании, получать текущего пользователя из токена в local mode, проверять `can_access_case` централизованно. |
| A-06 | medium | `backend/app/api/routes/cases.py:301-308,370-377,384-404,420-443,601-619,686-730`; `backend/app/api/routes/passport.py:161-175,190,217,231,244,260,327`; `backend/app/api/routes/masking.py:48-50,148,201,303,327` | Авторизация/доступ к кейсу основаны на `student_code` в query-параметре (знание секрета), без привязки к идентичности пользователя и без срока/одноразовости. | Утечка URL (история браузера, прокси/логи доступа, скриншоты, пересланная ссылка) даёт повторный доступ. Код можно подбирать/перебором угадывать в слабых форматах (ограничений на сложность нет в проверке доступа). | Код проверок `student_code` в маршрутах. Тестов на неугадываемость/привязку к principal нет. | Для реальной auth использовать server-side principal->case binding. Если `student_code` остаётся для demo/стенда, передавать не в query, ограничить режимом `demo/off`, логировать/документировать риск, добавить rate-limit и не использовать как единственный контроль. |
| A-07 | medium | `backend/app/auth/rbac.py:38-83`; `backend/app/config.py:127-155`; `backend/app/main.py:269,289` | RBAC работает как authn+role gate, но в `AUTH_MODE=off` сознательно пропускает всех (`get_principal` возвращает `None`, `require_roles` не блокирует). Это безопасно только при локальном single-user сценарии; при случайном сетевом экспонировании превращает role-gated endpoints в открытые. | На машине/сети, где сервис доступен другим, пользователь без токена получает доступ к write-операциям cases/core/agents/hitl (где только role gate) и ко всем незащищённым роутам. | Код `rbac.py`, `config.py` (`AUTH_MODE=off` по умолчанию), `main.py` (частичное подключение зависимостей). | В документации/конфиге жёстко обозначить `off` как только local-single-user. Для любого не-local запуска требовать `AUTH_MODE=local` + секреты + проверка owner/scope. Добавить startup warning/guard при bind не на localhost в off-режиме (если не противоречит продукту). |
| A-08 | low | `backend/app/api/routes/case_knowledge.py:141-207`; `backend/app/services/ckb/access.py:1-309` | CKB router безопасен по умолчанию (deny-by-default, не смонтирован), но фактическая policy (`evaluate_case_access`/owner checks) не интегрирована в реальные case/draft маршруты. Есть риск рассинхрона: «правильная» модель доступа существует отдельно от production path. | Разработчик может ошибочно считать, что case access уже решён модулем CKB access, тогда как основные endpoints остаются на другой схеме. | Код case_knowledge router (`403`, не mounted) и `services/ckb/access.py`; отсутствие использования guard в case/draft routes. | Переиспользовать готовую policy-модель для основного API (adapter/dependency), чтобы не было двух несовместимых контуров authz. |
| A-09 | info | `backend/app/api/routes/auth.py:79-175`; `backend/app/auth/service.py:59-147`; `backend/app/api/routes/demo.py:30-71`; `backend/app/api/routes/system.py:29-56` | Позитивные наблюдения: auth login/refresh имеют rate-limit; пароли не логируются; audit фиксирует событие login/refresh без текста документов; bootstrap ограничен флагом и lock; demo отдаёт только файлы из demo-dir с нормализацией имени; system endpoints не раскрывают документы. | Н/П (наблюдение). | Код auth/demo/system. | Сохранить практику: не логировать PII/тексты документов/токены; при добавлении access-логов избегать query `student_code`. |

## 1) Что реально защищено сейчас

- **Аутентификация (только при `AUTH_MODE=local`)**: `get_principal` требует Bearer access token, валидирует JWT, проверяет активность пользователя (`backend/app/auth/rbac.py:38-65`).
- **RBAC по роли (частично)**: `require_roles`/`require_admin` ограничивают `cases` router целиком через зависимость подключения (`backend/app/main.py:269`), а также write-эндпоинты внутри `cases.py` (`Writer`), `core.py`, `agents.py`, `hitl.py`, `audit.py` (`backend/app/api/routes/cases.py:56`, `core.py:25`, `agents.py:26`, `hitl.py:25`, `audit.py:15`).
- **Auth endpoints**: работают только в `AUTH_MODE=local`; bootstrap можно отключить; login/refresh лимитируются (`backend/app/api/routes/auth.py:55-175`, `config.py:127-155`).
- **CKB endpoints**: безопасны по умолчанию, но потому что отключены/не смонтированы и deny-by-default (`backend/app/api/routes/case_knowledge.py:37-63,133-160`, `app/main.py` не подключает router).
- **Базовая защита от path traversal в demo**: имя файла нормализуется (`os.path.basename`) и читается только из demo-dir (`backend/app/api/routes/demo.py:52-71`).

## 2) Что не защищено

- **Case ownership/scope** для основных case/draft/passport/masking/criminal/claims/facts маршрутов: нет проверки, что principal имеет право на конкретный `case_id`/`draft_id`/`job_id`.
- **Draft API почти полностью без authz**: создание/чтение/редактирование/экспорт/проверка/вопросы по gaps доступны без principal/role guard (`backend/app/api/routes/drafts.py`, подключение `app/main.py:289`).
- **IDOR по UUID**: знание/перебор идентификатора ресурса является основным условием доступа во многих местах; `student_code` (где есть) не является надёжной авторизацией.
- **Смешение режимов demo/off с auth**: в `AUTH_MODE=off` role-gates пропускают запросы (`backend/app/auth/rbac.py:72-78`), а многие маршруты и вовсе не имеют guards.
- **Неиспользуемая owner-модель**: `owner_id`/`can_access_case` не участвуют в фактическом доступе.

## 3) Какие тесты отсутствуют (по наблюдениям)

- Нет тестов authz на `drafts` маршруты (unauthenticated/unauthorized/cross-case/cross-draft access, job access).
- Нет тестов на IDOR/ownership для `cases` (доступ к чужому `case_id` по UUID при local auth; поведение при пустом `student_code`).
- Нет тестов на authz для `passport`, `masking`, `criminal`, `claims`, `facts`, `core.messages` по `case_id`.
- Нет тестов на привязку principal к case owner (`owner_id`) и на запрет доверия query `student_code` в local-auth режиме.
- Нет тестов на режим `AUTH_MODE=off` как security boundary (документированное поведение/ограничение) для draft/case endpoints.
- Нет тестов, подтверждающих отсутствие утечки PII/секретов (например, `student_code`/токенов) в логах/ответах при authz ошибках.
- Существующие тесты `test_ckb_access.py` проверяют изолированную policy CKB, но не реальную маршрутизацию основных API.

## 4) Минимальные шаги исправления (без переписывания архитектуры)

1. **Централизованный case-scope dependency (минимальный):** добавить зависимость/функцию вида `require_case_access(case_id, principal, action)` в существующий auth-слой (можно адаптировать `services/ckb/access.py`/`auth/access.py`) и вызывать её в case-scoped роутерах до чтения/записи.
2. **Подключить guards к drafts router:** в `app/main.py` дать `drafts.router` dependency `get_principal` (как минимум) и внутри маршрутов проверять роль + ownership для case/draft/job. Для мутирующих endpoints использовать `require_roles("admin","lawyer")`.
3. **Закрыть IDOR по student_code:** в local-auth режиме не считать `student_code` из query достаточным основанием доступа; проверять principal/case ownership. Для demo/off режима оставить отдельный явный путь/флаг.
4. **Проставлять owner при создании кейса:** при `create_case` сохранять `owner_id` текущего principal (если есть), чтобы ownership-check был возможен без миграционной революции.
5. **Применить тот же guard к passport/masking/criminal/claims/facts/core.messages:** единообразно проверять доступ к `case_id`.
6. **Тесты (точечные, сначала):** добавить API-тесты на 401/403/404-семантику и cross-case denial для `cases` и `drafts` (минимум: get draft by чужой case, get job by чужой job, upload/list docs чужого case, generate draft чужого case).
7. **Документировать режимы:** явно зафиксировать, что `AUTH_MODE=off` — только локальный single-user/demo режим; для сетевого доступа обязателен `local` + scope checks.

## Наблюдения по PII/логированию (ограниченно)

- В `auth` маршрутах/сервисе не видно логирования паролей, токенов или содержимого документов; audit пишет actor/role/action/status (`backend/app/api/routes/auth.py:111-168`, `app/audit/chain.py` не изучался глубоко в этом проходе).
- Потенциальный риск: `student_code` передаётся в query string (`cases/passport/masking/criminal`) и может попасть в access-логи инфраструктуры; это не авторизация и не должно использоваться как секрет.

## Итог (кратко)

- Реально защищены: authn/RBAC-каркас при `AUTH_MODE=local` на части маршрутов (`cases` router dependency, `core/agents/hitl/audit`, часть write в cases) и CKB (но CKB не смонтирован).
- Критический разрыв: `drafts` и ряд case-scoped маршрутов не имеют case-scope/principal enforcement; доступ во многом завязан на UUID и/или `student_code`.
- Минимальный безопасный next step без переписывания архитектуры: единый case-access dependency + подключение к drafts/case-scoped routes + owner_id assignment + точечные authz-тесты.

## Решение владельца (2026-12-09)

**Что решено (D-011).** Находки этого аудита (включая A-01 Critical по draft-маршрутам и связанные IDOR/case-scope разрывы A-02..A-08) **зафиксированы как осознанный принятый риск для local-only MVP; код сейчас не меняется**. D-011 **остаётся ОТКРЫТ** (статус: принятый риск), а не «закрыт» и не «исправлен».

**Почему это допустимо только сейчас.** Решение действительно только при одновременном соблюдении условий: система запускается local-only, single-user, на одной машине пользователя; API не выставляется в сеть/не доступен извне localhost; используется как локальный инструмент. Переход к shared/LAN режиму отдельно заблокирован решением D-014 (см. проектные решения/журнал), поэтому текущий допуск не распространяется на сетевой или совместный доступ.

**Что это НЕ значит.** «Не найдено в этом проходе» ≠ «безопасно». A-01 остаётся **Critical**. Любой сетевой доступ к API, многопользовательский режим, внешний доступ к API (не только с localhost), публикация демо или передача данных вне машины делает этот риск **неприемлемым**. Систему нельзя объявлять безопасной на основании этого решения.

**Жёсткие условия, при которых фикс обязателен ДО включения.** Обязательный фикс (до включения/запуска в таком режиме) требуется при любом из условий:

- shared/LAN-доступ (включая снятие/обход блокировки D-014);
- несколько пользователей / любой многопользовательский режим;
- доступ к API не только с `localhost` (любой bind/проксирование/туннель/доступ из сети);
- публикация демо-стенда с доступом к API;
- передача данных или доступ к системе вне машины владельца.

**Минимальный порядок исправления (не терять).** Когда фикс будет разрешён/запланирован, делать минимально и проверяемо, без переписывания архитектуры:

1. Добавить authn/RBAC guard (principal + role) на draft-маршруты и другие case-scoped маршруты без защиты.
2. Ввести единый серверный guard доступа к делу (`case -> owner/principal`) и применять его до чтения/записи по `case_id`/`draft_id`/`job_id`.
3. Использовать существующие поля/заготовки `owner_id` и `can_access_case` как фактический контур доступа (а не query `student_code` как источник авторизации в local-auth режиме).
4. Сначала добавить тесты на IDOR/cross-case/cross-draft/cross-job доступ (падающие), затем вносить фикс.
5. После фикса отдельно подтвердить отсутствие утечки PII/секретов в логах/ответах и обновить security-статус (D-011 закрывается только фактическим исправлением + тестами, не решением о принятии риска).

**Статус D-011:** ОТКРЫТ (принятый риск для local-only MVP; фикс обязателен до D-014/LAN или любого иного не-local/single-user сценария).
