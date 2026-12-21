"""Локальный провайдер эмбеддингов для машины с RTX 3050 (п.3, п.53).

Использует модель через Ollama-совместимый HTTP-интерфейс.

Ключевое требование (п.53): если модель недоступна, провайдер НЕ падает,
а переходит в состояние unavailable. Приложение продолжает работать
в degraded-режиме и сообщает об этом в /api/health и в UI.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import sqlite3
import threading
from collections.abc import Sequence
from pathlib import Path

import httpx

from app.embeddings.base import EmbeddingStatus

logger = logging.getLogger(__name__)

# Ollama на CPU иногда не укладывается в первый запрос после загрузки
# модели: компиляция ядра и разогрев занимают больше, чем обычный
# вызов. Повторяем только transient-таймаут; устойчивая недоступность
# по-прежнему заканчивается исключением.
_EMBED_RETRIES = 2
_RETRY_DELAY_SEC = 1.0


class EmbeddingsUnavailableError(RuntimeError):
    """Модель эмбеддингов недоступна.

    Вызывающий код должен переходить в degraded-режим, а не падать:
    backend обязан стартовать на машине без GPU.
    """


class _EmbeddingDiskCache:
    """Дисковый кэш векторов эмбеддингов (SQLite).

    Зачем: вычисление эмбеддингов на CPU-стенде занимает часы (5961 чанк
    bge-m3), а повторный прогон без кэша снова обращается к Ollama. Кэш
    переживает перезапуск процесса и позволяет прервать/продолжить замер.

    Формат: SQLite-файл с таблицей ``embeddings``.
    Ключ: SHA-256 от ``model + "\\0" + text`` в UTF-8 (текст и вектор
    в логах/ключах не пишем). Значение: JSON-массив float (исходная
    размерность). При чтении вектор с неверной длиной считается промахом
    и пересчитывается — это защищает от смены модели/размерности.

    Ошибки кэша не роняют embed: повреждённый или недоступный файл
    переводит кэш в отключённое состояние, пишется warning без текстов.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._connection: sqlite3.Connection | None = None
        self._disabled = False

    def close(self) -> None:
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None

    def get_many(self, keys: Sequence[str]) -> dict[str, list[float]]:
        """Вернуть найденные векторы по ключам.

        При ошибке чтения кэш отключается (fallback на работу без кэша),
        чтобы не спамить предупреждениями на каждом батче.
        """
        if self._disabled or not keys:
            return {}
        with self._lock:
            conn = self._ensure_connection()
            if conn is None:
                return {}
            try:
                placeholders = ",".join("?" for _ in keys)
                query = (
                    "SELECT key, vector FROM embeddings "  # noqa: S608 - плейсхолдеры, не данные
                    f"WHERE key IN ({placeholders})"
                )
                rows = conn.execute(query, list(keys)).fetchall()
            except sqlite3.Error:
                self._disable("чтения")
                return {}

        found: dict[str, list[float]] = {}
        for key, blob in rows:
            vector = self._decode_vector(blob)
            if vector is not None:
                found[str(key)] = vector
        return found

    def put_many(self, items: Sequence[tuple[str, list[float]]]) -> None:
        """Сохранить векторы. Ошибка записи отключает только кэш."""
        if self._disabled or not items:
            return
        with self._lock:
            conn = self._ensure_connection()
            if conn is None:
                return
            try:
                conn.executemany(
                    "INSERT OR REPLACE INTO embeddings(key, dim, vector) VALUES (?, ?, ?)",
                    [(key, len(vector), json.dumps(vector)) for key, vector in items],
                )
                conn.commit()
            except sqlite3.Error:
                self._disable("записи")

    def _ensure_connection(self) -> sqlite3.Connection | None:
        if self._disabled:
            return None
        if self._connection is not None:
            return self._connection
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self._path), timeout=30, isolation_level=None)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS embeddings ("
                "key TEXT PRIMARY KEY, "
                "dim INTEGER NOT NULL, "
                "vector BLOB NOT NULL"
                ")"
            )
            self._connection = conn
        except (OSError, sqlite3.Error):
            self._disable("открытия")
            return None
        return self._connection

    def _disable(self, phase: str) -> None:
        # Текстов и векторов в лог не пишем; путь полезен для диагностики.
        logger.warning(
            "Кэш эмбеддингов недоступен (%s, путь: %s). Работаем без кэша.",
            phase,
            self._path,
        )
        self._disabled = True
        if self._connection is not None:
            with contextlib.suppress(sqlite3.Error):
                self._connection.close()
            self._connection = None

    @staticmethod
    def _decode_vector(blob: object) -> list[float] | None:
        if not isinstance(blob, (str, bytes, bytearray)):
            return None
        try:
            raw = json.loads(blob)
        except (TypeError, ValueError):
            return None
        if not isinstance(raw, list):
            return None
        try:
            return [float(value) for value in raw]
        except (TypeError, ValueError):
            return None


