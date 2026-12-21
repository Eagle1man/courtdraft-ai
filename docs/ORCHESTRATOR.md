# M4: оркестратор агентов

## Что уже сделано (шаг 1)

Добавлены типы состояния и формат трассы, без изменения генерации:

- `app/orchestrator/state.py` — `AgentStage`, `AgentRole`, `RunStatus`,
  `AgentBudget`, `RunState`, `new_run_state()`. Маршрут зафиксирован
  константой `STAGE_ORDER`: `plan → retrieve → analyze → draft → verify → final`.
- `app/orchestrator/trace.py` — `RunTrace` и `RunTraceWriter`. Файл
  `data/runs/<run_id>.json` пишется инкрементально и атомарно; содержит
  шаги, модели, токены, вызовы инструментов, статусы цитат и предупреждения
  о prompt-injection. **Сырой текст документа в трассу не попадает** —
  только хеши, идентификаторы и короткие служебные summary.
- `orchestrator_enabled` (по умолчанию `false`) и `runs_dir` в конфигурации.
  Отдельный флаг не смешивает новый контур со старым `multi_agent_enabled`.
  Каталог `data/runs/` добавлен в `.gitignore`.

## Шаг 2 (готово)

- `app/orchestrator/tools.py` — семь инструментов, `ROLE_TOOLS` и
  `ToolRegistry.call()`. Права проверяются в коде **до** вызова: `RETRIEVER`
  видит только `search_corpus`, `ANALYST` не имеет инструментов записи,
  `DRAFTER` — `render_docx`, но не `case_put`.
- Текст из `search_corpus` и `get_document` проходит `guard_input(mode="wrap")`:
  модель получает его внутри `<untrusted_document>`, а сырая строка
  остаётся только для `cite_check`. Роль и allowlist — константы Python.
- `render_docx` отдаёт хеш и размер, а не байты; `cite_check` помечает
  цитату как годную для финала только при `exact`/`normalized`.

## Шаг 3 (готово)

- `app/orchestrator/supervisor.py` — проверка бюджета **до** каждого шага
  (`max_steps`, `max_tokens`, `max_fix_rounds`) и запись трассы. Превышение
  заканчивается `partial` с причиной, а не молчаливым успехом.
- `app/orchestrator/graph.py` — `StateGraph`: `plan → retrieve → analyze →
  draft → verify → final`, с branches `fix → draft` и `abstain`/`failed`.
  Узлы получают внешние эффекты через `OrchestratorDeps`, поэтому тесты
  работают без БД и модели. Аналитик в MVP детерминированный: только
  проверенные факты и источники.
- Answer Contract вызывается один раз в `plan`: `assert_can_generate()`
  STOP до генерации, прогон уходит в `abstain`, `draft_fn` не вызывается.
- Verifier строит `fix_hints` детерминированно из `VerificationReport.issues`
  (`CRITICAL`/`HIGH`). Третье замечание не даёт ещё одну итерацию: прогон
  завершается `partial`.

## Шаг 4 (готово)

- `app/orchestrator/service.py` — реальные зависимости графа: пакет
  доказательств из `DraftService`, поиск через `search_corpus`, генерация
  через `generate_draft`, проверка через `verify_draft`. Подсказки Verifier
  идут генератору через существующий канал `EvidencePack.gaps`, чтобы не
  менять промпт и A25.
- `app/api/routes/agents.py` — `POST /api/agents/run` (201, `run_id`) и
  `GET /api/runs/{run_id}` (трасса из `data/runs/`). Роутер подключается
  только при `ORCHESTRATOR_ENABLED=true`; unknown case/run — 404,
  невалидные идентификаторы — 422.
- Невалидные ссылки вида `файл, с. N` вычеркиваются из финального текста
  и считаются в трассе (`invalid_citations_removed`). Подозрительные строки
  из документа удаляются детерминированно (`guard_input(mode="strip")`),
  их появление фиксируется в `injection_warnings`.

## Приёмка

`tests/test_orchestrator_api.py` — коды ответов и чтение трассы;
`tests/test_orchestrator_e2e.py` — валидная цитата сохраняется, выдуманная
удаляется, трасса пишется, prompt-injection не меняет роли и allowlist.

## Дальше

M5: JWT/RBAC, append-only аудит с хэш-цепочкой и остальные эндпоинты.

## Совместимость

A25 остаётся `PASS 25/25`, хэш `d3d5e59d8e2b72c5`. HITL-пауза не
дублируется: оркестратор будет обёрнут существующим `HitlService` через
уже определённый `generate_fn`.
