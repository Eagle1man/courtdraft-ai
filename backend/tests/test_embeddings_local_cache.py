"""Тесты дискового кэша локального провайдера эмбеддингов.

Кэш нужен для долгих CPU-прогонов (dense-замер bge-m3): повторный запуск
не должен заново считать уже посчитанные тексты.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.embeddings.local import EmbeddingsUnavailableError, LocalEmbeddingProvider


class _FakeResponse:
    def __init__(self, vectors: list[list[float]]) -> None:
        self._vectors = vectors

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, object]:
        return {"embeddings": self._vectors}


class _FakeClient:
    """Минимальный мок httpx.AsyncClient для /api/embed."""

    calls: list[dict[str, object]] = []
    vectors_by_batch: list[list[list[float]]] = []

    def __init__(self, *args: object, **kwargs: object) -> None:
        return None

    async def __aenter__(self) -> _FakeClient:
        return self

    async def __aexit__(self, *args: object) -> bool:
        return False

    async def post(self, url: str, *, json: dict[str, object]) -> _FakeResponse:
        _FakeClient.calls.append({"url": url, "json": json})
        if _FakeClient.vectors_by_batch:
            vectors = _FakeClient.vectors_by_batch.pop(0)
        else:
            # По умолчанию детерминированный вектор по индексу текста.
            inputs = list(json["input"])  # type: ignore[arg-type]
            vectors = [[float(len(text)), 1.0, 2.0, 3.0] for text in inputs]
        return _FakeResponse(vectors)


def _install_fake_client(monkeypatch: pytest.MonkeyPatch) -> type[_FakeClient]:
    _FakeClient.calls = []
    _FakeClient.vectors_by_batch = []
    monkeypatch.setattr("app.embeddings.local.httpx.AsyncClient", _FakeClient)
    return _FakeClient


class TestEmbeddingCacheDisabled:
    async def test_no_cache_keeps_previous_behavior(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _install_fake_client(monkeypatch)
        provider = LocalEmbeddingProvider(
            base_url="http://127.0.0.1:11434",
            model="bge-m3",
            dimension=4,
        )

        first = await provider.embed(["текст"])
        second = await provider.embed(["текст"])

        # Без кэша каждый вызов идёт в Ollama, как раньше.
        assert len(fake.calls) == 2
        assert first == second


class TestEmbeddingCacheEnabled:
    async def test_same_text_uses_cache_across_provider_instances(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        fake = _install_fake_client(monkeypatch)
        cache_path = tmp_path / "embeddings.sqlite3"

        first_provider = LocalEmbeddingProvider(
            base_url="http://127.0.0.1:11434",
            model="bge-m3",
            dimension=4,
            cache_path=cache_path,
        )
        second_provider = LocalEmbeddingProvider(
            base_url="http://127.0.0.1:11434",
            model="bge-m3",
            dimension=4,
            cache_path=cache_path,
        )

        first = await first_provider.embed(["один и тот же текст"])
        second = await second_provider.embed(["один и тот же текст"])

        # Второй экземпляр должен взять вектор с диска, а не из Ollama.
        assert len(fake.calls) == 1
        assert first == second
        assert cache_path.exists()

    async def test_different_texts_have_different_cache_keys(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        fake = _install_fake_client(monkeypatch)
        cache_path = tmp_path / "embeddings.sqlite3"
        provider = LocalEmbeddingProvider(
            base_url="http://127.0.0.1:11434",
            model="bge-m3",
            dimension=4,
            cache_path=cache_path,
        )

        vectors = await provider.embed(["альфа", "бета"])

        assert len(fake.calls) == 1
        inputs = fake.calls[0]["json"]["input"]  # type: ignore[index]
        assert inputs == ["альфа", "бета"]
        assert vectors[0] != vectors[1]

    async def test_different_models_do_not_share_cache_entry(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        fake = _install_fake_client(monkeypatch)
        cache_path = tmp_path / "embeddings.sqlite3"
        text = "одинаковый текст"

        provider_a = LocalEmbeddingProvider(
            base_url="http://127.0.0.1:11434",
            model="bge-m3",
            dimension=4,
            cache_path=cache_path,
        )
        provider_b = LocalEmbeddingProvider(
            base_url="http://127.0.0.1:11434",
            model="nomic-embed-text",
            dimension=4,
            cache_path=cache_path,
        )

        await provider_a.embed([text])
        await provider_b.embed([text])

        # Ключ включает модель, поэтому второй провайдер не берёт чужой вектор.
        assert len(fake.calls) == 2
        assert fake.calls[0]["json"]["model"] == "bge-m3"  # type: ignore[index]
        assert fake.calls[1]["json"]["model"] == "nomic-embed-text"  # type: ignore[index]

    async def test_partial_cache_requests_only_missing_texts_in_order(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        fake = _install_fake_client(monkeypatch)
        cache_path = tmp_path / "embeddings.sqlite3"
        provider = LocalEmbeddingProvider(
            base_url="http://127.0.0.1:11434",
            model="bge-m3",
            dimension=4,
            cache_path=cache_path,
            batch_size=8,
        )

        # Первый прогон кладёт в кэш только "уже есть".
        fake.vectors_by_batch = [[[10.0, 0.0, 0.0, 0.0]]]
        cached_only = await provider.embed(["уже есть"])

        # Второй прогон: первый элемент из кэша, второй должен уйти в Ollama.
        fake.vectors_by_batch = [[[20.0, 0.0, 0.0, 0.0]]]
        result = await provider.embed(["уже есть", "новый"])

        assert len(fake.calls) == 2
        second_call_inputs = fake.calls[1]["json"]["input"]  # type: ignore[index]
        assert second_call_inputs == ["новый"]
        assert result == [cached_only[0], [20.0, 0.0, 0.0, 0.0]]

    async def test_corrupted_cache_file_falls_back_without_breaking_embed(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        fake = _install_fake_client(monkeypatch)
        cache_path = tmp_path / "embeddings.sqlite3"
        cache_path.write_bytes(b"this is not a sqlite database")

        provider = LocalEmbeddingProvider(
            base_url="http://127.0.0.1:11434",
            model="bge-m3",
            dimension=4,
            cache_path=cache_path,
        )

        vectors = await provider.embed(["текст после повреждения"])

        # Повреждённый кэш не должен ронять embed: считаем через Ollama.
        assert len(fake.calls) == 1
        assert vectors == [[float(len("текст после повреждения")), 1.0, 2.0, 3.0]]

    async def test_unavailable_cache_path_falls_back_without_breaking_embed(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        fake = _install_fake_client(monkeypatch)
        # Каталог как путь к файлу SQLite не открывается как база.
        cache_path = tmp_path / "cache-dir"
        cache_path.mkdir()

        provider = LocalEmbeddingProvider(
            base_url="http://127.0.0.1:11434",
            model="bge-m3",
            dimension=4,
            cache_path=cache_path,
        )

        vectors = await provider.embed(["текст"])

        assert len(fake.calls) == 1
        assert len(vectors) == 1
        assert len(vectors[0]) == 4

    async def test_cache_error_does_not_hide_ollama_error(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        import httpx

        _install_fake_client(monkeypatch)
        cache_path = tmp_path / "embeddings.sqlite3"
        cache_path.write_bytes(b"broken")

        class _FailingClient(_FakeClient):
            async def post(self, url: str, *, json: dict[str, object]) -> _FakeResponse:
                raise httpx.ConnectError("ollama unavailable")

        monkeypatch.setattr("app.embeddings.local.httpx.AsyncClient", _FailingClient)
        provider = LocalEmbeddingProvider(
            base_url="http://127.0.0.1:11434",
            model="bge-m3",
            dimension=4,
            cache_path=cache_path,
        )

        with pytest.raises(EmbeddingsUnavailableError):
            await provider.embed(["текст"])
