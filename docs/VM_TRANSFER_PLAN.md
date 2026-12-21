# План переноса локальных исправлений на ВМ (без секретов)

Дата подготовки: 2026-12-11. Источник состояния ВМ: `docs/VM_E2E_STATUS.md`.

## Ограничения

- **Без git на ВМ в этом плане не требуется**, но и локально git не меняем.
- **Секреты не записывать в файлы и не печатать.** Доступ только через env:
  `COURTDRAFT_VM_HOST`, `COURTDRAFT_VM_USER`, `COURTDRAFT_VM_PORT` (опц.),
  `COURTDRAFT_VM_KEY` (опц., путь к ключу), `COURTDRAFT_VM_PROJECT`
  (опц., по умолчанию `/home/orlov/courtdraft-profiles`).
- **`engine.py` и `draft_agent.py` целиком на ВМ не заливать.** На ВМ сборка
  расходится с локальной; восстановление уже делалось точечными патчами.
  После любой заливки обязательны: `py_compile`, `import app.main`,
  `GET /api/health`, сценарная проверка (см. ниже).
- Перед копированием сделать резервную копию затрагиваемых файлов на ВМ.

## Что отстаёт на ВМ (по коммитам локального репо)

Коммиты после подтверждённого на ВМ состояния (ориентир — `35c7729` и заметки
в `docs/VM_E2E_STATUS.md`):

| Коммит | Суть | Риск переноса |
|---|---|---|
| `876de38` | Цена иска: явная цена или подтверждённые требования | `requirements.py` — можно целиком; `engine.py` — **только точечный патч** |
| `b4e495d` | Паспорт: явное подтверждение собранного из иска | Набор файлов; `drafts.py` тянет `app.model_routing` — проверить наличие на ВМ |
| `5838da8` | Gold-site: эргономика разметки дефектов | Только `docs/gold-site/*`, безопасно |
| `b1704c7` | Кодировка: восстановлен русский текст в скриптах/тестах | Скрипты/тесты/сервис, безопасно |
| `47d6065` | Уголовный API: PII-маскирование и понятный 404 | `routes/criminal.py` + `main.py` (точечно/проверить) |
| `ea97f65` | Карточки UI: fact/position, источники, автосборка | `frontend/*`, безопасно |
| `1cb4d35` | Практика судьи: POST вместо ФИО в URL | route+schema+frontend, проверить `main.py` |
| `c29fe8e` | Уголовные шаблоны: preflight | тесты, безопасно |
| `b2f0978` | Нормы: переиндексация корпуса после импорта | скрипт, безопасно |
| `8ef7bc9` | Корреспондент: ротация exchange | `correspondent/*`, безопасно |
| `acccd9c`/`35c7729` | Документация | безопасно |

Отдельно (локально закрыто тестами, но не переносимо целиком): **оценка
доказательств в «УСТАНОВИЛ»** — затрагивает `draft_agent.py`, который на ВМ
в несовместимой merged-версии (см. `docs/VM_E2E_STATUS.md`, раздел
«Несовместимость сборки ВМ»). Целиком `draft_agent.py` не копировать.

## Tier A — безопасно копировать целиком (по умолчанию)

Файлы без зависимости на VM-несовместимые модули (`draft_orchestrator`,
`model_routing` в критическом пути engine/draft_agent, расходящийся `main` —
см. примечания). Статические/скрипты/тесты.

### Код (backend, точечные модули)
- `backend/app/drafting/requirements.py` — фикс цены иска (876de38). Импорты:
  `app.agents.claim_phrases`, `app.agents.evidence_pack`, `app.drafting.operative`.
- `backend/app/services/contradiction_detector.py` — восстановление кодировки (b1704c7).
- `backend/scripts/e2e_http.py` — восстановление кодировки (b1704c7).
- `backend/scripts/rebuild_laws_index.py` — переиндексация норм (b2f0978).
- `correspondent/cli.py` — ротация exchange (8ef7bc9).
- `correspondent/nightly.py` — ротация exchange (8ef7bc9).

### Frontend / статика
- `frontend/cards.js`
- `frontend/pipeline.html`
- `frontend/pipeline.js`
- `frontend/practice.js`
- `docs/gold-site/app.js`
- `docs/gold-site/index.html`
- `docs/gold-site/styles.css`

### Документация
- `docs/VM_E2E_STATUS.md` (обновлять после фактического переноса)
- `docs/API_CONTRACTS.md`
- `docs/CORRESPONDENT_OPERATIONS.md`
- `docs/CRIMINAL_API_MOCK.md`
- `docs/CRIMINAL_TEMPLATES.md`
- `docs/LAW_INDEX_REBUILD.md`
- `docs/architecture.md`

### Тесты (копировать опционально; на ВМ запускать осторожно из-за 8 GB/нагрузки)
- `backend/tests/test_claim_total.py`
- `backend/tests/test_requirements.py`
- `backend/tests/test_passport_confirm.py`
- `backend/tests/test_criminal_api_mock.py`
- `backend/tests/test_criminal_templates_preflight.py`
- `backend/tests/test_practice_post.py`
- `backend/tests/test_rebuild_laws_index.py`
- `backend/tests/test_ckb_gap_contract.py`
- `backend/tests/test_eval_stats.py`
- `backend/tests/test_eval_v15_report.py`
- `backend/tests/test_event_identity_integration.py`
- `backend/tests/test_fav_approval.py`
- `backend/tests/test_llm_json_schema.py`
- `backend/tests/test_norm_chain_verifier.py`
- `backend/tests/data/encoding_debt.json`
- `correspondent/tests/test_nightly_retention.py`
- `docs/gold-site/tests/gold_ui_smoke.js`
- `frontend/tests/cards_smoke.js`
- `frontend/tests/practice_smoke.js`

