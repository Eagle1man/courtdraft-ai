# Безопасность CDTP

## Модель угроз и границы

CDTP работает с задачами, которые могут ссылаться на материалы дел. Основные риски: утечка данных во внешний teacher, обход проверок качества, молчаливая перемаркировка чувствительных данных, неконтролируемый запуск обучения. Текущий код реализует программные барьеры в `app/distillation`; внешние процессы/инфраструктура вне пакета здесь не описываются.

## Fail-closed принципы

- **Конфиг по умолчанию закрыт** (`config.py`): `DistillationSettings.enabled=False`, `teacher_provider="mock"`, `TeacherDataPolicy.mode=SYNTHETIC`, `allow_public_data=False`, `allow_anonymized_case_data=False`, `allow_real_case_data=False`, `require_explicit_approval=True`.
- **Политика до отправки** (`teacher/orchestrator.py`): `generate()` и `generate_batch()` вызывают `policy.assert_sendable` до вызова `TeacherProvider.generate`. Нарушение даёт `DataPolicyViolation`, audit фиксирует `allowed=false`.
- **Реальные материалы дела** (`policy.py`): `assert_sendable` запрещает отправку, если `policy.allow_real_case_data` истинно, независимо от режима задачи.
- **Approval-гейт** (`approval.py`, `orchestrator.py`): при `require_approval=True` оркестратор проверяет `assert_approved` на режим, количество задач и токены. Ошибка даёт `ApprovalRequiredError` и audit `reason=approval_required`.
- **Бюджет** (`orchestrator.py`): при превышении `budget_tokens` возвращается `TeacherResponse` с `error="budget_exceeded"`, без вызова учителя.
- **Batch-проверка до отправки** (`orchestrator.py`): `generate_batch` проверяет `assert_sendable` для всех запросов и покрытие approval до запуска параллельных задач.
- **Одобрение примера только через фабрику** (`factory/pipeline.py`): `approve()` возвращает копию со статусом `APPROVED` только если отчёт `APPROVED` и относится к тому же `example_id`. Иначе `ValueError`.
- **Валидаторы детерминированы** (`factory/validators.py`, `base.py`): проверка структуры, grounding и сумм выполняется кодом без LLM-вызовов.

## Облако и внешние вызовы

По умолчанию внешний API-учитель не используется: `teacher_provider="mock"`. `MockTeacher` (`teacher/mock.py`) не делает сетевых вызовов. `LocalTeacher` (`teacher/local.py`) делегирует генерацию существующему `app.llm.base.LLMProvider`; сам по себе прямой HTTP-клиент не содержит. Реальный облачный Teacher API в `app/distillation` не реализован; открытый риск по политике облака зафиксирован в `docs/distillation/IMPLEMENTATION_REPORT.md`.

## Аудит и логирование

`policy.audit_line(task, policy, *, allowed)` (`policy.py`) формирует строку только из `task_id`, `task_type`, `source_mode`, `policy_mode`, `allowed`. Содержимое `task.input` не включается. Комментарий в коде прямо запрещает помещать материалы дела или их производные в audit-строку.

`TeacherOrchestrator.audit()` возвращает копию списка строк аудита. На отказ approval записывается `task_id=... approval_id=... allowed=false reason=approval_required`. При ошибках учителя оркестратор возвращает `TeacherResponse` с `error`; audit-line политики при этом остаётся метаданными запроса.

## Обезличивание и as_anonymized_copy

`as_anonymized_copy(task, policy, *, anonymized: bool)` в `policy.py` не выполняет обезличивание. При `anonymized=False` бросает `DataPolicyViolation`. Только при явном `anonymized=True` возвращает копию с `source_mode=SYNTHETIC` и пометкой `policy_mode` в input. Это защита от молчаливой перемаркировки, но не механизм redaction/PII-очистки.

## Ограничения безопасности

- Автоматическое PII-обезличивание не реализовано.
- Реальные материалы дела запрещены в `assert_sendable`; отдельный безопасный контур для них в CDTP не реализован.
- `ApprovalStore` (`approval.py`) — append-only JSONL с `threading.Lock` и запретом дубликатов `approval_id`; контроль доступа файловой системы вне кода пакета.
- `DatasetRegistry.create` (`datasets/registry.py`) принимает только `APPROVED` примеры; `verify` сверяет `content_sha256`, `check_leakage` выявляет case_key в нескольких сплитах.
- `training/preflight.py` обрабатывает ошибки отдельных проверок как `ok=False` с detail, не падая целиком; тяжёлые зависимости проверяются через `find_spec`.
- `ModelRegistry` (`registry/models.py`) фиксирует переходы в `events.jsonl`, запрещает недопустимые переходы по `ALLOWED_MODEL_TRANSITIONS` и считает неоднозначность нескольких `ACCEPTED` ошибкой `production_model()`.
- Проверка grounding для синтетики может быть warning при отсутствии спана (`GroundingValidator`), для не-SYNTHETIC отсутствие grounding — ERROR.