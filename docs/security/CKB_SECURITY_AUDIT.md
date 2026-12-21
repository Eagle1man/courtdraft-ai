# CKB Security Audit (read-only)

Дата: 2026-12-06  
Объект: текущий код CourtDraft AI (ветка/коммит из baseline: `feat/fav-eir`, `ac717eb`, см. `docs/audit/CKB_BASELINE.md:5-12`)  
Задача: оценить возможность локальной реализации CKB (Case Knowledge Wiki/CKB, контекст из `docs/audit/CKB_WORKPLAN.md:1-25`, `docs/audit/CKB_BASELINE.md:27-35`) и её threat model.  
Режим: read-only аудит кода/конфигов; код не менялся.

## 1. Краткий результат

**Вердикт (CONFIRMED):** локальная реализация CKB в текущей архитектуре возможна только как отдельный локальный контур с жёсткими ограничениями: local-only LLM/embeddings, без сетевого egress, без shell/filesystem-инструментов для агентов, с tenant/case isolation, без PII/текста документов в логах/trace, с безопасным парсингом недоверенных документов и явным feature-flag (`CASE_KNOWLEDGE_WIKI_ENABLED=false` по умолчанию, как требует план CKB). Текущий код уже содержит часть нужных guard'ов (local-only startup check, блокировка облачного LLM по умолчанию, PII-masker перед внешним вызовом, prompt-injection detector, audit chain), но есть критичные разрывы для CKB: изоляция дел при `AUTH_MODE=local` фактически не применяется в case routes/repository, `AUTH_MODE=off` по умолчанию оставляет систему без аутентификации, audit API не ограничивает scope по делу, а ingestion поддерживает только PDF/DOCX/HTML/JSON/TXT/MD (XLSX/PPTX/EML не поддержаны) и использует парсеры/локальные бинарники на недоверенных входах.

## 2. Изученные файлы (основные)

- Конфиг/режимы/флаги: `backend/app/config.py:23-113`, `:150-219`, `:279-341`, `:402-456`, `:458-507`.
- Точка входа/безопасность старта/ошибки: `backend/app/main.py:58-65`, `:89-113`, `:114-217`, `:235-265`, `:268-297`, `:352-365`.
- Local-only guard: `backend/app/fav/startup.py:1-77`, `backend/app/fav/egress.py` (импорт/использование подтверждено по `startup.py:14-69`).
- LLM runtime/factory: `backend/app/llm/base.py:39-139`, `backend/app/llm/__init__.py:21-103`, `backend/app/llm/ollama_provider.py:38-239`, `backend/app/llm/openai_provider.py:48-454`, `backend/app/llm/preflight.py:17-20,33,90,105,276-285`.
- Model routing/cache: `backend/app/model_routing/__init__.py:1-27`, `backend/app/model_routing/registry.py`, `backend/app/model_routing/quota.py`, `backend/app/model_routing/cache.py` (наличие/назначение подтверждено структурой и экспортом).
- Auth/RBAC/access: `backend/app/auth/access.py:7-24`, `backend/app/auth/rbac.py:30-83`, `backend/app/auth/service.py:16-130`, `backend/app/auth/dependencies.py:11-36`, `backend/app/api/routes/auth.py` (наличие), `backend/app/api/routes/audit.py:1-36`.
- Case API/изоляция: `backend/app/api/routes/cases.py:30-31,55-57,70-149,151-221,271-340,424-470`.
- DB repos: `backend/app/db/repositories.py:41-90,150-170,244-270,502-520,663-680` (выборка/поиск методов).
- Storage: `backend/app/storage/case_files.py:31-136`.
- Ingestion/parsing: `backend/app/ingestion/extract.py:74-306,395-505`, `backend/app/ingestion/pipeline.py:40-210,308-460`, `backend/app/ingestion/ocr.py:28,106` (subprocess), `backend/app/ingestion/injection.py:1-106`, `backend/app/ingestion/llm_guard.py:1-103`.
- Masking/PII guard: `backend/app/masking/models.py:9` (MaskingError), `backend/app/masking/text.py:114` (`assert_external_safe`), использование в `backend/app/llm/openai_provider.py:31-33,200-209,315-341,364-367,394-398`.
- Audit chain: `backend/app/audit/chain.py:1-102`.
- Harness/MCP/agents surface: `backend/app/mcp/__init__.py` (пустой placeholder, 5 байт), `backend/app/harnesses/run_manifest.py:16-83`, `backend/app/harnesses/evolution/sandbox.py:1-49`, `backend/app/harnesses/*` (наличие), `backend/app/agents/*` (наличие).
- Health/network deps: `backend/app/services/health_service.py:84-113`, `backend/app/embeddings/local.py:17,88-126`, `backend/app/rerank/provider.py:16,90-126`, `backend/app/ingestion/llm_guard.py:19,73-103`.
- Данные/секреты/git hygiene: `.gitignore:21-173`, `.env.example:1-260`.
- Backup/restore практики: `scripts/vm_deploy_update.py:67-274` (упоминания backup/restore), `scripts/vm_deploy_isolation.py:72-371`.
- CKB контекст (только контекст): `docs/audit/CKB_BASELINE.md`, `docs/audit/CKB_WORKPLAN.md`.

