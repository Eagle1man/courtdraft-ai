"""События прогресса генерации проекта акта.

Зачем отдельный модуль: генерация длится десятки минут, и без сообщений
о текущем разделе клиент не отличает работу от зависания. Событие
описывает этап и, если применимо, раздел — номер, всего и ключ.

Модуль намеренно не знает ни о реестре задач, ни о базе: генератор
сообщает факт, а как его показать, решает вызывающая сторона. Благодаря
этому `generate_draft` работает и без колбэка — в тестах и demo.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class DraftProgress:
    """Один шаг генерации проекта.

    ``section_index`` — номер текущего раздела, начиная с 1. ``None``
    означает «этап без конкретного раздела» (подготовка, проверка,
    сохранение).
    """

    stage: str
    section_index: int | None = None
    sections_total: int | None = None
    section_key: str | None = None
    section_name: str | None = None


ProgressCallback = Callable[[DraftProgress], Awaitable[None]]


async def notify_progress(callback: ProgressCallback | None, event: DraftProgress) -> None:
    """Сообщить о прогрессе, не роняя генерацию.

    Сбой обработчика (например, задача уже удалена из реестра) не должен
    отменять работу: текст проекта важнее индикатора.
    """
    if callback is None:
        return
    try:
        await callback(event)
    except Exception as exc:  # noqa: BLE001 - индикатор не важнее результата
        logger.warning(
            "Прогресс генерации не обновлён (stage=%s): %s",
            event.stage,
            type(exc).__name__,
        )
