# Настройка Teacher

## Контракт и реализации

Контракт учителя задан в `backend/app/distillation/teacher/base.py`: `TeacherProvider` (Protocol, runtime_checkable) с полями/методами `name: str`, `async generate(request: TeacherRequest) -> TeacherResponse`, `async health() -> bool`. Ошибка провайдера — `TeacherError(RuntimeError)`.

### MockTeacher

`backend/app/distillation/teacher/mock.py`, класс `MockTeacher`, `name="mock"`. Не делает сетевых вызовов и не обращается к LLM. Конструктор: `model="mock-teacher"`, `tokens_per_call=0`, `now` (по умолчанию `datetime.now(UTC)`). `health()` всегда `True`. `generate()`:
- отклоняет инструкцию длиннее 10 000 символов (`_MAX_INSTRUCTION_LENGTH`);
- строит payload `{task_id, task_type, echo=instruction}`; для несинтетической задачи без `input.teacher_approved == true` добавляет `policy_note="non-synthetic"`, но не блокирует;
- `raw_text` — канонический JSON payload, `parsed` — dict payload;
- токены считаются по длине prompt/response (`//4`, минимум 1), либо берутся из `tokens_per_call`; `latency_ms=0`.

### LocalTeacher

`backend/app/distillation/teacher/local.py`, класс `LocalTeacher`, `name="local"`. Обёртка над существующим `app.llm.base.LLMProvider`; второй фабрики провайдеров и прямых HTTP-вызовов нет. `health()` возвращает `False` при любой ошибке провайдера. `generate()` собирает prompt из `system_prompt + instruction`; если у задачи есть `expected_output_schema`, добавляет «Верни только JSON по схеме». Вызывает `provider.generate(LLMRequest(...))`, меряет `latency_ms`. `parsed` заполняется только если JSON разобран в `dict`. Токены берутся из `usage`, при нуле оцениваются по длине. Имя провайдера в ответе — `local:{type(provider).__name__}`. Исключение провайдера оборачивается в `TeacherError` с именем класса провайдера.
`health()` у `LocalTeacher` ловит любое исключение и возвращает `False`.

### Статус API-учителя

**API-учитель не реализован.** В каталоге `backend/app/distillation/teacher/` присутствуют только `base.py`, `mock.py`, `local.py`, `orchestrator.py`, `__init__.py`.

## Политика данных

`TeacherDataPolicy` (`backend/app/distillation/config.py`): `mode=SYNTHETIC` (потолок), `allow_public_data=false`, `allow_anonymized_case_data=false`, `allow_real_case_data=false` («Всегда false в MVP»), `require_explicit_approval=true`. `can_send()` разрешает SYNTHETIC; при потолке SYNTHETIC блокирует остальные режимы; PUBLIC требует `allow_public_data`; APPROVED_ANONYMIZED требует approval при `require_explicit_approval` и `allow_anonymized_case_data`.

`policy.assert_sendable` (`backend/app/distillation/policy.py`) — последний рубеж перед внешней LLM: если `allow_real_case_data` включён, бросает `DataPolicyViolation`; SYNTHETIC пропускает; иначе проверяет `policy.can_send`. `audit_line` пишет строку без содержимого input (`task_id/task_type/source_mode/policy_mode/allowed`).

## Разрешения, оркестрация, лимиты

`TeacherApproval`/`ApprovalStore` (`backend/app/distillation/approval.py`): разрешение имеет `approval_id`, `approved_by`, `role`, `source_modes`, `max_tasks`, `max_tokens` (0 = без ограничения токенов), `approved_at`, `decision_reference`, `note`, опциональный `expires_at`. `covers()` проверяет режим, `max_tasks` и `max_tokens`; `is_active(now)` учитывает `expires_at`. `ApprovalStore` — append-only JSONL `approvals.jsonl`, блокирует дубли `approval_id`; `active(now)` возвращает действующие разрешения. `AUTO-ALL` создаётся `auto_approval/load_or_create_auto` как запись-журнал, не отключение гейта.

`TeacherOrchestrator` (`backend/app/distillation/teacher/orchestrator.py`) — единственная точка отправки. Перед вызовом: `assert_sendable`, audit-строка, `assert_approved` при `require_approval`. В `generate_batch` policy/approval проверяются до запуска задач; порядок результатов сохраняется, параллелизм ограничен `asyncio.Semaphore(settings.max_parallel)`. Повторы: до `max_retries` (по умолчанию 2), пауза `0.1 * 2^attempt` через `sleep`; после исчерпания возвращается `TeacherResponse.error`. Бюджет: `settings.budget_tokens`, 0 = без лимита; при превышении возвращает `budget_exceeded` без вызова учителя. Успешные токены суммируются в `spent_tokens`, audit доступен через `audit()`.

`build_orchestrator` собирает оркестратор с постоянным `AUTO-ALL` через `ApprovalStore` (по умолчанию `approved_by="Diorlov"`, `decision_reference="Авторазрешение владельца на все батчи, 2026-12-01"`). `DistillationSettings` по умолчанию: `enabled=false`, `teacher_provider="mock"`, `max_parallel=1`, `budget_tokens=0`, `seed=42`, `policy=TeacherDataPolicy()`.

## Контракты запроса/ответа

`TeacherRequest` (`schema.py`): `request_id`, `task`, `system_prompt`, `instruction`, `max_tokens` (1..32768), `temperature` (0..2). `TeacherResponse`: `request_id`, `provider`, `model`, `raw_text`, `parsed`, `tokens_in/out`, `latency_ms`, `error`, `created_at`; пустой ответ без `error` и `parsed` запрещён валидатором модели.