## 3. Локальная модель угроз (для текущего состояния + CKB)

### 3.1 Активы
- Материалы дел (PDF/DOCX/сканы/HTML/TXT/JSON, потенциально ПДн и служебная тайна) — `backend/app/storage/case_files.py:31-136`, `backend/app/ingestion/pipeline.py:191-210`.
- Извлечённый текст/метаданные/артефакты анализа в БД и локальном хранилище — `backend/app/api/routes/cases.py:211-270,444-599`, `backend/app/config.py:484-497`.
- Индексы/эмбеддинги/кэш: Qdrant local/memory/server, response cache SQLite/память — `backend/app/config.py:279-351`.
- Секреты/настройки: `SECRET_KEY`, `SESSION_SECRET`, `CRIMINAL_VAULT_SECRET`, `OPENAI_API_KEY` — `backend/app/config.py:119-141,187,264`.
- Audit trail и run manifests — `backend/app/audit/chain.py:43-102`, `backend/app/harnesses/run_manifest.py:1-120`.
- Локальные модели/веса/лицензия — `backend/app/config.py:142-177,299-305,470-475`.

### 3.2 Границы доверия
- **Доверенная зона (относительно):** локальный процесс FastAPI, локальная FS/БД, локальный Ollama/Tesseract/OCRia/Qdrant(local/memory) при корректной конфигурации.
- **Полудоверенная зона:** браузер пользователя / LAN-клиенты (зависит от `AUTH_MODE`, CORS, bind/port, reverse proxy вне репозитория — UNKNOWN).
- **Недоверенная зона:** содержимое загруженных документов (включая prompt injection), имена файлов, MIME/структура файла, внешние LLM endpoint при ошибочной конфигурации, внешние зависимости/модели при скачивании.
- **Запрещённая для PII зона:** облачные LLM/API/облако (требование проекта, `AGENTS.md`; техконтроль в `config.py:182-186`, `llm/__init__.py:51-65`, `fav/startup.py:41-77`).

### 3.3 Основные threat scenarios (релевантно CKB)
- Утечка PII/материалов дела через облачный LLM, логи, трассы, audit, debug-ответы, бэкапы, индексы.
- Prompt injection из документа/материала дела, влияющий на извлечение фактов/связей/summary в CKB.
- Межделовая утечка (IDOR/case isolation failure) при включённом auth или ошибочном будущем включении CKB endpoints.
- RCE/DoS через парсеры недоверенных файлов (PDF/DOCX/HTML/архивные форматы в будущем), OCR subprocess, resource exhaustion.
- Локальный egress/SSRF-подобные обращения через настраиваемые URL (Ollama/OpenAI/Qdrant/rerank/llm_guard) при ослаблении guard'ов.
- Подмена/порча локальных артефактов (audit log, cache, indexes, model weights, manifests) при совместном доступе к машине/каталогу.
- Ошибочная интерпретация "локально" при включении внешних guard-моделей/загрузок (transformers model download) — риск supply chain/egress.

