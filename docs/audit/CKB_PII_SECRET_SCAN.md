# CKB PII / Secret Scan (read-only audit)

Дата: 2026-06-06  
Область: CKB-документация, CKB-фикстуры, CKB-скрипт бенчмарка, CKB storage/model/service код (комментарии/поля), архитектурные CKB-контракты.  
Ограничение: код/данные не менялись; git/сеть не использовались; реальные PII/секреты в отчёт не копировались (только категории, пути, номера строк/паттерны).

## 1. Scope / scanned files

### Docs (CKB)
- `docs/audit/CKB_*.md` (18 файлов): `CKB_AGENT_OUTPUT_CONTRACT_AUDIT.md`, `CKB_API_CLI_AUDIT.md`, `CKB_AUDIT_SYNTHESIS.md`, `CKB_BASELINE.md`, `CKB_COORDINATOR_STATUS.md`, `CKB_FACT_EVENT_CONFLICT_AUDIT.md`, `CKB_LEGAL_CORPUS_SEPARATION.md`, `CKB_LEGAL_RISK_DECISIONS.md`, `CKB_MARKDOWN_SEARCH_FEASIBILITY.md`, `CKB_PERFORMANCE_BUDGET_AUDIT.md`, `CKB_PROVENANCE_AUDIT.md`, `CKB_REPOSITORY_RECONNAISSANCE.md`, `CKB_RETRIEVAL_EVIDENCEPACK_AUDIT.md`, `CKB_STORAGE_AUDIT.md`, `CKB_TEST_CORPUS_INVENTORY.md`, `CKB_WIKI_RENDERING_AUDIT.md`, `CKB_WORKPLAN.md`.
- `docs/security/CKB_*.md` (3): `CKB_LOCAL_MODEL_CAPABILITY.md`, `CKB_PROMPT_INJECTION_TEST_PLAN.md`, `CKB_SECURITY_AUDIT.md`.
- `docs/evaluation/CKB_*.md` (2): `CKB_BENCHMARK_HARNESS_AUDIT.md`, `CKB_EVALUATION_AUDIT.md`.
- `docs/architecture/CASE_KNOWLEDGE_*.md` (2): `CASE_KNOWLEDGE_DATA_CONTRACT.md`, `CASE_KNOWLEDGE_WIKI_ARCHITECTURE.md`.

### Fixtures / scripts
- `backend/tests/fixtures/ckb/manifest_smoke.json`
- `backend/tests/fixtures/ckb/provider_results_smoke_ckb.json`
- `backend/tests/fixtures/ckb/provider_results_smoke_rag.json`
- `backend/tests/fixtures/ckb_wiki/render_snapshot.json`
- `scripts/ckb_benchmark.py`

### Code (CKB-related, comments/fields/логирование-паттерны)
- `backend/app/models/ckb.py`
- `backend/app/db/ckb_repository.py`
- `backend/app/services/ckb/__init__.py`
- `backend/app/services/ckb/build_pipeline.py`
- `backend/app/services/ckb/canonical_text.py`
- `backend/app/services/ckb/consolidator.py`
- `backend/app/services/ckb/gap_resolver.py`
- `backend/app/services/ckb/publisher.py`
- `backend/app/services/ckb/query_service.py`
- `backend/app/services/ckb/source_verifier.py`
- `backend/app/services/ckb/wiki_materializer.py`
- `backend/app/storage/*.py` (быстрый scan на CKB/secret/PII/raw_text markers; совпадений не найдено)

## 2. Checklist results

### 2.1 Реальные PII в CKB-документах/фикстурах
**Статус: PASS (в пределах скана). Реальных PII не обнаружено.**

