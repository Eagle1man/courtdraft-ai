"""Гейт выгрузки DOCX: черновик — свободно, финальный проект — без замечаний.

Режимы различаются именно правом выгрузки, а не содержимым файла:

* `mode=draft` — рабочая копия. Юрист скачивает проект вместе с
  замечаниями, чтобы править его вне системы. Юридическое предупреждение
  при этом печатается в самом документе.
* `mode=final` — выгрузка «чистового» проекта. Допускается только когда
  проверка пройдена (PASS), нет HIGH/CRITICAL замечаний, нет утверждений
  без источника и нет блокирующих пробелов. Иначе — отказ со списком
  причин, а не файл «как черновик» под видом финального.

Причины отдаются по-русски и коротким списком: пользователь должен понять,
что исправить, не разбирая JSON проверки.
"""

from __future__ import annotations

from collections.abc import Sequence

#: Код ошибки для 409: отличает отказ гейта от прочих конфликтов.
FINAL_EXPORT_BLOCKED = "final_export_blocked"

#: Длиннее список причин не читают; остальное видно в отчёте проверки.
MAX_REASONS = 5


class ExportBlockedError(RuntimeError):
    """Выгрузка запрещена. Хранит код и причины для ответа 409."""

    def __init__(
        self, reasons: Sequence[str], *, code: str = FINAL_EXPORT_BLOCKED
    ) -> None:
        self.code = code
        self.reasons = [reason for reason in reasons if reason][:MAX_REASONS]
        super().__init__(" ".join(self.reasons) or "Выгрузка заблокирована")


def assert_export_allowed(
    *,
    p0_count: int,
    is_stale: bool,
    mode: str = "final",
    verification_status: str | None = None,
    high_issues: int = 0,
    open_claims: int = 0,
    gaps_blocked: bool = False,
    draft_status: str | None = None,
) -> None:
    """Проверить право на выгрузку.

    Черновик не ограничивается: замечания — часть рабочего процесса.
    Финальная выгрузка требует чистого отчёта; все причины собираются
    сразу, чтобы человек исправил их за один проход.

    `verification_status` — сохранённый статус проверки
    (``PASS`` / ``REVIEW_REQUIRED`` / ``BLOCKED``). Пустое значение значит,
    что проверки не было, — это не «всё хорошо».

    `draft_status` — статус проекта в базе. Чистый отчёт проверки сам по
    себе не делает проект финальным: решение принимает человек, поэтому
    финальная выгрузка требует ``ACCEPTED``. Иначе система выгружала бы
    «чистовик» автоматически, без осознанного действия юриста.
    """
    if mode == "draft":
        return

    reasons: list[str] = []
    if not verification_status:
        reasons.append(
            "Проект ещё не проверялся: финальная выгрузка без проверки запрещена."
        )
    elif verification_status != "PASS":
        reasons.append(
            f"Проверка не пройдена (статус {verification_status}). "
            "Устраните замечания и проверьте проект заново."
        )
    if p0_count > 0:
        reasons.append(f"Блокирующих замечаний (CRITICAL): {p0_count}.")
    if high_issues > 0:
        reasons.append(f"Незакрытых замечаний уровня HIGH: {high_issues}.")
    if open_claims > 0:
        reasons.append(f"Утверждений без подтверждения источником: {open_claims}.")
    if gaps_blocked:
        reasons.append("Есть незакрытые блокирующие пробелы в материалах дела.")
    if is_stale:
        reasons.append(
            "Отчёт проверки относится к прежней версии текста — проверьте заново."
        )
    if draft_status != "ACCEPTED":
        reasons.append(
            "Проект не принят человеком: текущий статус "
            f"{draft_status or 'не определён'}. "
            "Финальная выгрузка возможна только после принятия проекта."
        )

    if reasons:
        raise ExportBlockedError(reasons)