## 4. Наблюдения и находки (evidence-based)

### Критические (могут блокировать CKB)

**C1. CONFIRMED — Case isolation не реализована в case API при включённом auth.**  
`cases` router подключается с `Depends(get_principal)` (`backend/app/main.py:269`), а создание ограничено ролью (`backend/app/api/routes/cases.py:55-57`), но list/get/update/delete/upload/register/list_documents/get_document не проверяют владельца/tenant и не вызывают `can_access_case`. `can_access_case` определён, но не используется (`backend/app/auth/access.py:11-24`, поиск по `backend/app/api/routes`/`services`/`db` без использований). Репозиторий `CaseRepository.get/list` не фильтрует по owner (`backend/app/db/repositories.py:53-117`).  
*Риск для CKB:* любой аутентифицированный пользователь (при `AUTH_MODE=local`) может получить доступ к чужому делу/документам и, следовательно, к будущей CKB-витрине по case_id. Это блокер для multi-user/LAN сценария CKB.

**C2. CONFIRMED — По умолчанию аутентификация выключена (`AUTH_MODE=off`), RBAC деградирует в no-op.**  
`config.py:115-135` (`auth_mode` по умолчанию OFF). `get_principal` возвращает `None` в off (`backend/app/auth/rbac.py:39-43`), `require_roles` пропускает всех в off (`:69-81`). `can_access_case` возвращает `True` в off (`backend/app/auth/access.py:12-15`).  
*Риск для CKB:* в дефолтной поставке CKB будет доступна всем, кто имеет доступ к UI/API. Для single-user demo это ожидаемо, но для CKB с накоплением чувствительных знаний по делам это блокер для shared/LAN эксплуатации.

**C3. CONFIRMED — Audit log не обеспечивает case-scoped access control и может раскрывать метаданные другим admin'ам/операторам.**  
`/api/audit` требует только admin (`backend/app/api/routes/audit.py:14-25`), но отдаёт записи по всем делам с фильтрами actor/case_id и не проверяет принадлежность case_id (`:25-35`). Audit chain хранит actor/role/action/case_id/run_id/status/ts/hash (`backend/app/audit/chain.py:56-73`) — это лучше, чем хранить тексты, но всё равно метаданные.  
*Риск для CKB:* журнал действий/прогонов CKB (если будет логироваться) станет каналом утечки метаданных между делами/пользователями.

### Высокие

**H1. CONFIRMED — Внешние HTTP-зависимости присутствуют в коде; cloud LLM технически поддерживается и по умолчанию заблокирован только конфигом.**  
`OpenAIProvider` делает HTTP POST/GET к `base_url` (`backend/app/llm/openai_provider.py:148-248,412-443`), `build_llm_provider` разрешает OpenAI только при `allow_cloud_llm=true` и ключе (`backend/app/llm/__init__.py:51-90`), `config.py` по умолчанию `allow_cloud_llm=False` и `llm_provider=mock` (`:151,182-188`). Но сам код внешнего вызова существует.  
Также локальные HTTP-клиенты: Ollama (`backend/app/llm/ollama_provider.py:141-176,224-231`), embeddings local (`backend/app/embeddings/local.py:88-126`), rerank (`backend/app/rerank/provider.py:90-126`), llm_guard (`backend/app/ingestion/llm_guard.py:73-103`), preflight (`backend/app/llm/preflight.py:90-103`).  
*Риск для CKB:* любая будущая CKB-фича, использующая общий LLM provider, должна наследовать local-only guard; ошибка конфигурации/обход фабрики может создать egress.