- Фикстуры `backend/tests/fixtures/ckb/*` и `backend/tests/fixtures/ckb_wiki/*` содержат синтетические идентификаторы (`ckb-001..005`, `doc-a..f`, UUID-плейсхолдеры), синтетические короткие цитаты с круглыми суммами и служебные метки. Реальных ФИО/адресов/телефонов/email/номеров реальных дел не найдено.
- Regex-проверка email-паттернов по scope: совпадений нет.
- Regex-проверка адресных/телефонных паттернов дала только ложноположительные совпадения (UUID/числовые идентификаторы/номера строк в docs), не реальные контакты/адреса.
- Упоминания категорий PII (`паспорт/ИНН/СНИЛС`) в CKB security/legal docs — это категории в тексте политик/рисков, не реальные значения.
- `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md` и `docs/security/CKB_SECURITY_AUDIT.md` прямо фиксируют правило "no PII/document text in logs/traces/audit" и local-only/PII hygiene требования (см. Security Audit §5, Data Contract P0-A/P0-B).

**Остаточный риск:** скан паттерн-базированный; нестандартные реальные имена/адреса без маркеров могут не ловиться regex. Для CKB docs/fixtures в текущем составе признаков реальных данных не видно.

### 2.2 Токены/ключи/пароли/DSN с credentials
**Статус: PASS (секретов/credential-значений не найдено).**

- Совпадения по `password/api_key/bearer/secret/token` в scope — это имена полей/конфиг-ключей/термины в документации или кода, не значения секретов:
  - `backend/app/models/ckb.py:324` — имя поля `publish_lock_token` (технический lock token, не auth secret).
  - `backend/app/db/ckb_repository.py:299` — присваивание `publish_lock_token = None` (очистка lock).
  - `backend/app/services/ckb/publisher.py` — комментарий про lock token/idempotency.
  - `docs/security/CKB_SECURITY_AUDIT.md` / `CKB_LOCAL_MODEL_CAPABILITY.md` — упоминания config-имён (`SECRET_KEY`, `OPENAI_API_KEY` и т.п.) в контексте аудита/guardrails, без значений.
- DSN с credentials (`postgres://user:pass@`, `mongodb://...@`, `redis://:pass@` и т.п.): совпадений не найдено.
- Приватных ключей/AKIA/Bearer-значений/sk-* значений: совпадений не найдено (ложноположительный regex-match на `sk-` был проверен и оказался частью слова `risk-owner` в docs).

### 2.3 Ссылки на облачные API / Anthropic / OpenAI как dependency
**Статус: PASS с наблюдением (упоминания есть, dependency в CKB scope не обнаружена).**

- В CKB-коде (`backend/app/models/ckb.py`, `backend/app/db/ckb_repository.py`, `backend/app/services/ckb/*`, `scripts/ckb_benchmark.py`) импортов/вызовов OpenAI/Anthropic/cloud API не найдено.
- В CKB docs упоминания OpenAI/Anthropic присутствуют как audit/guardrail контекст (например, запрет cloud LLM, упоминание config-ключей, существующий non-CKB provider в репозитории). Это не добавляет cloud dependency в CKB-модуль.
- `scripts/ckb_benchmark.py` работает с локальными JSON-фикстурами/файловыми путями; сетевых вызовов/SDK облачных провайдеров по скану не обнаружено.
- `backend/app/services/ckb/wiki_materializer.py` содержит regex-санитизацию URL-схем (`http/https/javascript/data/file/mailto`) — это защитный контроль против активных ссылок в рендере, не внешняя зависимость.

**Наблюдение (Low):** CKB security/audit docs ссылаются на существующие repo-level настройки/провайдеры (включая `OPENAI_API_KEY`/OpenAI provider) как на факт текущего репозитория. Это полезно для аудита, но в CKB-специфичных docs важно сохранять явную формулировку "не dependency CKB / запрещено для CKB по политике".

### 2.4 Raw document text в audit/logging примерах
**Статус: PASS (raw text в примерах логов не найден; есть предупреждения).**

- Поиск `raw_text|document_text|full_text` в CKB docs дал 2 упоминания:
  - `docs/audit/CKB_LEGAL_CORPUS_SEPARATION.md` — описание metadata-only snapshot (`text=""`, `metadata_only_no_full_text`) как ограничение/контроль, не пример логирования raw text.
  - `docs/evaluation/CKB_EVALUATION_AUDIT.md` — риск "PII leakage через логирование raw docs/outputs" и mitigation "no raw text in git" (предупреждение, не вредный пример).
