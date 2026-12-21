"""Worker-loop для Case Evidence ingestion (этап 1.1).

Цикл: requeue_expired -> claim_next -> process_job (без data, из storage/blob ref)
-> heartbeat во время обработки -> retry/backoff/fail через сервис.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import socket
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db.session import create_all, create_engine_and_session
from app.embeddings import get_embedding_provider
from app.embeddings.base import EmbeddingProvider
from app.rag.shared import get_store
from app.rag.store import VectorStore
from app.services.case_evidence_ingestion import CaseEvidenceIngestionService

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class WorkerConfig:
    worker_id: str
    poll_interval_sec: float = 1.0
    lease_seconds: int = 120
    heartbeat_interval_sec: float = 30.0
    once: bool = False
    max_jobs: int = 0  # 0 = без лимита


async def _heartbeat_loop(
    factory: async_sessionmaker[AsyncSession],
    job_id: uuid.UUID,
    *,
    settings: Settings,
    worker_id: str,
    lease_seconds: int,
    interval_sec: float,
    stop: asyncio.Event,
) -> None:
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=max(1.0, interval_sec))
            break
        except TimeoutError:
            pass
        try:
            async with factory() as session:
                svc = CaseEvidenceIngestionService(session, settings)
                await svc.heartbeat(job_id, worker_id=worker_id, lease_seconds=lease_seconds)
        except Exception:
            logger.exception("heartbeat failed for job %s", job_id)


async def process_claimed_job(
    factory: async_sessionmaker[AsyncSession],
    *,
    job_id: uuid.UUID,
    worker_id: str,
    lease_seconds: int,
    heartbeat_interval_sec: float,
    settings: Settings | None = None,
    store: VectorStore | None = None,
    embeddings: EmbeddingProvider | None = None,
) -> bool:
    cfg = settings or get_settings()
    store = store or get_store(cfg)
    embeddings = embeddings or get_embedding_provider()
    stop = asyncio.Event()
    hb = asyncio.create_task(
        _heartbeat_loop(
            factory,
            job_id,
            settings=cfg,
            worker_id=worker_id,
            lease_seconds=lease_seconds,
            interval_sec=heartbeat_interval_sec,
            stop=stop,
        )
    )
    try:
        async with factory() as session:
            svc = CaseEvidenceIngestionService(session, cfg)
            job = await svc.jobs.get(job_id)
            if job is None:
                return False
            # data=None -> загрузка из storage/blob ref (без HTTP)
            await svc.process_job(
                job_id,
                data=None,
                worker_id=worker_id,
                store=store,
                embeddings=embeddings,
                lease_seconds=lease_seconds,
            )
        return True
    except Exception:
        logger.exception("worker failed processing job %s", job_id)
        return False
    finally:
        stop.set()
        with contextlib.suppress(Exception):
            await hb


async def run_worker(
    settings: Settings | None = None,
    config: WorkerConfig | None = None,
    *,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    if not getattr(cfg, "case_ingest_enabled", False):
        logger.warning("case_ingest_enabled=false; worker-loop idle (no claims)")

    worker_id = (
        config.worker_id if config else ""
    ) or f"case-evidence:{socket.gethostname()}:{os.getpid()}"
    wc = config or WorkerConfig(worker_id=worker_id)
    wc.worker_id = worker_id

    processed = 0
    failed = 0
    idle_cycles = 0

    owns_engine = session_factory is None
    manager = None
    factory = session_factory
    if owns_engine:
        manager = create_engine_and_session(cfg)
        engine, factory = await manager.__aenter__()
        try:
            await create_all(engine)
        except Exception:
            await manager.__aexit__(None, None, None)
            raise
    assert factory is not None

    try:
        while True:
            if wc.max_jobs and processed >= wc.max_jobs:
                break

            async with factory() as session:
                svc = CaseEvidenceIngestionService(session, cfg)
                await svc.requeue_expired_leases()
                job = await svc.jobs.claim_next(
                    worker_id=wc.worker_id, lease_seconds=wc.lease_seconds
                )
                if job is not None:
                    await svc.jobs.renew_lease(
                        job.id, worker_id=wc.worker_id, lease_seconds=wc.lease_seconds
                    )
                    await session.commit()
                    job_id = job.id
                else:
                    job_id = None

            if job_id is None:
                idle_cycles += 1
                if wc.once:
                    break
                await asyncio.sleep(max(0.2, wc.poll_interval_sec))
                continue

            idle_cycles = 0
            ok = await process_claimed_job(
                factory,
                job_id=job_id,
                worker_id=wc.worker_id,
                lease_seconds=wc.lease_seconds,
                heartbeat_interval_sec=wc.heartbeat_interval_sec,
                settings=cfg,
            )
            processed += 1
            if not ok:
                failed += 1
            if wc.once:
                break
    finally:
        if owns_engine and manager is not None:
            await manager.__aexit__(None, None, None)

    return {
        "worker_id": wc.worker_id,
        "processed": processed,
        "failed": failed,
        "idle_cycles": idle_cycles,
    }


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Case Evidence ingestion worker")
    p.add_argument("--once", action="store_true", help="Обработать не более одной задачи и выйти")
    p.add_argument("--max-jobs", type=int, default=0)
    p.add_argument("--poll-interval", type=float, default=1.0)
    p.add_argument("--lease-seconds", type=int, default=120)
    p.add_argument("--heartbeat-seconds", type=float, default=30.0)
    p.add_argument("--worker-id", default="")
    return p.parse_args()


def main() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    args = _parse_args()
    result = asyncio.run(
        run_worker(
            config=WorkerConfig(
                worker_id=args.worker_id,
                poll_interval_sec=args.poll_interval,
                lease_seconds=args.lease_seconds,
                heartbeat_interval_sec=args.heartbeat_seconds,
                once=bool(args.once),
                max_jobs=int(args.max_jobs or 0),
            )
        )
    )
    print(result)


if __name__ == "__main__":
    main()
