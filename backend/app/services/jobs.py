"""Фоновые задачи формирования проекта (MVP-уровень).

Почему вообще нужен фон: формирование проекта на процессоре занимает
две-полторы минуты. Синхронный ответ клиенту за это время невозможен —
истёк бы таймаут, и пользователь решил бы, что сервис завис.

ЧЕГО ЭТОТ РЕГИСТР НЕ УМЕЕТ, и это важно знать до промышленной эксплуатации:

- состояние задач здесь только в памяти. Источник истины — таблица `jobs`
  (см. `JobRecord`): после перезапуска службы незавершённые задания
  возвращаются на повтор (`app.services.job_recovery`), а не теряются.
  Чтение статуса падает в базу, если задания нет в реестре.
- при нескольких рабочих процессах (uvicorn --workers > 1) задача,
  принятая одним процессом, не видна другому: опрос попадёт не туда.
  Поэтому возобновление заданий рассчитано на один процесс.

Для MVP на одном процессе это приемлемо и осознанно. Для промышленного
развёртывания нужен брокер задач и общее хранилище статусов.
"""

from __future__ import annotations

import asyncio
import logging
import statistics
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

logger = logging.getLogger(__name__)


class JobState(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    DONE = "DONE"
    FAILED = "FAILED"


@dataclass
class Job:
    """Одна фоновая задача."""

    id: uuid.UUID
    case_id: uuid.UUID
    state: JobState = JobState.PENDING
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    started_at: datetime | None = None
    finished_at: datetime | None = None
    # Человекочитаемая причина сбоя: сырое исключение пользователю ни о чём
    # не говорит, а «модель не ответила» говорит.
    error: str = ""
    result_draft_id: uuid.UUID | None = None
    result_version: int | None = None
    verification_status: str = ""
    #: Вид работы. От него зависит оценка длительности в очереди:
    #: иск на 7B-модели идёт примерно впятеро дольше проекта решения.
    kind: str = "draft"
    #: Стадия для интерфейса: queued | preparing_pack | generating |
    #: generating_section | verifying | saving | done.
    stage: str = ""
    #: Оценка готовности, проценты. Для PENDING — 0.
    progress: int = 0
    #: Текущий раздел проекта и их общее число. Нужны, чтобы клиент видел
    #: «раздел 3 из 7», а не только неопределённый процент: одна секция на
    #: CPU пишется до 12 минут, и без номера это выглядит как зависание.
    section_index: int | None = None
    sections_total: int | None = None
    section_key: str | None = None
    section_name: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "job_id": str(self.id),
            "case_id": str(self.case_id),
            "state": self.state.value,
            "created_at": self.created_at.isoformat(),
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "error": self.error,
            "draft_id": str(self.result_draft_id) if self.result_draft_id else None,
            "version": self.result_version,
            "verification": self.verification_status,
            "kind": self.kind,
            "stage": self.stage,
            "progress": self.progress,
            "section_index": self.section_index,
            "sections_total": self.sections_total,
            "section_key": self.section_key,
            "section_name": self.section_name,
        }