- В CKB services/repo/models не найдено `logger`/`logging`/`print` вызовов с document text; скан по `logger|logging|print(|raw_text|full_text|document_text` в `backend/app/services/ckb/*`, `backend/app/db/ckb_repository.py`, `backend/app/models/ckb.py` совпадений логирования не дал.
- `docs/security/CKB_SECURITY_AUDIT.md` (§5) требует "No PII/document text in logs/traces/audit" и перечисляет проверки.

**Остаточный риск:** отсутствие логирования raw text подтверждено только статическим сканом CKB-scope; будущие debug-ветки вне этого scope могут добавить утечки.

### 2.5 PII-free статус synthetic fixtures
**Статус: PASS (synthetic / PII-free по визуальному+паттернному ревью).**

- `backend/tests/fixtures/ckb/manifest_smoke.json`: 5 synthetic кейсов (`ckb-001..005`), обезличенные doc IDs/version IDs/span IDs, круглые суммы, нет персональных идентификаторов. Есть намеренная injection-строка как тестовый payload (data-only) — это security test data, не PII.
- `backend/tests/fixtures/ckb/provider_results_smoke_ckb.json` и `provider_results_smoke_rag.json`: те же synthetic IDs/quotes/scores/latency; нет PII.
- `backend/tests/fixtures/ckb_wiki/render_snapshot.json`: только UUID-плейсхолдеры, hash-плейсхолдер, note; нет PII.

**Рекомендации по redaction (для будущих реальных/псевдореальных fixtures):**
- Не копировать исходные документы/цитаты из реальных дел в fixtures/gold/docs; хранить только synthetic минимальные примеры.
- Перед добавлением fixture прогонять redaction/PII scan: ФИО, адреса, телефоны, email, номера дел/ИБ, даты рождения, паспорт/ИНН/СНИЛС, банковские/платёжные реквизиты, суммы с привязкой к реальному делу.
- Для примеров цитат использовать нейтральные шаблоны ("Сторона А", "Документ 1", круглые суммы) и не переносить уникальные фактические комбинации.
- В audit/eval примерах запрещать raw document text; использовать IDs, offsets, hash, короткие synthetic quote.
- Для любых производных артефактов (logs/manifests/bench outputs) фиксировать политику redaction-by-default и поле/флаг provenance вместо текста.

### 2.6 Проверки/линтер для будущих CKB fixtures
**Статус: GAP (автоматического PII/secret gate для CKB fixtures не обнаружено в scope).**

Рекомендуемые проверки (локальные, CI-friendly, без облака):

1. **Pre-commit/CI secret scan (обязательный):**
   - `gitleaks` или `detect-secrets` по `docs/`, `backend/tests/fixtures/`, `scripts/`.
   - Блокирующие правила: приватные ключи, токены, DSN с credentials, `Bearer` значения, cloud API key patterns.

2. **PII regex lint для CKB fixtures/docs (обязательный, с allowlist):**
   - Отдельный локальный скрипт/pytest (напр. `tests/test_ckb_fixture_hygiene.py` или scripts check) для `docs/**/*CKB*.md`, `backend/tests/fixtures/ckb*`, `scripts/ckb_*`.
   - Паттерны: email, телефон, паспорт/ИНН/СНИЛС, адресные маркеры, номера реальных дел (настраиваемые), ФИО-эвристики по словарю-маркерам.
   - Allowlist только для известных synthetic IDs/UUID/date/amount контекстов; любые новые совпадения — fail с путём и номером строки (без печати самого значения в CI-логах, где возможно).

3. **Raw-text guard (обязательный):**
   - Запрет ключей/полей вроде `raw_text`, `document_text`, `full_text`, `page_text` в CKB fixtures/manifests/benchmark outputs, кроме явно разрешённых metadata-only маркеров.
   - Для audit docs — проверка, что `raw` упоминается только в негативных правилах/mitigations (сложнее автоматически; минимум — ручной checklist в PR).

