"""Тесты API: /api/health, /api/info (п.38, п.58, п.59)."""

from __future__ import annotations

from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import AppEnv, EmbeddingProviderName, LLMProviderName, Settings
from app.embeddings.base import EmbeddingStatus
from app.main import create_app
from app.schemas.health import ComponentHealth, ComponentState


@pytest.fixture
async def client() -> AsyncClient:
    """Клиент поверх ASGI-приложения, без запуска сервера.

    Настройки заданы явно и без чтения .env: тесты не должны зависеть
    от локальной конфигурации машины. Иначе переключение провайдера
    в .env роняло бы тесты, к настройке которых отношения не имеют.
    """
    app = create_app(
        Settings(
            _env_file=None,
            app_env=AppEnv.DEVELOPMENT,
            llm_provider=LLMProviderName.MOCK,
            embedding_provider=EmbeddingProviderName.MOCK,
            ollama_enabled=False,
        )
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as test_client:
        yield test_client


class TestRoot:
    async def test_root_opens_interface_when_present(self, client: AsyncClient) -> None:
        """С интерфейсом корень ведёт на него.

        Человек, запустивший сервис, идёт по адресу без всякого /app:
        заставлять его угадывать путь незачем.
        """
        response = await client.get("/", follow_redirects=False)
        assert response.status_code in {302, 307}
        # Именно со слэшем: без него браузер ищет app.js у корня.
        assert response.headers["location"] == "/app/"
        redirected = await client.get("/app", follow_redirects=False)
        assert redirected.status_code == 307
        assert redirected.headers["location"] == "/app/"

    async def test_root_serves_info_without_interface(self, tmp_path: Path) -> None:
        """Без интерфейса корень отдаёт сведения о сервисе.

        Корень не должен отдавать 404 ни при каких условиях: иначе
        непонятно, запустился сервис или нет.
        """
        app = create_app(
            Settings(app_env=AppEnv.DEVELOPMENT, frontend_dir=tmp_path / "absent")
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            response = await c.get("/")

        assert response.status_code == 200
        assert response.json()["docs"] == "/docs"

    async def test_ui_is_served(self, client: AsyncClient) -> None:
        """Интерфейс действительно отдаётся, а не только задекларирован."""
        response = await client.get("/app/")
        assert response.status_code == 200
        assert "ИИ помощник судьи" in response.text

    async def test_api_root_reports_ui_path(self, client: AsyncClient) -> None:
        data = (await client.get("/api")).json()
        assert data["ui"] == "/app"
        assert data["docs"] == "/docs"


class TestHealth:
    async def test_health_returns_200(self, client: AsyncClient) -> None:
        """Health всегда отвечает: клиент должен видеть, ЧТО сломалось."""
        assert (await client.get("/api/health")).status_code == 200

    async def test_reports_backend_ok(self, client: AsyncClient) -> None:
        data = (await client.get("/api/health")).json()
        by_name = {c["name"]: c for c in data["components"]}
        assert by_name["Backend"]["state"] == ComponentState.OK.value

    async def test_ollama_not_required_in_development(self, client: AsyncClient) -> None:
        """П.38/п.57: на ноутбуке отсутствие Ollama — норма, не поломка."""
        data = (await client.get("/api/health")).json()
        by_name = {c["name"]: c for c in data["components"]}
        assert by_name["Ollama"]["state"] == ComponentState.NOT_REQUIRED.value
        assert by_name["Ollama"]["required"] is False

    async def test_gpu_not_required_in_development(self, client: AsyncClient) -> None:
        """П.50: GPU не требуется на DEV."""
        data = (await client.get("/api/health")).json()
        by_name = {c["name"]: c for c in data["components"]}
        assert by_name["GPU"]["state"] == ComponentState.NOT_REQUIRED.value

    async def test_llm_is_mock_in_development(self, client: AsyncClient) -> None:
        data = (await client.get("/api/health")).json()
        by_name = {c["name"]: c for c in data["components"]}
        assert by_name["LLM"]["state"] == ComponentState.MOCK.value
        assert by_name["LLM"]["required"] is False

    async def test_missing_postgres_is_degraded_not_error(self, client: AsyncClient) -> None:
        """PostgreSQL ещё не установлен — это DEGRADED, а не ERROR."""
        data = (await client.get("/api/health")).json()
        assert data["status"] in ("DEGRADED", "OK")

    async def test_summary_is_human_readable(self, client: AsyncClient) -> None:
        """Блок для scripts/health.ps1 (п.59)."""
        data = (await client.get("/api/health")).json()
        assert isinstance(data["summary"], dict)
        assert "Backend" in data["summary"]

    async def test_openapi_available(self, client: AsyncClient) -> None:
        assert (await client.get("/openapi.json")).status_code == 200


class TestInfo:
    async def test_info_reports_mock_mode(self, client: AsyncClient) -> None:
        data = (await client.get("/api/info")).json()
        assert data["llm_provider"] == "mock"
        assert data["embedding_provider"] == "mock"
        assert data["ollama_enabled"] is False

    async def test_info_follows_settings(self, tmp_path: Path) -> None:
        """/api/info показывает реальный режим, а не всегда «mock».

        Проверка на изолированных настройках: переключение провайдера
        должно отражаться в ответе без правки кода (п.61).
        """
        app = create_app(
            Settings(
                _env_file=None,
                app_env=AppEnv.DEVELOPMENT,
                llm_provider=LLMProviderName.OLLAMA,
                embedding_provider=EmbeddingProviderName.LOCAL,
                ollama_enabled=True,
            )
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            data = (await c.get("/api/info")).json()

        assert data["llm_provider"] == "ollama"
        assert data["embedding_provider"] == "local"
        assert data["ollama_enabled"] is True

    async def test_info_contains_legal_disclaimer(self, client: AsyncClient) -> None:
        """П.70: предупреждение обязано быть в интерфейсе."""
        data = (await client.get("/api/info")).json()
        disclaimer = data["disclaimer"]
        assert "не осуществляет правосудие" in disclaimer
        assert "проверке и редактированию" in disclaimer


class TestRuntimeMode:
    async def test_runtime_mode_declares_llm_required(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """На RTX 3050 настоящая модель обязательна (п.38)."""
        import app.main as main_module

        monkeypatch.setattr(
            main_module,
            "build_embedding_provider",
            lambda _cfg: _UnavailableEmbeddingProvider(),
        )
        monkeypatch.setattr(
            "app.services.health_service.build_embedding_provider",
            lambda _cfg: _UnavailableEmbeddingProvider(),
        )
        app = create_app(
            Settings(
                _env_file=None,
                app_env=AppEnv.RUNTIME,
                llm_provider=LLMProviderName.OLLAMA,
                embedding_provider=EmbeddingProviderName.LOCAL,
                ollama_enabled=True,
                ollama_model="qwen3.5:4b",
            )
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as test_client:
            data = (await test_client.get("/api/health")).json()

        by_name = {c["name"]: c for c in data["components"]}
        # Ollama недоступна в тесте -> UNAVAILABLE и required=True.
        assert by_name["Ollama"]["required"] is True
        assert by_name["GPU"]["required"] is True

    async def test_runtime_ready_endpoint(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import app.main as main_module

        monkeypatch.setattr(
            main_module,
            "build_embedding_provider",
            lambda _cfg: _UnavailableEmbeddingProvider(),
        )
        monkeypatch.setattr(
            "app.services.health_service.build_embedding_provider",
            lambda _cfg: _UnavailableEmbeddingProvider(),
        )
        app = create_app(
            Settings(
                _env_file=None,
                app_env=AppEnv.RUNTIME,
                llm_provider=LLMProviderName.OLLAMA,
                embedding_provider=EmbeddingProviderName.LOCAL,
                ollama_enabled=True,
            )
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as test_client:
            response = await test_client.get("/api/ready")
        assert response.status_code in (200, 503)


class _UnavailableEmbeddingProvider:
    name = "local"
    dimension = 1024
    status = EmbeddingStatus.UNAVAILABLE

    async def health(self) -> bool:
        return False

    async def embed(self, texts: list[str]) -> list[list[float]]:
        raise AssertionError("embed() не должен вызываться в тесте health/startup")


class _ReadyEmbeddingProvider:
    name = "local"
    dimension = 1024
    status = EmbeddingStatus.READY

    async def health(self) -> bool:
        return True

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [[0.0] * self.dimension for _ in texts]


class TestEmbeddingDegradedMode:
    async def test_unavailable_non_mock_embeddings_start_and_report_degraded(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """AGENTS: отсутствие эмбеддингов не ломает старт и даёт явный сигнал."""
        import app.main as main_module

        warnings: list[str] = []
        real_warning = main_module.logger.warning

        def _capture_warning(msg: str, *args: object, **kwargs: object) -> None:
            rendered = msg % args if args else str(msg)
            warnings.append(rendered)
            real_warning(msg, *args, **kwargs)

        monkeypatch.setattr(main_module.logger, "warning", _capture_warning)
        monkeypatch.setattr(
            main_module,
            "build_embedding_provider",
            lambda _cfg: _UnavailableEmbeddingProvider(),
        )
        monkeypatch.setattr(
            "app.services.health_service.build_embedding_provider",
            lambda _cfg: _UnavailableEmbeddingProvider(),
        )
        app = create_app(
            Settings(
                _env_file=None,
                app_env=AppEnv.DEVELOPMENT,
                llm_provider=LLMProviderName.MOCK,
                embedding_provider=EmbeddingProviderName.LOCAL,
                embeddings_optional=True,
                ollama_enabled=False,
            )
        )
        # Lifespan нужно запустить явно: ASGITransport не выполняет его сам.
        async with app.router.lifespan_context(app):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as test_client:
                response = await test_client.get("/api/health")

        assert response.status_code == 200
        data = response.json()
        by_name = {c["name"]: c for c in data["components"]}
        embeddings = by_name["Embeddings"]
        assert embeddings["state"] == ComponentState.UNAVAILABLE.value
        assert embeddings["required"] is False
        assert (
            embeddings["detail"]
            == "bge-m3 недоступна. Embedding provider unavailable. System is running in degraded/mock mode."
        )
        # Контракт общего статуса при embeddings_optional=true не меняем (решение владельца):
        # required=False, поэтому общий статус может оставаться не DEGRADED из-за embeddings.
        assert data["status"] in {"OK", "DEGRADED"}
        assert (
            "Embedding provider unavailable. System is running in degraded/mock mode."
            in warnings
        )

    async def test_mock_embeddings_do_not_log_unavailable_warning(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        import app.main as main_module

        def _must_not_be_called(_cfg: Settings) -> object:
            raise AssertionError("Проверка эмбеддингов не должна запускаться в mock-режиме")

        monkeypatch.setattr(main_module, "build_embedding_provider", _must_not_be_called)
        caplog.set_level("WARNING")

        app = create_app(
            Settings(
                _env_file=None,
                app_env=AppEnv.DEVELOPMENT,
                llm_provider=LLMProviderName.MOCK,
                embedding_provider=EmbeddingProviderName.MOCK,
                ollama_enabled=False,
            )
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as test_client:
            response = await test_client.get("/api/health")

        assert response.status_code == 200
        assert (
            "Embedding provider unavailable. System is running in degraded/mock mode."
            not in caplog.text
        )

    async def test_optional_unavailable_embeddings_do_not_change_overall_status(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """При embeddings_optional=true недоступные embeddings не меняют общий status.

        Осознанное решение (2026-12-10): деградация видна в компоненте Embeddings
        и в логе старта, но общий /api/health.status не переводится в DEGRADED
        только из-за опционального компонента. Изменение потребует отдельного
        решения владельца.
        """
        import app.services.health_service as health_service

        def _ok(name: str) -> ComponentHealth:
            return ComponentHealth(name=name, state=ComponentState.OK, detail="ok")

        async def _ok_db(_cfg: Settings) -> ComponentHealth:
            return _ok("Database")

        async def _ok_qdrant(_cfg: Settings) -> ComponentHealth:
            return _ok("Qdrant")

        async def _ok_llm(_cfg: Settings) -> ComponentHealth:
            return _ok("LLM")

        async def _ok_ollama(_cfg: Settings) -> ComponentHealth:
            return ComponentHealth(
                name="Ollama",
                state=ComponentState.NOT_REQUIRED,
                detail="not required",
                required=False,
            )

        monkeypatch.setattr(health_service, "_check_database", _ok_db)
        monkeypatch.setattr(health_service, "_check_qdrant", _ok_qdrant)
        monkeypatch.setattr(health_service, "_check_llm", _ok_llm)
        monkeypatch.setattr(health_service, "_check_ollama", _ok_ollama)
        monkeypatch.setattr(
            health_service,
            "build_embedding_provider",
            lambda _cfg: _UnavailableEmbeddingProvider(),
        )

        app = create_app(
            Settings(
                _env_file=None,
                app_env=AppEnv.DEVELOPMENT,
                llm_provider=LLMProviderName.MOCK,
                embedding_provider=EmbeddingProviderName.LOCAL,
                embeddings_optional=True,
                ollama_enabled=False,
            )
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as test_client:
            response = await test_client.get("/api/health")

        assert response.status_code == 200
        data = response.json()
        by_name = {c["name"]: c for c in data["components"]}
        embeddings = by_name["Embeddings"]
        assert embeddings["state"] == ComponentState.UNAVAILABLE.value
        assert embeddings["required"] is False
        assert (
            "Embedding provider unavailable. System is running in degraded/mock mode."
            in (embeddings["detail"] or "")
        )
        # Общий статус намеренно не меняется из-за опционального компонента.
        assert data["status"] == "OK"
