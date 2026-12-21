# Политика данных CDTP

## Режимы SourceMode

Определены в `backend/app/distillation/schema.py` (`SourceMode`):

- `SYNTHETIC` — синтетические данные, режим по умолчанию.
- `PUBLIC` — публичные документы с проверенными правами.
- `APPROVED_ANONYMIZED` — обезличенные данные при наличии разрешённого основания.

`TaskRecord.is_sendable_to_teacher()` возвращает `True` только для `SYNTHETIC`. Для остальных режимов разрешение вычисляет `TeacherDataPolicy.can_send(...)`, а финальный запрет применяет `policy.assert_sendable(...)`.

## Настройки по умолчанию

`TeacherDataPolicy` (`backend/app/distillation/config.py`):

- `mode = SourceMode.SYNTHETIC`
- `allow_public_data = False`
- `allow_anonymized_case_data = False`
- `allow_real_case_data = False` (всегда false в MVP по описанию поля)
- `require_explicit_approval = True`

`DistillationSettings` по умолчанию: `enabled=False`, `teacher_provider="mock"`, `max_parallel=1`, `budget_tokens=0`, `seed=42`, `policy=TeacherDataPolicy()`.

## Логика can_send и assert_sendable

`TeacherDataPolicy.can_send(source_mode, has_approval=False)` (`config.py`):
- `SYNTHETIC` — разрешён.
- если потолок `mode` равен `SYNTHETIC`, не-SYNTHETIC режимы запрещены.
- `PUBLIC` — разрешён только при `allow_public_data=True`.
- `APPROVED_ANONYMIZED` — требует `allow_anonymized_case_data=True`; если `require_explicit_approval=True`, нужен `has_approval=True`.

`policy.assert_sendable(task, policy, has_approval=False)` (`backend/app/distillation/policy.py`):
- если `policy.allow_real_case_data` истинно — сразу `DataPolicyViolation("реальные материалы дела не отправляются")`.
- `SYNTHETIC` пропускается.
- иначе проверяется `policy.can_send`; при отказе бросается `DataPolicyViolation` с `source_mode` и `policy_mode`.

## Почему реальные материалы заблокированы

Блокировка реальных материалов — отдельный fail-closed рубеж в `assert_sendable`, не зависящий от approval. `approval.auto_approval()` также документирует: AUTO-ALL не открывает реальные материалы дела, запрет остаётся в `policy.assert_sendable`. В отчёте `IMPLEMENTATION_REPORT.md` это зафиксировано как осознанное ограничение текущей реализации.

## TeacherApproval, has_approval, AUTO-ALL

`TeacherApproval` (`backend/app/distillation/approval.py`) — неизменяемая запись: `approval_id`, `approved_by`, `role`, `source_modes`, `max_tasks`, `max_tokens`, `approved_at`, `decision_reference`, `note`, `expires_at`.
- `covers(source_mode, tasks, tokens)` проверяет режим и лимиты (`max_tokens==0` означает без лимита токенов).
- `is_active(now)` проверяет срок действия.

`ApprovalStore` — append-only журнал `approvals.jsonl` с `threading.Lock`. Методы: `append` (запрещает дубликат `approval_id`), `all`, `find`, `active`. Некорректные строки вызывают `ValueError`.

`assert_approved(...)` требует непустое approval и покрытие режима/задач/токенов; иначе `ApprovalRequiredError`.

`auto_approval()` создаёт `AUTO-ALL` (по умолчанию) для всех `SourceMode`, `max_tasks=10**9`, `max_tokens=0`, `expires_at=None`. `load_or_create_auto()` читает существующую запись или создаёт и записывает её. Это аудитируемая запись, а не отключение гейта.

## Поведение оркестратора

`TeacherOrchestrator` (`teacher/orchestrator.py`) принимает `approval` аргументом или использует `standing_approval`. Эффективный `has_approval` по умолчанию равен наличию approval, но может быть передан явно. Перед генерацией: `assert_sendable` -> при `require_approval=True` `assert_approved` -> audit `allowed=true` -> бюджет/ретраи/вызов провайдера. Для batch сначала проверяются все запросы политикой и покрытие approval, затем выполняется ограниченный параллелизм.

## as_anonymized_copy

`policy.as_anonymized_copy(task, policy, *, anonymized: bool)` не выполняет обезличивание. При `anonymized=False` бросает `DataPolicyViolation`. При `anonymized=True` возвращает копию `TaskRecord` с `source_mode=SYNTHETIC` и добавленным `input["policy_mode"]`. Функция нужна как явный барьер против молчаливой перемаркировки реальных данных.
