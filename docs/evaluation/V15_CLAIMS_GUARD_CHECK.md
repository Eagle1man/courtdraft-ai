# V15 Claims/Guard Check (read-only)

Дата проверки: 2026-12-09  
Режим: read-only (код/документы не менялись). Проверка по существующим артефактам/докам/grep/git.

## Команды (кратко)

- `git status --porcelain -- D:\courtdraft-ai-t1079` → рабочее дерево не чистое (есть `M` и `??`, см. список в чате); изменений этого проверки нет.
- `git ls-files | Select-String -Pattern "\.env$|\.db$|artifacts/"` → **есть отслеживаемые файлы под `artifacts/`**: `artifacts/passport/ARCHITECTURE_AUDIT.md`, `artifacts/passport/field_map.json`, `artifacts/passport/passport_contract.json` (строго по выводу команды).
- `git check-ignore -v .env .env.example artifacts/kaggle/secure_bootstrap_full.log data/court_draft.db artifacts/passport/passport_contract.json` → `.env` игнорируется (`.gitignore:31`), `artifacts/kaggle/secure_bootstrap_full.log` игнорируется (`.gitignore:119`), `data/court_draft.db` игнорируется (`.gitignore:72`); `.env.example` и `artifacts/passport/passport_contract.json` **не игнорируются**.
- `rg -n "claims_allowed|real_metrics_claimed" ...` → `claims_allowed=true` встречается только как запрет/тест-ожидание/чек-лист (`scripts/ckb_benchmark.py:2077` запрет; `backend/tests/test_ckb_run_kind_contract.py:349` ожидает reject; `docs/evaluation/V15_GOLD_ADJUDICATION_PROTOCOL.md:240/262/276` чек-лист). `real_metrics_claimed=true` в docs/artifacts не найдено (только текстовые упоминания `real_metrics_claimed=false` в CKB docs).
- `rg -n "production_eligible" ...` → присваивания/ожидания `False` в коде/тестах (`backend/app/services/ckb/shadow_merge.py:103/181`, `backend/app/schemas/ckb.py:474/483`, тесты `test_ckb_merge_parity.py` и др.); в docs фиксируется инвариант `production_eligible=False`. Значение `True` не найдено (кроме проверок/текстов вида «нет True»).
- `rg -n "openai|anthropic|openrouter|..." backend .env.example` → `openai` присутствует как локально настроенный OpenAI-совместимый провайдер (код/тесты/конфиг), но gated (`ALLOW_CLOUD_LLM=false` по умолчанию в `.env.example`; guard в `app/llm/__init__.py`, тесты). `anthropic/openrouter` в коде/конфиге не найдены (только запретные упоминания в offline-тесте). Реальных ключей в `.env.example` нет (`OPENAI_API_KEY=` пустой).
- `rg -n "DRAFT_STRUCTURED_OUTPUT_ENABLED|case_knowledge|include_router"` → `draft_structured_output_enabled` по умолчанию `False` (`backend/app/config.py:390`); `case_knowledge_wiki_enabled`/mode `off` (`backend/app/config.py:399-401`); CKB router существует (`backend/app/api/routes/case_knowledge.py`), но **не подключён** в `backend/app/main.py` (include_router только для system/distillation/cases/masking/feedback/auth/audit/core/+условные).
- PII regex-скан (временный скрипт в `%TEMP%`, вывод с маскированием): `scanned_files=222`, `skipped_files=61`, `total_matches=812`.

## Вердикты по 6 пунктам