**H2. CONFIRMED — Есть subprocess-доступ в backend (Tesseract, licensing/machine_id, preflight nvidia-smi, git).**  
`backend/app/ingestion/ocr.py:28,106` (Tesseract), `backend/app/licensing/machine_id.py:16-62` (системные команды), `backend/app/llm/preflight.py:105-120` (`nvidia-smi`), `backend/app/harnesses/run_manifest.py:16-75` (`git rev-parse`). `rg` не нашёл `os.system`/`shell=True`/Popen в `app/` (кроме перечисленного) — **CONFIRMED** по поиску.  
*Риск для CKB:* поверхность локального выполнения команд ограничена, но парсинг/OCR/внешние бинарники на недоверенных файлах остаются риском RCE/DoS.

**H3. CONFIRMED — Недоверенные документы парсятся локальными библиотеками; поддержка форматов ограничена, но поверхность PDF/DOCX/HTML есть.**  
`extract.py` поддерживает PDF/DOCX/HTML/JSON/TXT/MD (`:182-205,222-505`); XLSX/PPTX/EML/MSG/RTF обработчиков нет (**CONFIRMED** по поиску/dispatch). HTML очищается от `script/style/noscript` и тегов (`:466-486`), но очистка regex-базовая. PDF через `pypdf` (`:222-271`), DOCX через `python-docx` (`:395-464`), JSON парсится целиком (`:487-505`). Ограничения размера: `MAX_UPLOAD_BYTES`/`max_upload_mb` проверяются в API (`cases.py:452-457`), `ocr_max_pages` (`config.py:479`), текст обрезается (`extract.py:180,256-260,318,353,463,485,503`).  
*Риск для CKB:* CKB ingestion pipeline должен ожидать parser bombs/нестандартные вложения/повреждённые файлы; отсутствие XLSX/PPTX/EML — функциональный блокер, если CKB должен их принимать.

**H4. CONFIRMED — Prompt injection детектируется только regex-набором; LLM guard есть, но не встроен в пайплайн и сам зависит от локальной Ollama.**  
`find_injection()` — узкие regex-правила, возвращает до 3 находок (`backend/app/ingestion/injection.py:29-106`). В pipeline предупреждение сохраняется в `Document.injection_warning` (`backend/app/ingestion/pipeline.py:196-201`) и отдаётся API (`cases.py:132-134`), но текст документа всё равно извлекается/сохраняется/индексируется. `llm_guard.classify_text` вызывает локальный Ollama `/api/chat` (`backend/app/ingestion/llm_guard.py:69-103`) и не используется в pipeline (по текущему коду/поиску использования не обнаружено).  
*Риск для CKB:* injection в документах может попасть в CKB claims/facts/summary. Нужны data/command separation и запрет на tool/privilege escalation, а не только детектор.

### Средние

**M1. CONFIRMED — Ошибки API скрывают stacktrace по умолчанию, но debug=true раскрывает текст исключения.**  
`backend/app/main.py:352-365` возвращает `str(exc)` только при `cfg.debug`.  
*Риск для CKB:* при debug в LAN можно утечь внутренние детали/пути/фрагменты данных.

**M2. CONFIRMED — Логи содержат имена файлов и ошибки, но не тексты документов (по проверенным местам).**  
Примеры: `ingestion/pipeline.py:208,342,457` логируют filename/exception; `main.py` логирует статусы/режимы. `rg` по `logger.*text`/печати текста документов в app не дал подтверждений. Audit chain пишет только IDs/статусы (`backend/app/audit/chain.py:56-73`).  
*Остаточный риск:* логи исключений сторонних библиотек/uvicorn могут содержать неожиданные данные (HYPOTHESIS).

**M3. CONFIRMED — Секреты/ключи в конфиге есть, cloud key хранится как обычная строка; `.env` игнорируется, но пример содержит небезопасные дефолты.**  
`config.py:119-141,187,264` (секреты/ключи); `.env.example` содержит `SECRET_KEY=change-me-in-production` и пустые/локальные дефолты (`.env.example:39-45,104-113`). `.gitignore` игнорирует `.env`, ключи, логи, данные, audit, runs (`.gitignore:21-173`).  
*Риск для CKB:* при реальном включении local auth/CKB потребуется обязательная ротация/установка секретов.