## Tier B — копировать набором, только после проверки совместимости на ВМ

Эти файлы связаны с паспорт-confirm flow (b4e495d) и смежными API-правками.
Копировать **вместе**, одним проходом, с резервной копией. Перед применением
проверить, что на ВМ есть импортируемые модули.

- `backend/app/drafting/claim_draft.py`
- `backend/app/drafting/passport_from_claim.py`
- `backend/app/schemas/draft.py`
- `backend/app/schemas/passport.py`
- `backend/app/api/routes/passport.py`
- `backend/app/api/routes/hitl.py`
- `backend/app/api/routes/drafts.py` — **внимание:** импортирует
  `app.model_routing` и `app.answer_contract.draft_preflight`. На ВМ модуль
  может отсутствовать/отличаться. Не копировать вслепую.
- `backend/app/services/draft_service.py`
- `backend/app/api/routes/criminal.py` (47d6065)
- `backend/app/api/routes/practice.py` (1cb4d35)
- `backend/app/schemas/practice.py` (1cb4d35)
- `backend/app/main.py` — **внимание:** точка сборки приложения; на ВМ могла
  расходиться. Предпочтительно точечный diff, не wholesale.

Перед Tier B на ВМ проверить (по SSH):
```bash
cd /home/orlov/courtdraft-profiles/backend
../.venv/bin/python -c "import app.model_routing, app.answer_contract.draft_preflight; print('ok')"
```
Если импорт падает — `drafts.py`/`main.py` из Tier B **не переносить**.

## Tier C — ЗАБЛОКИРОВАНО для wholesale-копирования (нужен точечный патч)

### `backend/app/verification/engine.py` (фикс цены иска, 876de38)
- **Нельзя копировать целиком.** На ВМ — своя совместимая версия (см. статус:
  «точная копия из /home/orlov/code-check/backend/... либо точечный патч;
  локальный engine.py на стенд не подходит полностью»).
- Что нужно перенести: блок выбора `claim_total` в `verify_draft` —
  `_explicit_claim_price()`, `_is_historical_claim_amount()`, приоритет явной
  «Цены иска» / подтверждённых требований, исключение исторической суммы займа
  при признаках частичного возврата.
- Точечный diff: `docs/vm_transfer/876de38-engine-point.patch` (справочно;
  применять только если контекст совпадает, иначе переносить вручную).
- Зависимость: `extract_claim_price` / `extract_requirements` уже должны быть
  в VM-версии engine.py; проверить перед патчем.

### `backend/app/agents/draft_agent.py` (оценка доказательств)
- **Нельзя копировать целиком.** На ВМ несовместимая merged-версия;
  локальный файл тянет `app.draft_orchestrator.*`, `app.model_routing.*`,
  `app.llm.context_budget/generation_status/output_budget` и др., которых на ВМ
  может не быть.
- Статус: «локально правило закрыто тестами» (см. VM_E2E_STATUS.md).
- Перенос возможен только как ручной точечный патч по фактической VM-версии
  файла после сравнения (`diff -u`) на ВМ. Автоматизировать без доступа к ВМ
  нельзя.

## Скрипт переноса

`scripts/vm_transfer_local_fixes.py` — dry-run по умолчанию.

Примеры (секреты только в env, не в команде):
```powershell
$env:COURTDRAFT_VM_HOST="100.106.122.50"
$env:COURTDRAFT_VM_USER="orlov"
$env:COURTDRAFT_VM_KEY="C:\Users\<you>\.ssh\id_ed25519"
# порт опционально: $env:COURTDRAFT_VM_PORT="22"

# Только показать план
python scripts/vm_transfer_local_fixes.py --tier A

# Реально копировать Tier A
python scripts/vm_transfer_local_fixes.py --tier A --apply

# Tier B (только после проверки импортов на ВМ)
python scripts/vm_transfer_local_fixes.py --tier B --apply
```

Скрипт не копирует Tier C. Скрипт не печатает значения секретных env.

## Обязательная проверка после заливки (на ВМ по SSH)

```bash
cd /home/orlov/courtdraft-profiles
set -a && . ./.env.e2e-civil && set +a
cd backend

# 1) синтаксис
../.venv/bin/python -m py_compile $(git ls-files '*.py' 2>/dev/null || find app -name '*.py')

# 2) импорт приложения
../.venv/bin/python -c "import app.main; print('import-ok')"

# 3) health (на уже запущенном стенде или после перезапуска)
curl -sS http://127.0.0.1:8086/api/health

# 4) сценарная проверка (минимум)
# - открыть/создать дело civil-e2e
# - загрузить иск
# - прогнать HITL claim
# - убедиться, что цена иска не раздувается исторической суммой займа
#   при наличии признаков частичного возврата (кейс 2-115/2026)
```

Ожидание: health `OK` (допускается `DEGRADED` только по необязательным
компонентам, как в статусе про Qdrant), `import app.main` без исключений,
сценарий цены иска даёт 312 500 (а не 512 500) при подтверждённом материале.

## Что остаётся заблокированным без доступа к ВМ

- Фактическое копирование и перезапуск (нет `COURTDRAFT_VM_*` в этом окружении).
- Проверка реальной VM-версии `engine.py`/`draft_agent.py` и подбор точечного
  патча под их контекст.
- Подтверждение наличия `app.model_routing` / `app.answer_contract` на ВМ.
- Сценарная проверка кейса 2-115/2026 на стенде.
- Любые операции с `.env.e2e-civil` (секреты) — только на ВМ руками оператора.