class JobRegistry:
    """Задачи в памяти процесса.

    Ограничен по размеру: иначе долгоживущий сервер со временем накопит
    все когда-либо выполненные задачи и утечёт память.
    """

    def __init__(self, *, capacity: int = 200) -> None:
        self._jobs: dict[uuid.UUID, Job] = {}
        self._capacity = capacity
        self._order: list[uuid.UUID] = []
        self._lock = asyncio.Lock()

    async def create(self, case_id: uuid.UUID, *, kind: str = "draft") -> Job:
        job = Job(id=uuid.uuid4(), case_id=case_id, kind=kind)
        async with self._lock:
            self._jobs[job.id] = job
            self._order.append(job.id)
            await self._evict_locked()
        return job

    async def get(self, job_id: uuid.UUID) -> Job | None:
        async with self._lock:
            return self._jobs.get(job_id)

    async def adopt(self, job: Job) -> Job:
        """Принять задание, поставленное до перезапуска процесса.

        После рестарта реестр пуст, а задание живо в базе. Без этой записи
        опрос статуса шёл бы в базу, а обновления из фоновой задачи молча
        пропадали бы: `update` для неизвестного задания возвращает None.
        """
        async with self._lock:
            self._jobs[job.id] = job
            self._order.append(job.id)
            await self._evict_locked()
        return job

    async def update(self, job_id: uuid.UUID, **fields: object) -> Job | None:
        async with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            for key, value in fields.items():
                setattr(job, key, value)
            return job

    async def _evict_locked(self) -> None:
        while len(self._order) > self._capacity:
            oldest = self._order.pop(0)
            self._jobs.pop(oldest, None)

    def count(self) -> int:
        return len(self._jobs)

    #: Оценка длительности, секунды, пока истории ещё нет.
    _DEFAULT_DURATION: dict[str, float] = {
        "claim": 900.0,
        "judgment": 180.0,
        "facts": 60.0,
    }

    def estimate_seconds(self, kind: str) -> float:
        """Оценка длительности задания по последним завершённым.

        Медиана, а не среднее: один прогон с холодной моделью иначе
        сдвигал бы оценку для всех следующих на десятки минут.
        """
        durations = [
            (job.finished_at - job.started_at).total_seconds()
            for job in self._jobs.values()
            if job.kind == kind and job.started_at and job.finished_at
        ]
        if not durations:
            return self._DEFAULT_DURATION.get(kind, 180.0)
        return statistics.median(durations[-10:])

    def pending_jobs(self) -> list[Job]:
        """Задания, ещё не начавшие работу, в порядке постановки."""
        pending: list[Job] = []
        for job_id in self._order:
            job = self._jobs.get(job_id)
            if job is not None and job.state is JobState.PENDING:
                pending.append(job)
        return pending

    def queue_view(
        self, job: Job, *, now: datetime | None = None
    ) -> dict[str, object]:
        """Позиция в очереди, оценка остатка и прогресс.

        Считается на каждый опрос, а не хранится: очередь меняется, и
        записанная позиция через минуту уже врала бы. Оценка честная —
        «примерно», потому что модель не сообщает реальный прогресс.
        """
        now = now or datetime.now(UTC)
        if job.state is JobState.DONE:
            return {"queue_position": None, "eta_seconds": 0, "progress": 100}
        if job.state is JobState.FAILED:
            return {
                "queue_position": None,
                "eta_seconds": None,
                "progress": job.progress,
            }

        estimate = self.estimate_seconds(job.kind)
        if job.state is JobState.RUNNING:
            elapsed = (
                (now - job.started_at).total_seconds() if job.started_at else 0.0
            )
            remaining = max(1.0, estimate - elapsed)
            if job.progress >= 90:
                progress = job.progress
            else:
                # Оценка по времени — запасной вариант. Если генератор уже
                # сообщил реальный этап (раздел N из M), он точнее оценки:
                # берём максимум, чтобы процент не откатывался назад.
                progress = max(
                    job.progress,
                    min(90, int(5 + 85 * min(1.0, elapsed / estimate))),
                )
            return {
                "queue_position": 0,
                "eta_seconds": int(round(remaining)),
                "progress": max(0, min(99, progress)),
            }

        position = next(
            (
                index
                for index, pending in enumerate(self.pending_jobs())
                if pending.id == job.id
            ),
            None,
        )
        ahead = 0.0
        for other in self._jobs.values():
            if other.id == job.id or other.state not in (
                JobState.PENDING,
                JobState.RUNNING,
            ):
                continue
            if other.created_at > job.created_at:
                continue
            other_estimate = self.estimate_seconds(other.kind)
            if other.state is JobState.RUNNING and other.started_at:
                ahead += max(
                    0.0,
                    other_estimate - (now - other.started_at).total_seconds(),
                )
            else:
                ahead += other_estimate
        return {
            "queue_position": position,
            "eta_seconds": int(round(ahead + estimate)),
            "progress": 0,
        }


# Один реестр на процесс — иначе опрос статуса попадёт не туда.
jobs = JobRegistry()