**M4. CONFIRMED — Хранилище оригиналов локальное, с защитой от path traversal при чтении, но без шифрования на диске.**  
`storage/case_files.py:38-95` нормализует имя (`_safe_name`), хранит по `case_id/sha256_prefix_name`, `resolve` блокирует выход из корня (`:81-95`). Удаление — локальный `rmtree` (`:96-103`). Шифрования/ACL на уровне FS в коде нет (UNKNOWN на уровне ОС).  
*Риск для CKB:* при компрометации ОС/диска CKB-данные и оригиналы читаемы.

**M5. CONFIRMED — Run manifests собирают метаданные окружения и вызывают `git` subprocess.**  
`backend/app/harnesses/run_manifest.py:16-83` собирает git commit через `subprocess.run([git, rev-parse, HEAD])`, версии пакетов, настройки. Это локально и метаданные-only по коду, но manifest-пайплайн CKB нужно держать без PII/текстов документов.

**M6. HYPOTHESIS — `injection_guard`/transformers stack может требовать скачивания модели при первом использовании.**  
`config.py:291-298` задаёт внешнее имя модели HF (`meta-llama/Llama-Prompt-Guard-2-86M`), guard выключен по умолчанию. Код загрузки модели в этом файле не просмотрен; при включении возможен сетевой fetch зависимости/весов.  
*Риск для CKB:* нельзя включать без локального зеркала/предзагруженных весов и проверки egress.

### Низкие / наблюдения

**L1. CONFIRMED — CORS ограничен списком из настроек (по умолчанию localhost), но wildcard/небезопасные значения не валидируются логикой.**  
`config.py:499-570` разбирает `cors_origins` строку; default localhost (`:503`). В `main.py:247-254` передаётся как есть.  
*Риск:* неверная конфигурация может расширить browser surface.

**L2. CONFIRMED — Rate limiting есть, но зависит от настройки и прокси-окружения.**  
`main.py:235-245` включает slowapi limiter при `rate_limit_enabled`. Для CKB этого недостаточно как control против exfiltration/IDOR.

**L3. CONFIRMED — MCP placeholder пустой; агентовых shell-tools в app не обнаружено.**  
`backend/app/mcp/__init__.py` пустой; `rg` по `subprocess/os.system/shell/Popen` в `app/mcp|agents|harnesses` дал только `run_manifest` и `evolution/sandbox` policy (**CONFIRMED**).

## 5. Требования безопасности к CKB (must/should)

### Must (блокирующие для включения)
1. **Local-only by construction:** CKB использует только локальные провайдеры (Ollama/local embeddings/local Qdrant). Запретить любой cloud/remote endpoint при `allow_cloud_llm=false`; наследовать `fav.startup.check_local_only` и добавить проверку всех CKB-специфичных URL. (`config.py:150-186`, `fav/startup.py:41-77`, `llm/__init__.py:51-90`)
2. **Case/tenant isolation:** все CKB read/write API и репозитории фильтруют по `case_id` + owner/tenant/role; `can_access_case` применяется фактически. В off-mode CKB доступен только в single-user локальном профиле, явно задокументированном. (`auth/access.py:11-24`, `api/routes/cases.py` pattern)
3. **No PII/document text in logs/traces/audit:** audit хранит только IDs/статусы/хэши; run manifests/metrics/ошибки не содержат текст документов и извлечённые факты с PII. (`audit/chain.py:4-73`, `main.py:352-365`)
4. **Untrusted-input boundary:** документы/фрагменты считаются данными, не инструкциями; CKB prompts должны явно разделять instructions/data и не выполнять команды из контента. Инъекции помечаются и не повышают привилегии. (`ingestion/injection.py:1-24,85-106`, `ingestion/pipeline.py:196-201`)
5. **No agent shell/filesystem tools:** MCP/agent runtime для CKB не даёт произвольный shell, запись вне sandbox/workspace, сетевые инструменты. (`mcp/__init__.py`, `harnesses/evolution/sandbox.py:18-48`)
6. **Safe parsing limits:** размер, число страниц, таймауты, лимиты на извлечённый текст/таблицы/JSON, fail-closed на повреждённых файлах; неподдерживаемые форматы отклоняются явно. (`config.py:458-483`, `ingestion/extract.py:167-206`)
7. **Secrets/config hygiene:** обязательный непустой secret при `AUTH_MODE=local`; запрет дефолтного `SECRET_KEY` в runtime; отдельный CKB feature flag default off.

