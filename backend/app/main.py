"""Точка входа FastAPI (Фаза 2).

Что уже работает:
  - приложение стартует без БД, без Qdrant и без модели эмбеддингов;
  - /api/health различает REQUIRED и NOT REQUIRED компоненты;
  - /api/docs открывается.

Модель и эмбеддинги не загружаются при старте — это принципиально для
машины 8 GB без GPU (п.50).
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Any

from fastapi import Depends, FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from slowapi.errors import RateLimitExceeded

from app.api.routes import (
    agents,
    audit,
    auth,
    cards,
    cases,
    claims,
    core,
    criminal,
    demo,
    distillation,
    drafts,
    evidence,
    facts,
    feedback,
    hitl,
    masking,
    passport,
    practice,
    speech,
    system,
)
from app.auth.rbac import get_principal
from app.config import EmbeddingProviderName, ProductProfile, Settings, get_settings
from app.db.bootstrap import MIGRATE_HINT, check_schema_drift, ensure_schema
from app.db.repositories import InterruptedJob, JobRepository
from app.db.session import describe_url
from app.embeddings import build_embedding_provider
from app.fav.startup import check_local_only, describe_check
from app.ratelimit import limiter
from app.services.case_service import db, session_scope
from app.services.health_service import DISCLAIMER, VERSION
from app.services.job_recovery import resume_interrupted

logging.basicConfig(
    level=getattr(logging, get_settings().log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
)
logger = logging.getLogger("courtdraft")


class _NoCacheStaticFiles(StaticFiles):
    """Раздача интерфейса без кеширования в браузере.

    Без заголовка Cache-Control браузер применяет эвристическое
    кеширование и держит старую копию app.js: файл правится, сервер его
    отдаёт с новым ETag, а браузер показывает старое поведение. На
    демонстрации это выглядит как «правка не работает», и время уходит
    на проверку вчерашнего кода.

    На рабочей машине интерфейс открывают с localhost и правят часто, а
    размер файлов измеряется десятками килобайт — экономить трафик
    здесь нечего.
    """

    def file_response(self, *args: object, **kwargs: object) -> Response:
        response = super().file_response(*args, **kwargs)  # type: ignore[arg-type]
        response.headers["Cache-Control"] = "no-store, must-revalidate"
        return response


def create_app(settings: Settings | None = None) -> FastAPI:
    """Собрать приложение FastAPI."""
    cfg = settings or get_settings()

    # Проверка лицензии ОФЛАЙН: подписьЭЦП правообладателя, срок, продукт.
    # Никаких обращений к сети. При license_required=True без действующей
    # лицензии приложение работает в демонстрационном режиме.
    from app.licensing import check_license_auto

    lic, lic_source = check_license_auto(cfg.license_file)
    if cfg.license_required and not lic.active:
        logger.warning(
            "Лицензия не активна (%s: %s). Формирование проекта заблокировано, "
            "доступен демонстрационный режим.",
            lic.state, lic.detail,
        )
    else:
        logger.info(
            "Лицензия: %s%s (источник: %s)",
            "активна" if lic.active else "проверка не обязательна",
            f" ({lic.holder})" if lic.holder else "",
            (
                "флешка"
                if lic_source.startswith(("E:", "F:", "G:", "H:", "I:", "J:", "K:"))
                or ("Removable" in lic_source)
                else "диск"
            ),
        )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Каталоги данных создаются при старте, а не вручную:
        # отсутствие каталога не должно быть причиной падения.
        cfg.ensure_dirs()

        check_local_only(cfg)
        logger.info("%s", describe_check(cfg))

        # БД подключается мягко: её недоступность переводит систему в
        # degraded-режим, но не мешает подняться (подход п.53).
        # Настройки передаются явно: db.connect() иначе взял бы глобальный
        # .env, а приложение может быть собрано с другой конфигурацией.
        if await db.connect(cfg):
            await ensure_schema()
            logger.info("БД подключена: %s", describe_url(db.url))

            missing = await check_schema_drift()
            if missing:
                # Рассинхрон обнаружен здесь, а не в середине фоновой
                # задачи: сообщение в логе читается сразу, а не спустя
                # три минуты после нажатия кнопки.
                logger.error(
                    "Схема БД отстаёт от моделей: нет колонок %s\n%s",
                    ", ".join(missing),
                    MIGRATE_HINT,
                )

            # Очередь заданий жила в памяти: после остановки процесса
            # незавершённые задания не продолжались. Теперь их состояние в
            # базе, и незавершённые возвращаются в работу — кроме тех, что
            # уже прерывались: повторять вечно задание, которое валит
            # процесс, нельзя.
            recovered: list[InterruptedJob] = []
            try:
                async with session_scope(db.factory) as session:
                    repo = JobRepository(session)
                    if cfg.job_resume_enabled:
                        recovered = await repo.claim_interrupted(
                            max_attempts=cfg.job_resume_max_attempts
                        )
                    else:
                        interrupted = await repo.mark_interrupted()
                        if interrupted:
                            logger.warning(
                                "Прервано заданий после перезапуска: %d", interrupted
                            )

                    # Извлечение фактов не возобновляется само: оно не
                    # оставляет частичного результата, а перезапускать его
                    # молча — значит занять процессор работой, которую
                    # никто не просил. Такие задания честно закрываются с
                    # причиной, чтобы интерфейс не показывал вечный опрос.
                    orphaned = await repo.fail_orphaned(
                        kind="facts",
                        error=(
                            "служба была перезапущена — извлечение фактов "
                            "прервано; нажмите «Проверить факты» ещё раз"
                        ),
                    )
                    if orphaned:
                        logger.warning(
                            "Прервано заданий извлечения фактов: %d", orphaned
                        )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Не удалось разобрать прерванные задания: %s", exc)

            if recovered:
                # Отдельной задачей, а не в старте: генерация идёт минуты,
                # и ждать её до открытия порта нельзя.
                app.state.jobs_recovery = asyncio.create_task(
                    resume_interrupted(cfg, recovered), name="jobs-recovery"
                )
        else:
            logger.warning(
                "БД недоступна. Система работает без эндпоинтов дел. "
                "Проверьте DATABASE_URL в .env"
            )

        logger.info(
            "Помощник в суде %s стартует: env=%s llm=%s embeddings=%s",
            VERSION,
            cfg.app_env.value,
            cfg.llm_provider.value,
            cfg.embedding_provider.value,
        )
        if not cfg.is_real_mode:
            logger.info("MOCK-режим: реальная LLM не вызывается (это штатно для разработки)")

        # П.53 AGENTS: при отсутствии модели эмбеддингов сервис обязан
        # стартовать и сообщить об этом точной фразой. Проверка одна, быстрая
        # (health() у local-провайдера использует timeout=5с) и только для
        # non-mock провайдера; mock всегда доступен и не шумит.
        if cfg.embedding_provider is not EmbeddingProviderName.MOCK:
            try:
                embedding_provider = build_embedding_provider(cfg)
                embeddings_ready = await embedding_provider.health()
            except Exception as exc:  # noqa: BLE001
                embeddings_ready = False
                logger.debug("Проверка эмбеддингов на старте не удалась: %s", exc)
            if not embeddings_ready:
                logger.warning(
                    "Embedding provider unavailable. System is running in degraded/mock mode."
                )
        yield
        # Возобновлённые задания отменяются вместе со службой: иначе
        # фоновый цикл переживёт приложение и будет держать модель.
        recovery = getattr(app.state, "jobs_recovery", None)
        if recovery is not None and not recovery.done():
            recovery.cancel()
            with suppress(asyncio.CancelledError):
                await recovery
        # Файловый Qdrant держит каталог индекса: закрываем клиент явно,
        # иначе следующий запуск упрётся в блокировку прошлого процесса.
        from app.rag.shared import close_store

        close_store()
        await db.disconnect()
        logger.info("ИИ помощник судьи остановлен")

    app = FastAPI(
        title="ИИ помощник судьи",
        version=VERSION,
        description=(
            "Локальная подготовка проекта судебного акта.\n\n"
            f"⚠️ {DISCLAIMER}"
        ),
        lifespan=lifespan,
        docs_url="/docs",
        openapi_url="/openapi.json",
    )

    # Настройки кладём в состояние приложения: роутеры и health-check должны
    # видеть ту конфигурацию, с которой приложение собрано, а не глобальный .env.
    app.state.settings = cfg

    # Ограничение частоты (M5). Флаг из .env позволяет отключить его
    # в тестах и на офлайн-демонстрации без правки кода.
    limiter.enabled = cfg.rate_limit_enabled
    app.state.limiter = limiter

    @app.exception_handler(RateLimitExceeded)
    async def _rate_limit_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
        return JSONResponse(
            status_code=429,
            content={"detail": "Слишком много запросов. Повторите позже."},
        )

    # Только локальные Origins (п.44): никакого облака.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Сжатие ответов. Причина не в экономии трафика, а в доставке:
    # интерфейс — один файл app.js около 90 КБ, и на путях с потерей
    # больших пакетов (туннель, VPN, мобильная сеть) он подвисал на
    # середине, а браузер показывал пустой экран. gzip укладывает его
    # примерно в 20 КБ — ниже проблемного размера. Порог 1 КБ, чтобы не
    # сжимать короткие JSON-ответы, где выигрыша нет.
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    criminal_profile = cfg.product_profile is ProductProfile.CRIMINAL
    app.include_router(system.router)
    # Роутер дистилляции подключается всегда: при выключенной платформе он
    # сам отвечает 409, а не исчезает из схемы — иначе клиент не отличит
    # «нет функции» от «нет прав».
    app.include_router(distillation.router)
    app.include_router(cases.router, dependencies=[Depends(get_principal)])
    # Карточки дела доступны в обоих доменах (criminal/civil): это общий
    # граф дела, а не часть уголовного или гражданского контура.
    app.include_router(cards.router, dependencies=[Depends(get_principal)])
    app.include_router(masking.router)
    app.include_router(feedback.router)
    # M5: в off-режиме auth-ручки отвечают 409, остальные работают как раньше.
    app.include_router(auth.router)
    app.include_router(audit.router)
    app.include_router(evidence.router, dependencies=[Depends(get_principal)])
    app.include_router(core.router)
    # Аналитика практики — read-only и не зависит от профиля/БД: при пустой
    # коллекции отвечает 200 с дисклеймером и empty_reason.
    app.include_router(practice.router)
    if cfg.hitl_enabled:
        # Пауза перед генерацией: доступна в обоих профилях.
        app.include_router(hitl.router)
    if cfg.orchestrator_enabled:
        # M4: запуск оркестратора и чтение трассы.
        app.include_router(agents.router)
    if criminal_profile:
        # Уголовная версия: только анализ материалов защиты.
        app.include_router(criminal.router)
    else:
        # Гражданская версия: подготовка проекта иска/решения.
        app.include_router(claims.router)
        app.include_router(passport.router)
        app.include_router(drafts.router)
        app.include_router(facts.router)
        app.include_router(speech.router)
        app.include_router(demo.router)
        # Обратная совместимость: старый флаг включает контур на гражданском
        # стенде, не меняя профиль.
        app.include_router(criminal.router)

    @app.get("/api", include_in_schema=False)
    async def api_root() -> dict[str, str]:
        """Корень API: указать, где документацию и интерфейс."""
        info: dict[str, str] = {
            "name": "ИИ помощник судьи",
            "version": VERSION,
            "docs": "/docs",
            "health": "/api/health",
            "profile": cfg.product_profile.value,
        }
        if cfg.frontend_available:
            info["ui"] = "/app"
        return info

    @app.get("/", include_in_schema=False)
    async def root() -> Any:
        """Корень: открыть интерфейс, а если его нет — показать адреса.

        Человек, запустивший сервис, идёт по адресу без всякого /app:
        заставлять его угадывать путь к интерфейсу незачем.
        """
        if cfg.frontend_available:
            # Именно со слэшем: иначе относительные app.js/styles.css
            # браузер запрашивает у корня (/app.js) и интерфейс пустой.
            return RedirectResponse(url="/app/")
        return {
            "name": "ИИ помощник судьи",
            "version": VERSION,
            "docs": "/docs",
            "health": "/api/health",
            "note": "Веб-интерфейс не собран. API доступен по /api.",
        }

    if cfg.frontend_available:
        @app.get("/app", include_in_schema=False)
        async def app_root() -> RedirectResponse:
            """Без слэша относительные asset-ссылки уходят в корень."""
            return RedirectResponse(url="/app/", status_code=307)

        # Интерфейс раздаётся тем же приложением: один порт, один
        # источник происхождения, никакого CORS и отдельного сервера.
        app.mount(
            "/app",
            _NoCacheStaticFiles(
                directory=str(cfg.frontend_dir), html=True
            ),
            name="ui",
        )
    else:
        logger.warning(
            "Веб-интерфейс не найден в %s. API работает, интерфейс недоступен.",
            cfg.frontend_dir,
        )

    @app.exception_handler(Exception)
    async def unhandled_exception(request: Request, exc: Exception) -> JSONResponse:
        """Единый формат необработанных ошибок.

        Текст исключения возвращается в ответе только в debug-режиме:
        в сообщениях об ошибках не должно быть содержимого судебных документов.
        """
        logger.exception("Необработанная ошибка при обработке %s", request.url.path)
        detail = str(exc) if cfg.debug else "Внутренняя ошибка сервиса"
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": detail},
        )

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "8000")),
        reload=False,
        log_level="info",
    )
