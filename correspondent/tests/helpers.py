"""Общие сборщики тестовых данных."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal

from adapters.base import FetchResponse
from models import Filters, JudgeRef, NormRef, TaskV2, generate_task_id

FIXTURES = Path(__file__).resolve().parent / "fixtures"

DEFAULT_NORMS: tuple[tuple[str, str], ...] = (
    ("ст. 75 ч.1 УПК", "2026-03-14"),
    ("ст. 199 УПК", "2026-03-14"),
)

DEFAULT_FOCUS = "неуведомление защитника при следственном действии"


def read_fixture(name: str) -> str:
    """Прочитать фикстуру как текст UTF-8."""
    return (FIXTURES / name).read_text(encoding="utf-8")


def make_task(
    *,
    focus: str = DEFAULT_FOCUS,
    norms: Sequence[tuple[str, str]] | None = None,
    created_at: datetime | None = None,
    expires_at: datetime | None = None,
    task_id: str | None = None,
    mode: Literal["case", "package"] = "case",
    package_id: str | None = None,
    filters: Filters | None = None,
    judge: JudgeRef | None = None,
) -> TaskV2:
    """Собрать валидное задание v2; параметры переопределяют отдельные поля."""
    created = created_at or datetime(2026, 12, 10, 3, tzinfo=UTC)
    expires = expires_at or created + timedelta(days=7)
    refs = norms if norms is not None else DEFAULT_NORMS
    return TaskV2(
        task_id=task_id or generate_task_id(date(2026, 12, 10)),
        created_at=created,
        expires_at=expires,
        mode=mode,
        package_id=package_id,
        norms=[
            NormRef(ref=ref, edition_as_of=date.fromisoformat(edition))
            for ref, edition in refs
        ],
        filters=filters or Filters(),
        focus=focus,
        judge=judge,
    )


def fixture_response(
    url: str = "https://pravo.gov.ru/document/0001202608010001",
    *,
    body: str | None = None,
    name: str | None = None,
    content_type: str = "text/html; charset=utf-8",
    status_code: int = 200,
) -> FetchResponse:
    """Ответ источника из фикстуры или строки."""
    payload = read_fixture(name) if name is not None else (body or "")
    return FetchResponse(
        url=url,
        status_code=status_code,
        content_type=content_type,
        body=payload.encode("utf-8"),
    )