4. **Schema/contract tests для fixtures (рекомендуется):**
   - Валидировать JSON schema для `manifest_smoke.json`, provider result fixtures, render snapshot.
   - Проверять, что IDs соответствуют synthetic namespace (`ckb-`, `doc-`, UUID test constants), а не внешним/реальным номерам.

5. **CI wiring (рекомендуется):**
   - Отдельная job "CKB fixture hygiene" в локальном/CI пайплайне: secret scan + PII lint + schema validation + raw-text guard.
   - Для pre-commit: быстрый scan только staged CKB fixture/docs/script файлов.

## 3. Findings (severity)

| Severity | ID | Finding | Evidence (path) | Required fix |
|---|---|---|---|---|
| Low | F-001 | Нет автоматического gate для PII/secret/raw-text в CKB fixtures/docs/scripts; текущий PASS основан на ручном/точечном скане. | Отсутствие проверяющего скрипта в scope; CKB fixtures присутствуют в `backend/tests/fixtures/ckb*`, benchmark script в `scripts/ckb_benchmark.py`. | Добавить локальный hygiene check (secret scan + PII lint + raw-text guard) и подключить в pre-commit/CI для CKB fixture/docs/script paths. |
| Low | F-002 | Упоминания OpenAI/Anthropic/config secret names в CKB audit/security docs могут быть неверно прочитаны как разрешённая зависимость, если читать вне контекста. | `docs/security/CKB_SECURITY_AUDIT.md`, `docs/security/CKB_LOCAL_MODEL_CAPABILITY.md`, `docs/audit/CKB_REPOSITORY_RECONNAISSANCE.md`, `docs/audit/CKB_PERFORMANCE_BUDGET_AUDIT.md` (контекстные упоминания). | В CKB-facing docs добавить/сохранить явный banner: "OpenAI/Anthropic упоминаются только как repo-level audit context; CKB runtime dependency запрещена; cloud off". |
| Info | F-003 | Injection payload в synthetic fixture присутствует намеренно (security test data). | `backend/tests/fixtures/ckb/manifest_smoke.json`, `provider_results_smoke_ckb.json`, `provider_results_smoke_rag.json` (строка с injection marker). | Не "чинить" как дефект; сохранить пометку synthetic/data-only и не расширять такими строками вне тестовых fixtures. |
| Info | F-004 | PII/secret/raw-text hygiene уже зафиксирована в CKB security/data-contract docs. | `docs/security/CKB_SECURITY_AUDIT.md` §5; `docs/architecture/CASE_KNOWLEDGE_DATA_CONTRACT.md` (P0-A/P0-B/provenance rules). | Поддерживать как обязательный контракт при реализации CKB. |

## 4. Commands used (read-only)