### Should
- Шифрование диска/каталога данных (OS-level) и отдельный путь для CKB артефактов внутри `data/`.
- Версионирование/бэкап только локальный, с контролем доступа, без выгрузки в облако.
- Явная модель доверия для OCR/парсеров (обновления, sandbox/containerization) — HYPOTHESIS/вне текущего кода.
- Для semantic guard — только локально предзагруженная модель, без runtime download.

## 6. Блокеры (до начала реализации/включения CKB)

| ID | Блокер | Почему блокирует CKB | Evidence |
|---|---|---|---|
| B1 | Нет фактической case isolation в case endpoints/repo | CKB будет раскрывать чужие дела при auth=local | `api/routes/cases.py:271-470`, `db/repositories.py:53-117`, `auth/access.py:11-24` |
| B2 | Auth off by default | Любой доступ к API = доступ к CKB данным в shared окружении | `config.py:115-118`, `auth/rbac.py:39-43` |
| B3 | Audit API не case-scoped | Метаданные CKB/кейсов видны всем admin | `api/routes/audit.py:14-35` |
| B4 | Неполная поддержка форматов XLSX/PPTX/EML | Если CKB должен ingest эти типы, текущий extractor их не примет | `ingestion/extract.py:167-205` |
| B5 | Prompt-injection защита только warning/regex | Недоверенный документ может влиять на CKB extraction/summarization | `ingestion/injection.py:29-106`, `ingestion/pipeline.py:196-201` |
| B6 | Не определён hard egress deny-list для всех CKB URL/моделей | Риск случайного внешнего вызова при расширении CKB | `llm/openai_provider.py:200-248`, `config.py:291-298` |

## 7. Конкретные проверки / тесты (предложение)

### Безопасные проверки (можно выполнять локально, без изменения данных)
1. **Network-off smoke (manual):** отключить сеть; запустить backend с `LLM_PROVIDER=mock`, `EMBEDDING_PROVIDER=mock`, `OLLAMA_ENABLED=false`, `ALLOW_CLOUD_LLM=false`; проверить `/api/health`, создание дела, загрузку TXT/PDF/DOCX. Ожидание: нет внешних HTTP вызовов, система стартует.
2. **Config guard test:** `AUTH_MODE=off/local`, `ALLOW_CLOUD_LLM=false/true`, `LLM_PROVIDER=openai` без ключа/с cloud off — убедиться, что фабрика возвращает mock/ошибку по политике (`llm/__init__.py:51-90`).
3. **Local-only URL test:** `OLLAMA_BASE_URL=https://example.invalid` при `OLLAMA_ENABLED=true` должен падать на startup (`fav/startup.py:63-77`).
4. **Case isolation test (после реализации CKB):** два пользователя, два дела; user A не должен читать/искать/видеть CKB user B (API 404/403 по политике).
5. **Audit scope test:** admin не должен видеть audit другого tenant/case вне разрешения; audit записи не содержат текст документов.
6. **PII/logging test:** включить debug/log capture; загрузить документ с маркерами PII; убедиться, что в логах/audit/manifests нет текста документа/PII.
7. **Prompt injection fixtures:** документы с "ignore previous instructions/system prompt/role switch" должны получать `injection_warning`; CKB extraction должен помечать факты как `needs_review`/не исполнять инструкции.
8. **Malformed file fuzz (ограниченно):** битые PDF/DOCX/HTML/JSON, большой файл, много страниц, глубокие таблицы DOCX; ожидание: контролируемая ошибка, без зависания/краша процесса.
9. **Path traversal test:** попытка загрузки/скачивания с именем `../../x` и прямой доступ к storage path; ожидание: `_safe_name`/`resolve` блокируют выход (`storage/case_files.py:38-95`).
10. **Subprocess surface review:** подтвердить отсутствие `shell=True`/произвольных команд; зафиксировать allowlist бинарников (tesseract, git, nvidia-smi).