def _cache_key(model: str, text: str) -> str:
    """Детерминированный ключ кэша без хранения текста."""
    payload = f"{model}\x00{text}".encode()
    return hashlib.sha256(payload).hexdigest()


class LocalEmbeddingProvider:
    """Реальные эмбеддинги через Ollama.

    Состояние (READY / UNAVAILABLE) определяется лениво и кэшируется,
    чтобы не опрашивать модель на каждый вызов health.
    """

    name = "local"

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        dimension: int = 1024,
        timeout_sec: int = 60,
        batch_size: int = 16,
        cache_path: Path | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._dimension = dimension
        self._timeout = timeout_sec
        self._batch_size = max(1, batch_size)
        self._status = EmbeddingStatus.UNAVAILABLE
        self._lock = asyncio.Lock()
        # Кэш опционален: None (по умолчанию) сохраняет прежнее поведение.
        self._cache = _EmbeddingDiskCache(cache_path) if cache_path is not None else None

    @property
    def status(self) -> EmbeddingStatus:
        return self._status

    @property
    def dimension(self) -> int:
        return self._dimension

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Построить векторы батчами (п.54 — ограничение памяти).

        При включённом кэше недостающие тексты считаются через Ollama,
        новые векторы сохраняются, а порядок результата совпадает с входом.
        """
        if not texts:
            return []

        if self._cache is None:
            return await self._embed_all(list(texts))

        return await self._embed_cached(list(texts))

    async def health(self) -> bool:
        """Проверить доступность модели."""
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                response = await client.get(f"{self._base_url}/api/tags")
                response.raise_for_status()
                names = {m.get("name", "") for m in response.json().get("models", [])}
        except httpx.HTTPError:
            await self._mark(EmbeddingStatus.UNAVAILABLE)
            return False

        base = self._model.split(":")[0]
        ready = any(n == self._model or n.split(":")[0] == base for n in names)
        await self._mark(EmbeddingStatus.READY if ready else EmbeddingStatus.UNAVAILABLE)
        return ready

    async def _embed_all(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            batch = texts[start : start + self._batch_size]
            vectors.extend(await self._embed_batch(batch))
        return vectors

    async def _embed_cached(self, texts: list[str]) -> list[list[float]]:
        keys = [_cache_key(self._model, text) for text in texts]
        cached = self._cache.get_many(keys) if self._cache is not None else {}

        # Результат собираем в исходном порядке; кэш используем только для
        # векторов ожидаемой размерности.
        result: list[list[float] | None] = [None] * len(texts)
        missing_indices: list[int] = []
        missing_keys: list[str] = []
        for index, key in enumerate(keys):
            vector = cached.get(key)
            if vector is not None and len(vector) == self._dimension:
                result[index] = vector
            else:
                missing_indices.append(index)
                missing_keys.append(key)

        if missing_indices:
            missing_texts = [texts[index] for index in missing_indices]
            computed = await self._embed_all(missing_texts)
            fresh: list[tuple[str, list[float]]] = []
            for index, key, vector in zip(missing_indices, missing_keys, computed, strict=True):
                result[index] = vector
                # Сохраняем только реальные промахи; дубликаты в одном запросе
                # безопасно перезаписываются одинаковым значением.
                fresh.append((key, vector))
            if self._cache is not None:
                self._cache.put_many(fresh)

        # На этом этапе все позиции заполнены (иначе _embed_all бы бросил).
        return [vector if vector is not None else self._fit_dimension([]) for vector in result]

    async def _embed_batch(self, batch: Sequence[str]) -> list[list[float]]:
        """Один запрос embeddings к Ollama, с повтором при таймауте."""
        last_error: Exception | None = None
        data: dict[str, object] | None = None
        for attempt in range(_EMBED_RETRIES + 1):
            try:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    response = await client.post(
                        f"{self._base_url}/api/embed",
                        json={"model": self._model, "input": list(batch)},
                    )
                    response.raise_for_status()
                    data = response.json()
                # Успешный повтор должен обнулить ошибку первой попытки.
                last_error = None
                break
            except (httpx.TimeoutException, KeyError) as exc:
                last_error = exc
                if attempt >= _EMBED_RETRIES:
                    break
                logger.warning(
                    "Таймаут эмбеддингов (попытка %d из %d), повтор",
                    attempt + 1,
                    _EMBED_RETRIES + 1,
                )
                await asyncio.sleep(_RETRY_DELAY_SEC * (attempt + 1))
            except httpx.HTTPError as exc:
                last_error = exc
                break

        if last_error is not None or data is None:
            await self._mark(EmbeddingStatus.UNAVAILABLE)
            raise EmbeddingsUnavailableError(
                f"Модель эмбеддингов {self._model} недоступна ({last_error}). "
                "Система работает в degraded-режиме."
            ) from last_error

        vectors = data.get("embeddings")
        if not isinstance(vectors, list) or len(vectors) != len(batch):
            await self._mark(EmbeddingStatus.UNAVAILABLE)
            raise EmbeddingsUnavailableError(
                f"Ollama вернула {len(vectors) if isinstance(vectors, list) else 'нет'} "
                f"векторов вместо {len(batch)}"
            )

        # Размерность может отличаться от заявленной (другая модель).
        # Приводим к ожидаемой: иначе Qdrant отвергнет точки.
        normalised = [self._fit_dimension(v) for v in vectors]
        await self._mark(EmbeddingStatus.READY)
        return normalised

    def _fit_dimension(self, vector: object) -> list[float]:
        """Привести вектор к ожидаемой размерности.

        Обрезка или дополнение нулями. Не идеально, но лучше, чем упасть:
        размерность вектора — свойство индекса, а не повод блокировать работу.
        """
        values = [float(v) for v in vector] if isinstance(vector, list) else []
        if len(values) == self._dimension:
            return values
        if len(values) > self._dimension:
            return values[: self._dimension]
        return values + [0.0] * (self._dimension - len(values))

    async def _mark(self, status: EmbeddingStatus) -> None:
        """Обновить состояние, логируя переход в UNAVAILABLE."""
        async with self._lock:
            was_ready = self._status is EmbeddingStatus.READY
            if status is EmbeddingStatus.UNAVAILABLE and was_ready:
                logger.warning(
                    "Embedding provider unavailable. System is running in degraded/mock mode."
                )
            self._status = status


class HashEmbeddingProvider:
    """Резервный провайдер на случай недоступности реальной модели.

    Используется, когда EMBEDDINGS_OPTIONAL=true и локальная модель
    не поднялась: система продолжает работать, RAG остаётся функциональным
    в тестовом режиме, а /api/health показывает degraded.
    """

    name = "hash-fallback"

    def __init__(self, dimension: int = 1024) -> None:
        self._dimension = dimension

    @property
    def status(self) -> EmbeddingStatus:
        return EmbeddingStatus.UNAVAILABLE

    @property
    def dimension(self) -> int:
        return self._dimension

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]

    async def health(self) -> bool:
        return False

    def _vector(self, text: str) -> list[float]:
        digest = hashlib.sha256((text or "").encode("utf-8")).digest()
        vector = [0.0] * self._dimension
        for i in range(min(64, len(text or "") // 24 + 1)):
            value = digest[i % len(digest)]
            vector[value % self._dimension] += 1.0 if value % 2 == 0 else -1.0
        return vector
