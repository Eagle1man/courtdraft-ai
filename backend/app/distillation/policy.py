"""Страж политики данных перед отправкой задачи учителю.

Даже при прямом вызове провайдера этот слой обязан отклонить задачу,
если её источник не разрешён текущей политикой. Это последний рубеж
перед внешней LLM: ошибка здесь дешевле утечки.
"""

from __future__ import annotations

from app.distillation.config import TeacherDataPolicy
from app.distillation.schema import SourceMode, TaskRecord


class DataPolicyViolation(PermissionError):  # noqa: N818 - имя зафиксировано контрактом задачи
    """Попытка отправить задачу учителю в нарушение политики данных."""


def assert_sendable(
    task: TaskRecord,
    policy: TeacherDataPolicy,
    *,
    has_approval: bool = False,
) -> None:
    """Проверяет, можно ли отправлять задачу внешнему учителю.

    Raises:
        DataPolicyViolation: если отправка запрещена политикой или если
            политика допускает реальные материалы дела (запрещено в MVP).
    """
    # Реальные материалы дела никогда не уходят внешнему учителю в MVP,
    # даже если флаг выставлен в конфигурации по ошибке.
    if policy.allow_real_case_data:
        raise DataPolicyViolation("реальные материалы дела не отправляются")

    if task.source_mode is SourceMode.SYNTHETIC:
        return

    if not policy.can_send(task.source_mode, has_approval=has_approval):
        raise DataPolicyViolation(
            f"отправка запрещена: source_mode={task.source_mode.value}, "
            f"policy_mode={policy.mode.value}"
        )


def as_anonymized_copy(
    task: TaskRecord, policy: TeacherDataPolicy, *, anonymized: bool
) -> TaskRecord:
    """Копия задачи, помеченная как синтетическая, — только после обезличивания.

    Имя намеренно не ``redact``: функция не обезличивает. Она требует
    явного подтверждения, что вызывающий код это уже сделал, и падает
    без него. Молчаливая перемаркировка реальных данных как SYNTHETIC
    была бы обходом политики, а не её выполнением.
    """
    if not anonymized:
        raise DataPolicyViolation(
            "копию для учителя можно помечать SYNTHETIC только после обезличивания"
        )
    redacted_input = {**task.input, "policy_mode": policy.mode.value}
    return task.model_copy(
        update={
            "source_mode": SourceMode.SYNTHETIC,
            "input": redacted_input,
        }
    )


def audit_line(task: TaskRecord, policy: TeacherDataPolicy, *, allowed: bool) -> str:
    """Однострочная запись аудита без содержимого input.

    Формат намеренно простой: строка идёт в лог и не должна содержать
    материалы дела или их производные.
    """
    return (
        f"task_id={task.task_id} "
        f"task_type={task.task_type.value} "
        f"source_mode={task.source_mode.value} "
        f"policy_mode={policy.mode.value} "
        f"allowed={str(allowed).lower()}"
    )