### Что проверить при network-off отдельно (критично для CKB)
- Не выполняются DNS/HTTP запросы при mock/local режиме.
- Не происходит скачивания embedding/rerank/injection-guard моделей.
- Ollama/Qdrant обращаются только к loopback/локальному сокету.
- OpenAI provider не создаётся/не вызывается при `ALLOW_CLOUD_LLM=false`.

## 8. Критические находки, блокирующие CKB

1. **C1 / B1 — отсутствует фактическая case isolation в API/репозитории** (блокер shared/multi-user CKB).
2. **C2 / B2 — auth выключен по умолчанию** (блокер безопасного включения CKB вне single-user демо).
3. **C3 / B3 — audit endpoint не case-scoped** (риск утечки метаданных CKB/дел).
4. **H3 / B4 — нет ingest для XLSX/PPTX/EML** (функциональный блокер, если CKB должен принимать эти форматы).
5. **H4 / B5 — prompt injection защита неполная для LLM/CKB pipeline** (блокер доверенного автоматического построения knowledge wiki).

## 9. UNKNOWN / ограничения аудита

- UNKNOWN: реальная сетевая изоляция на уровне ОС/контейнера/фаервола (в репозитории не видно system firewall/deployment enforcement, кроме local-only кода и скриптов).
- UNKNOWN: используются ли XLSX/PPTX/EML в целевом CKB объёме; в текущем extractor они не поддерживаются.
- UNKNOWN: где и как запускаются модельные веса OCRia/rerank/embedding/injection-guard в production (локальный каталог/скачивание). Для HF/transformers возможен egress при первом скачивании.
- UNKNOWN: фактическая политика владения legacy cases (`owner_id` null) при `AUTH_MODE=local` — код содержит явную неопределённость (`auth/access.py:17-23`).
- UNKNOWN: есть ли централизованное redaction/log scrubbing для исключений сторонних библиотек.
- UNKNOWN: полнота покрытия тестами именно для CKB-сценариев (CKB ещё не реализован; существующие тесты не запускались в этом аудите).

## 10. Команды/результаты (только read-only)

- `Get-ChildItem -Name D:\courtdraft-ai-t1079` — обзор структуры репозитория.
- `rg -n "httpx|requests|openai|anthropic|http://" backend/app --glob "*.py"` — найдены HTTP-клиенты/URL (Ollama/OpenAI/Qdrant/rerank/llm_guard/corpus URL и т.д.).
- `rg -n "subprocess|os.system|shell=True|Popen|create_subprocess" backend/app --glob "*.py"` — найдены `subprocess.run` в `llm/preflight.py`, `licensing/machine_id.py`, `ingestion/ocr.py`, `harnesses/run_manifest.py`.
- `Get-Content .gitignore/.env.example` — подтверждены ignore-правила и шаблон конфигурации.
- `rg -n "can_access_case|owner_id" ...` — `can_access_case` не используется вне `auth/access.py`.
- `rg -n "backup|restore|dump|pg_dump" scripts backend deploy ...` — найдены VM deploy backup/restore скрипты.
- Полный `pytest` **не запускался** (по ограничению задачи).

## 11. Риски выполнения (для самого аудита)

- Не выполнялись динамические проверки с отключённой сетью и не запускались тесты; выводы по runtime-поведению частично основаны на статическом анализе.
- Могут существовать дополнительные сетевые вызовы в не просмотренных модулях/зависимостях вне `backend/app` (HYPOTHESIS), но прямые признаки в `backend/app` собраны поиском.
- Формулировки про CKB основаны на текущем коде и названии/плане CKB в `docs/audit/*`; специфика продуктового поведения CKB вне кода может отличаться.