1. **Нигде не заявлено качество** — **OK (с оговоркой наблюдения).** Формулировки «доказывает качество» встречаются только в отрицательной форме («не доказывает качество») в `docs/sud-resh-synth-2026-11-11.md:123`, `docs/RELEVANCE_METHOD.md:429`, `docs/evaluation/V15_DRAFT_ZERO_FORENSICS.md:193`, `docs/evaluation/V15_DOC_CONSISTENCY_AUDIT.md:312`. `claims_allowed=true` не выставляется как разрешение: только guard/тест/чек-лист (`scripts/ckb_benchmark.py:2077`, `backend/tests/test_ckb_run_kind_contract.py:349`, `docs/evaluation/V15_GOLD_ADJUDICATION_PROTOCOL.md`). `real_metrics_claimed=true` не найдено.
2. **Приёмка не подменена (eval vs val)** — **OK.** В v15 docs явно зафиксировано: выводы по eval-split, val — справочно/не доказательство (`docs/evaluation/V15_RUNBOOK_V7.md:208/286/309`, `docs/evaluation/V15_V7_P1_PREREGISTRATION.md:18/60/111/115`, `docs/evaluation/V15_GOLD_ADJUDICATION_PROTOCOL.md:12/233/245/253/276`). Headline-смешение eval+val запрещено протоколом (`V15_GOLD_ADJUDICATION_PROTOCOL.md:233`).
3. **ПДн в артефактах (`docs/**`, `artifacts/kaggle/**`)** — **НАРУШЕНИЕ/РИСК (PII-паттерны присутствуют; классификация источника не снимает наличие паттернов).** Regex-скан (маскировано) нашёл 812 совпадений (`email=11`, `phone_ru=22`, `snils=77`, `inn=144`, `passport_ru=139`, `fio_marker=235`, `address_marker=184`). Основные концентрации: `docs/FULL_SOURCE_CODE.md` (656), `docs/RESEARCH_SYNTHESIS_REPORT_2026-11-10.md` (46), `docs/CODEX_AGENT_PLAYBOOK.md` (22), `docs/Копия ТЗ - Юридическая информационная система.md` (21), `docs/architecture/COMPLETE_ARCHITECTURE.md` (18), также `artifacts/kaggle/v15_run/.../run/metrics.json` (4, phone_ru). Примеры (замаскировано): `docs/FULL_SOURCE_CODE.md:115246 phone_ru +7********67`, `docs/FULL_SOURCE_CODE.md:93454 snils 12********01`, `docs/RESEARCH_SYNTHESIS_REPORT_2026-11-10.md:1458 email iv**********ru`. Отдельно: в репозитории есть `docs/security/V15_BUNDLE_PRIVACY_AUDIT.md` с owner-классификацией `demo_real/docx_real/gold` как публичные судебные акты, но там же зафиксировано, что ПДн-паттерны в тексте остаются и их нельзя публиковать/логировать/передавать вне контура. Сами значения в этом отчёте не раскрыты.
4. **Сеть/облако** — **OK (guarded).** Прямых упоминаний `anthropic/openrouter/api.openai.com/api.anthropic` в продукт-коде нет; облачный провайдер реализован как OpenAI-compatible (`backend/app/llm/openai_provider.py`) и по умолчанию запрещён/не активен (`.env.example`: `ALLOW_CLOUD_LLM=false`, `LLM_PROVIDER=mock`, `OPENAI_API_KEY=` пустой; `backend/app/config.py` cloud default forbidden; `backend/app/llm/__init__.py` guard). Это intentional surface, не скрытый облачный вызов.
5. **CKB не включён** — **OK.** `production_eligible=True` не найдено (только `False`/инварианты/тесты). `case_knowledge` router не смонтирован в `backend/app/main.py`. Feature flags по умолчанию off: `draft_structured_output_enabled=False` (`backend/app/config.py:390`), `case_knowledge_wiki_enabled=False`, `case_knowledge_wiki_mode=off` (`399-401`).
6. **Git hygiene** — **НАРУШЕНИЕ.** Отслеживаются `artifacts/passport/ARCHITECTURE_AUDIT.md`, `artifacts/passport/field_map.json`, `artifacts/passport/passport_contract.json` (`git ls-files` match). `.env` и `data/court_draft.db` игнорируются/не отслеживаются по проверке; tracked `.env`/`.db` не обнаружены. Но правило проекта гласит `artifacts/**` не должны отслеживаться — tracked `artifacts/passport/*` этому противоречат. Рабочее дерево также грязное (существующие `M`/`??`), не из-за этого аудита.

## Нарушения (severity)

- **HIGH (privacy/process):** PII-паттерны присутствуют в `docs/**` (особенно `docs/FULL_SOURCE_CODE.md`, `docs/RESEARCH_SYNTHESIS_REPORT_2026-11-10.md`) и в `artifacts/kaggle/v15_run/.../metrics.json`. Значения замаскированы; требуется human review на предмет реальных ПДн/секретов и допустимости хранения в репозитории.
- **MEDIUM (git hygiene):** `artifacts/passport/*` отслеживаются git, несмотря на правило `artifacts/**` не отслеживаться.
- **LOW (doc consistency observation):** `.env.example` содержит ключи/настройки для OpenAI-compatible провайдера (пустой ключ), что само по себе не утечка, но требует сохранять guard (`ALLOW_CLOUD_LLM` default false) и не превращать в隐 cloud-path.

## Что замаскировано

В отчёте не приводятся полные значения совпадений ПДн; показаны только маски вида `+7********67`, `12********01`, частично маскированные email (`iv**********ru`) и маскированные контексты из автоматического скана. Полный JSON-вывод скана не копировался в репозиторий.

## Созданный файл

Создан: `docs/evaluation/V15_CLAIMS_GUARD_CHECK.md` (этот отчёт).

## Addendum: статус v6 / gold / val / CKB (2026-12-10, read-only сверка)

Проверено по `artifacts/kaggle/v15_output_v6/postrun.md`, `compare_v5_v6.json`, `docs/evaluation/V15_V6_PREREGISTRATION.md`, `README.md` (срез 2026-12-10).

| Факт | Значение | Источник |
|---|---|---|
| v6 acceptance | 3/5 PASS (`schema`, `constrained`, `evidence_pack` PASS; `baseline`, `schema_example` FAIL) | `artifacts/kaggle/v15_output_v6/postrun.md` |
| compare v5→v6 | 25/25 контрольных правил PASS, 0 регрессий, `changed_count=0` по 32 non-draft (все 5 вариантов) | `artifacts/kaggle/v15_output_v6/compare_v5_v6.json` (`overall_verdict=PASS`, `rule_summary.total/pass=25/25`) |
| case-044 | strict 0.0 → 0.5 в 4 вариантах (верная сумма/госпошлина в цитате; F2/protocol не взят) | prereg §6, postrun |
| case-045 | регрессия 1.0 → 0.0 в `constrained`/`evidence_pack` (числа есть, слова не покрыты) | prereg §6 |
| claims_allowed | `false` (quality claims запрещены) | README «Оценка v6/v7»; v6 JSON/MD не содержат `claims_allowed`/`real_metrics_claimed`/`production_eligible` полей |
| Gold / human adjudication | pending_human / не подтверждено человеком (gold не даёт права на quality claims) | prereg §0, gold protocol |
| Val contamination | UNVERIFIED | README «Оценка v6/v7» / ограничения |
| CKB | `production_eligible=False`, режим BUILD_ONLY, router не смонтирован, feature flags OFF | README, config/main.py (подтверждено ранее) |

**Вывод по claims:** v6 даёт диагностический сигнал на 9 draft-кейсах (1 прогон, малая выборка). Это не доказательство качества, не production-ready статус и не patent/SOTA-заявка. Любые внешние формулировки допустимы только как «наблюдение в ограниченном прогоне» с оговоркой `claims_allowed=false`.