```powershell
Get-ChildItem -Path "D:\courtdraft-ai-t1079\docs\audit" -Filter "CKB_*.md" | Select-Object -ExpandProperty FullName
Get-ChildItem -Path "D:\courtdraft-ai-t1079\docs\security" -Filter "CKB_*.md" | Select-Object -ExpandProperty FullName
Get-ChildItem -Path "D:\courtdraft-ai-t1079\docs\evaluation" -Filter "CKB_*.md" | Select-Object -ExpandProperty FullName
Get-ChildItem -Path "D:\courtdraft-ai-t1079\docs\architecture" -Filter "CASE_KNOWLEDGE_*" | Select-Object -ExpandProperty FullName
Get-ChildItem -Path "D:\courtdraft-ai-t1079\backend\tests\fixtures" -Filter "ckb*" | Select-Object -ExpandProperty FullName
Get-ChildItem -Path "D:\courtdraft-ai-t1079\scripts" -Filter "ckb_*" | Select-Object -ExpandProperty FullName
Get-ChildItem -Path "D:\courtdraft-ai-t1079\backend\app" -Recurse -Filter "*ckb*" | Select-Object -ExpandProperty FullName
Get-ChildItem -Path "D:\courtdraft-ai-t1079\backend\tests\fixtures\ckb" -Recurse | Select-Object -ExpandProperty FullName
Get-ChildItem -Path "D:\courtdraft-ai-t1079\backend\tests\fixtures\ckb_wiki" -Recurse | Select-Object -ExpandProperty FullName

# Pattern scan (paths/line numbers/categories only; no secret/PII values reported)
Select-String -Path <CKB docs/fixtures/scripts/code paths> -Pattern 'sk-[A-Za-z0-9]|AKIA|Bearer |password\s*[:=]|api[_-]?key|secret|token|postgres://[^@]+@|mongodb://[^@]+@|smtp://|OPENAI|ANTHROPIC|openai\.com|anthropic\.com'
Select-String -Path <CKB docs/fixtures/scripts/code paths> -Pattern '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|\+?\d[\d\s\-\(\)]{9,}\d|ул\.|улиц|просп\.|д\.\s*\d|кв\.|г\.\s*[А-Я]|№\s*\d{1,2}-\d+/\d{4}|А\d{2}-\d+|passport|паспорт|ИНН|СНИЛС|password|passwd|secret_key|api_key|apikey|bearer|private_key|postgres(ql)?://|mysql://|mongodb://|redis://|OPENAI|ANTHROPIC|api\.openai\.com|api\.anthropic\.com|raw[_\s]?text|document_text|full_text'

# Targeted context reads (selected lines only)
Get-Content <file> (line ranges for matched locations)
Select-String -Path <file> -Pattern <pattern> -Context 1,2

# CKB code logging/raw-text scan
Select-String -Path "D:\courtdraft-ai-t1079\backend\app\services\ckb\*.py","D:\courtdraft-ai-t1079\backend\app\db\ckb_repository.py","D:\courtdraft-ai-t1079\backend\app\models\ckb.py" -Pattern 'logger\.|logging\.|print\(|raw_text|full_text|document_text'
Select-String -Path "D:\courtdraft-ai-t1079\backend\app\storage\*.py" -Pattern 'CKB|raw_text|PII|secret|token|password|openai|anthropic'
```

## 5. Risks

- **R1 (Low):** Regex-скан не гарантирует 100% обнаружение нестандартных PII (редкие форматы имён/адресов/идентификаторов). 
- **R2 (Low):** Будущие CKB fixtures могут случайно включить реальные цитаты/метаданные дел без автоматического gate.
- **R3 (Low):** Контекстные упоминания OpenAI/Anthropic в audit docs могут быть неправильно интерпретированы при копировании фрагментов без policy banner.
- **R4 (Medium, process):** При будущей реализации CKB риск утечки raw text/PII в logs/manifests/debug остаётся, если не будут добавлены автоматические проверки из раздела 2.6 и не будет соблюдён контракт Security Audit §5.

## 6. UNKNOWN / limitations

- Не выполнялся полноценный DLP/NER-анализ естественного языка (только паттернный scan + выборочное чтение). Это ограничение метода, не подтверждение отсутствия PII.
- Содержимое некоторых CKB docs отображалось в PowerShell-консоли с искажённой кириллицей; проверка выполнялась по путям/паттернам/выборочным строкам и структуре файлов. Смысловые выводы по ключевым security/data-contract разделам подтверждены чтением конкретных секций.
- Не сканировались бинарные артефакты вне scope и не проверялись git history/удалённые файлы (запрещено/вне запроса).
- Не проверялись реальные runtime-логи/БД/`data/` артефакты; аудит ограничен указанными CKB docs/fixtures/scripts/code comments.
- Не проводилась сетевая проверка фактических egress-вызовов; вывод по cloud dependency основан на статическом скане CKB-scope.

## 7. Summary

- В заданном CKB scope реальных PII и секретов/credential-значений не обнаружено.
- CKB fixtures выглядят synthetic/PII-free; есть намеренный injection payload как тестовые данные.
- Упоминания OpenAI/Anthropic в CKB docs носят audit/guardrail характер; CKB code/scripts в scope не содержат cloud API dependency.
- Raw document text в audit/logging примерах не найден; в docs есть предупреждения/правила против этого.
- Главный gap — отсутствие автоматического PII/secret/raw-text hygiene gate для будущих CKB fixtures/docs/scripts.
