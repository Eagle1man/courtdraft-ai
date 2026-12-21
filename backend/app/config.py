"""Конфигурация CourtDraft AI.

Единственный модуль, который читает переменные окружения. Всё остальное
получает настройки черезDepends(get_settings) или через передачу параметров.

Ключевой инвариант: переключение MOCK -> REAL не требует правок в коде.
Различие только в LLM_PROVIDER / EMBEDDING_PROVIDER (п.61 ТЗ).
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_DIR.parent


class LLMProviderName(StrEnum):
    """Провайдеры генерации. Бизнес-логика знает только интерфейс."""

    MOCK = "mock"
    OLLAMA = "ollama"
    OPENAI = "openai"


class ProductProfile(StrEnum):
    """Профиль поставки: две версии одного backend на разных портах.

    `civil` — подготовка проектов по гражданским и арбитражным делам.
    `criminal` — изолированный анализ материалов защиты.
    """

    CIVIL = "civil"
    CRIMINAL = "criminal"


class CriminalClaimMode(StrEnum):
    """Способ получить цитаты от модели в уголовном контуре.

    * `select` — модель выбирает номер готовой выдержки; цитату берёт код,
                 поэтому выдумать её невозможно. Режим по умолчанию.
    * `free`   — модель пишет цитату сама; прежнее поведение, оставлено для
                 сравнения и отката без правки кода.
    """

    SELECT = "select"
    FREE = "free"


class AuthMode(StrEnum):
    """Режим аутентификации.

    * `off`  — поведение по умолчанию, без входа и без проверки владельца;
               для single-user/demo. Ничего не включается автоматически.
    * `local` — локальные аккаунты, сессии и изоляция дел. Включается только
                явно после security review/sign-off (T8 gate).
    """

    OFF = "off"
    LOCAL = "local"


class EmbeddingProviderName(StrEnum):
    """Провайдеры эмбеддингов (п.53)."""

    MOCK = "mock"
    LOCAL = "local"


class OCRBackendName(StrEnum):
    """Локальные OCR-движки. Облачные сервисы намеренно исключены (п.44)."""

    TESSERACT = "tesseract"
    OCRIA = "ocria-nano"


class QdrantMode(StrEnum):
    """Режим Qdrant.

    * `memory` — встроенный, живёт до перезапуска (тесты, MOCK);
    * `local` — встроенный с файлом на диске: индекс переживает
      перезапуск, отдельный сервер не нужен;
    * `server` — внешний Qdrant по HTTP.
    """

    MEMORY = "memory"
    LOCAL = "local"
    SERVER = "server"


class AppEnv(StrEnum):
    DEVELOPMENT = "development"
    RUNTIME = "runtime"


class CaseKnowledgeWikiMode(StrEnum):
    """Режим CKB. `ACTIVE` намеренно отсутствует: production-включение запрещено."""

    OFF = "off"
    BUILD_ONLY = "build_only"
    SHADOW = "shadow"
    MANUAL_PREVIEW = "manual_preview"


class Settings(BaseSettings):
    """Настройки приложения, загружаемые из .env."""

    model_config = SettingsConfigDict(
        env_file=(PROJECT_ROOT / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ── Приложение ──────────────────────────────────────────────────────
    app_name: str = "Помощник в суде"
    app_env: AppEnv = AppEnv.DEVELOPMENT

    # --- Auth (T8, подготовка; по умолчанию выключено) ---
    # off = текущее поведение без изменений; local = вход/сессии/изоляция.
    # Включение local в установщике/LAN — только после security review/sign-off.
    auth_mode: AuthMode = AuthMode.OFF
    # Секрет для подписи/защиты сессионных данных (если используется). Пустой
    # в off-режиме допустим; при local должен быть задан явно администратором.
    session_secret: str = ""
    session_ttl_hours: int = 24 * 7
    session_cookie_name: str = "courtdraft_session"
    # Требовать CSRF-токен для state-changing запросов при cookie-auth (local).
    auth_csrf_enabled: bool = True
    # Разрешить bootstrap первого администратора только при пустой таблице users.
    auth_allow_bootstrap_admin: bool = True
    # JWT (M5): access короткоживущий, refresh хранится хешем в user_sessions.
    jwt_access_ttl_min: int = 15
    jwt_refresh_ttl_hours: int = 24 * 7
    # Append-only аудит с хэш-цепочкой; файл локальный, в git не попадает.
    audit_log_path: Path = PROJECT_ROOT / "data" / "audit" / "audit.jsonl"
    # Ограничение частоты запросов (slowapi). Выключается в тестах флагом.
    rate_limit_enabled: bool = True

    debug: bool = False
    log_level: str = "INFO"
    # S105: это не пароль, а заглушка; реальное значение приходит из .env,
    # которого в репозитории нет. Срабатывание ложное.
    secret_key: str = "change-me-in-production"  # noqa: S105

    # ── Лицензирование ───────────────────────────────────────────────────
    # Лицензионный файл с ЭЦП правообладателя. Проверка офлайн, без сети.
    # По умолчанию — <каталог программы>/license.lic (PROJECT_ROOT в поставке).
    license_file: Path = PROJECT_ROOT / "license.lic"
    # true = без действующей лицензии программа не формирует проект
    # (только демонстрационный режим). false = проверка не блокирует.
    license_required: bool = True

    # ── Главный переключатель MOCK / REAL ───────────────────────────────
    llm_provider: LLMProviderName = LLMProviderName.MOCK
    embedding_provider: EmbeddingProviderName = EmbeddingProviderName.MOCK

    # ── Ollama ──────────────────────────────────────────────────────────
    ollama_enabled: bool = False
    ollama_base_url: str = "http://host.docker.internal:11434"
    #: CGNAT 100.64.0.0/10 — не RFC1918, по умолчанию внешний.
    #: Диапазон не маршрутизируется в интернет и используется Tailscale/
    #: ZeroTier. true — только для стенда в tailnet, где Ollama доступна
    #: по адресу 100.x. Молчаливое расширение egress запрещено.
    allow_cgnat_local_hosts: bool = False
    ollama_model: str = "qwen2.5:1.5b"
    ollama_timeout_sec: int = 120
    #: Модели на стенде (meno-lite-q4, ruadapt-qwen7b-q4) держат 32768
    #: токенов. 4096 обрезал протокол и выдержки, и модель отвечала по
    #: неполному материалу. 8192 — рабочий запас без роста KV-кэша сверх
    #: памяти RTX 3050.
    ollama_num_ctx: int = 8192
    #: Генерация юридического текста: температура 0.0 убирает случайные
    #: пересказы, из-за которых quote-gate отклоняет пункты.
    ollama_temperature: float = 0.0
    #: top_k=1 — жадный выбор токена. Для дословного цитирования это
    #: главный рычаг: модель не уходит в синонимы вместо копирования.
    ollama_top_k: int = 1
    #: top_p=1.0 не сужает распределение сверх top_k; значения ниже
    #: включают только вместе с top_k>1.
    ollama_top_p: float = 1.0
    # Повтор фраз у малых моделей может съедать весь num_predict: ответ
    # выглядит пустым, хотя eval_count уже исчерпан. 1.0 — нейтральное
    # значение Ollama; увеличивать только точечно и осознанно.
    ollama_repeat_penalty: float = 1.0

    # ── OpenAI-совместимый провайдер (ZvenoAI / DeepSeek Flash) ─────────
    # Внешняя модель включается ключом. Без ключа фабрика возвращает MOCK,
    # чтобы сервис стартовал в degraded-режиме (п.53), а не падал.
    #
    # Облако по умолчанию ЗАПРЕЩЕНО: даже с ключом и LLM_PROVIDER=openai
    # запросы наружу не уходят, пока явно не выставлено ALLOW_CLOUD_LLM=true.
    # Это защита от случайной отправки данных дела во внешний API.
    allow_cloud_llm: bool = False
    openai_base_url: str = "https://api.zveno.ai/v1"
    openai_api_key: str = ""
    openai_model: str = "deepseek/deepseek-v4-flash-0731"
    # Автовыбор самой дешёвой модели семейства DeepSeek Flash по размеру
    # запроса. При смене цен Zveno выбор пересчитывается сам.
    openai_model_auto: bool = True
    openai_model_filter: str = "deepseek"
    openai_expected_out_tokens: int = 300
    openai_timeout_sec: int = 120
    # Нижняя граница ответа: у DeepSeek есть reasoning, и при малом
    # max_tokens модель тратит бюджет на размышления и отдаёт пустой content.
    openai_max_tokens: int = 700
    openai_temperature: float = 0.1
    openai_retries: int = 2
    #: -1 = наследовать openai_retries; отдельный бюджет на сетевые/HTTP-отказы.
    openai_transport_retries: int = -1
    #: Отдельный бюджет повторов при пустом ответе модели.
    openai_empty_retry_budget: int = 1
    openai_retry_delay: float = 0.6
    openai_reasoning_effort: str = "none"
    # Цены-заглушки на случай, если /models недоступен. ₽ за 1M токенов.
    openai_price_in: float = 8.3899704
    openai_price_out: float = 27.0644205
    openai_price_cache: float = 2.706442
    openai_price_ttl_sec: int = 21600

    # ── Квота на сильную модель (тест на живых пользователях) ───────────
    # Первым N делам достаётся сильная модель, остальным — быстрая.
    # Нужно, чтобы на одном CPU-узле сравнить качество двух моделей,
    # не ставя всех в очередь на медленную. Назначение фиксируется в
    # журнале и не меняется при повторной генерации того же дела.
    model_routing_enabled: bool = False
    strong_model: str = ""
    weak_model: str = ""
    strong_model_quota: int = 0

    # ── Маршрут по задачам: разные модели на черновик и на извлечение ────
    # На одном CPU-узле держать две модели одновременно можно, но качество
    # у них разное: юридический текст лучше пишет одна, строгую схему
    # держит другая. Пусто — берётся ollama_model (поведение не меняется).
    # Значения можно задавать и переменными окружения
    # MODEL_ROUTE_<ЗАДАЧА>; окружение важнее этих полей.
    model_route_section_draft: str = ""
    model_route_section_retry: str = ""
    model_route_facts_extraction: str = ""
    #: Доменная CPT-адаптация Vikhr-7B (обучена на ГК/ГПК/АПК, GGUF Q4_K_M).
    #: Golden-eval: schema_valid 0.7 против 0.0 у базовой Vikhr-7B, fail=0.
    #: Пусто по умолчанию — основная модель не меняется; включение — решение
    #: человека через MODEL_ROUTE_SECTION_DRAFT_CPT или это поле.
    model_route_section_draft_cpt: str = ""

    # ── Реестр фактов (этап 2–3 ТЗ) ─────────────────────────────────────
    # Извлечение фактов и проверка цитат выключены по умолчанию: это
    # новый слой, и он не должен менять поведение сервиса, пока не
    # измерен. Включается флагом и отдельной моделью: быстрая 1.5B
    # разбирает категории за десятки секунд, 7B на CPU — минуты.
    #: Preflight «извлечь → проверить → генерировать». По умолчанию выключен:
    #: старые сценарии и A25 не меняются.
    answer_contract_enabled: bool = False
    facts_enabled: bool = False
    # Пусто — берётся ollama_model.
    facts_model: str = ""
    # Сколько документов дела разбирать за один прогон: каждый документ
    # это четыре вызова модели, и без ограничения прогон уходит в часы.
    facts_max_documents: int = 6
    facts_max_chars: int = 6000

    # ── Профиль поставки ────────────────────────────────────────────────
    # Один репозиторий, две версии: civil и criminal. Профиль задаётся
    # переменной PRODUCT_PROFILE; каждый процесс использует свои БД,
    # индекс и каталоги через переменные окружения (см. scripts/run_*_profile).
    product_profile: ProductProfile = ProductProfile.CIVIL

    # ── Уголовный контур (анализ материалов защиты) ────────────────────
    # По умолчанию выключен: гражданский pipeline и /draft не меняются.
    criminal_enabled: bool = False
    # Секрет установки для вывода per-case ключа vault. Соль лежит в vault,
    # но сам секрет хранится только в .env/секрете окружения, не в БД и git.
    criminal_vault_secret: SecretStr = SecretStr("")
    # Режим цитирования во внешнем шаге. `select` по умолчанию: модель
    # выбирает номер готовой выдержки, а не пишет цитату — иначе локальная
    # модель пересказывает источник и quote-gate отклоняет 7 из 10 пунктов.
    criminal_claim_mode: CriminalClaimMode = CriminalClaimMode.SELECT
    #: Сколько дополнительных вызовов модели делать, чтобы исправить
    #: отклонённые гейтом пункты. 0 выключает ремонт.
    criminal_claim_repair_attempts: int = 2
    #: Сколько вариантов ответа генерировать и выбирать лучший по числу
    #: принятых пунктов. 1 выключает отбор (ровно один вызов).
    criminal_claim_best_of: int = 1
    #: Температура генераций best-of-N: варианты должны отличаться, иначе
    #: отбор бессмысленен. На одиночный вызов не влияет.
    criminal_claim_best_of_temperature: float = 0.7

    # ── Маршрутизация и кэш ответов модели (Этап 7) ────────────────────
    # По умолчанию один и тот же ответ на один и тот же запрос берётся из
    # кэша: повторная генерация того же раздела не должна стоить минуты
    # на CPU. Кэш можно выключить, не меняя код.
    response_cache_enabled: bool = True
    response_cache_ttl_seconds: int = 86400
    response_cache_max_entries: int = 500
    # Кэш применяется при температуре не выше этой. Выше ответы должны
    # различаться (best-of-N), и подмена их одним кэшированным текстом
    # сломала бы отбор вариантов.
    response_cache_max_temperature: float = 0.1
    # Пусто — кэш только в памяти процесса. Путь к файлу SQLite —
    # кэш переживает перезапуск: модель на CPU считается минутами,
    # и терять эти ответы при каждом старте незачем.
    response_cache_path: str = ""
    # ── Смысловой фильтр инструкций (необязательно) ────────────────────
    # Второй слой поверх детектора формулировок: классификатор
    # Prompt Guard. Выключен по умолчанию — это отдельные зависимости
    # (transformers, torch) и отдельная модель; документация в
    # docs/injection-filter-model.md.
    injection_guard_enabled: bool = False
    injection_guard_model: str = "meta-llama/Llama-Prompt-Guard-2-86M"
    injection_guard_threshold: float = 0.5

    # ── Embeddings (п.53) ──────────────────────────────────────────────
    embedding_dim: int = 1024
    embedding_model: str = "bge-m3"
    # Система обязана стартовать без модели эмбеддингов.
    embeddings_optional: bool = True
    # Дисковый кэш векторов для локального провайдера (по умолчанию выключен).
    # Зачем: dense-замер и переиндексация на CPU-стенде считаются часами
    # (5961 чанк × bge-m3), а повторный прогон без кэша снова дёргает Ollama.
    # Кэш включается только явным путём, чтобы не менять поведение тестов и
    # стендов, где путь не задан.
    embedding_cache_path: Path | None = None

    # ── PostgreSQL ──────────────────────────────────────────────────────
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "courtdraft"
    postgres_user: str = "courtdraft"
    # S105: локальные credentials для разработки, переопределяются в .env.
    postgres_password: str = "courtdraft"  # noqa: S105
    # Пусто = выбирать автоматически (см. db.session.build_database_url).
    # Раньше здесь стоял URL из .env.example, и его нельзя было отличить от
    # «пользователь задал вручную»: приложение молча уходило в SQLite
    # вопреки явно прописанному PostgreSQL.
    database_url: str = ""

    # ── Qdrant ──────────────────────────────────────────────────────────
    qdrant_mode: QdrantMode = QdrantMode.MEMORY
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: str = ""
    #: Каталог локального индекса (режим `local`). Относительный путь
    #: считается от корня проекта, чтобы не зависеть от рабочего каталога.
    qdrant_path: str = "data/qdrant"
    qdrant_collection_laws: str = "legal_laws"
    qdrant_collection_cases: str = "legal_cases"
    qdrant_collection_documents: str = "case_documents"

    # ── База знаний по нормам ───────────────────────────────────────────
    #: Подмешивать ли статьи кодекса в подсказку модели. По умолчанию
    #: выключено: индекс должен быть построен, иначе генерация не должна
    #: зависеть от его наличия.
    rag_laws_enabled: bool = False
    rag_laws_top_k: int = 5
    #: Сколько знаков норм отдавать модели за один раздел.
    rag_laws_context_chars: int = 1500

    # ── RAG (п.14, п.25) ───────────────────────────────────────────────
    chunk_size: int = 800
    chunk_overlap: int = 120
    retrieval_top_k: int = 10
    retrieval_candidates: int = 50
    rrf_k: int = 60
    #: Двухступенчатый поиск: dense+BM25+RRF → локальный rerank кандидатов.
    #: По умолчанию выключено; индекс и A25 от этого не зависят.
    rerank_enabled: bool = False
    rerank_model: str = "qwen2.5:1.5b"
    rerank_candidates: int = 30
    rerank_max_chars: int = 800
    rerank_timeout_sec: int = 120

    # ── Генерация проекта ───────────────────────────────────────────────
    #: Предел ответа модели на раздел. 420 — для 1.5B на CPU: больше она
    #: не держит, качество падает быстрее, чем растёт время. Для 7B
    #: поднимается до 1 000–1 500 (см. docs/7b-tuning.md).
    #: Какие разделы разрешено отдавать модели. Остальные собираются
    #: правилами. Для qwen2.5:1.5b достаточно "established"; для сильных
    #: моделей — "established,motivating".
    model_sections: str = "established,motivating"
    # GraphRAG: добавлять в промпт связанные факты/суммы/нормы из графа.
    graphrag_enabled: bool = False
    # HITL: проект создаётся только после подтверждения человека.
    # По умолчанию выключено, чтобы не менять существующие сценарии и A25.
    hitl_enabled: bool = False
    # M4: оркестратор агентов (plan → retrieve → analyze → draft → verify).
    # Отдельный флаг: multi_agent_enabled уже включает старый run_pipeline.
    orchestrator_enabled: bool = False
    #: Трассы запусков — только хеши и статусы, но каталог всё равно вне git.
    runs_dir: Path = PROJECT_ROOT / "data" / "runs"
    # Multi-agent: research → verify → synthesize → generate → review.
    multi_agent_enabled: bool = False
    #: Таймаут генерации одного раздела проекта (сек). Отдельно от
    #: OLLAMA_TIMEOUT_SEC: общий таймаут Ollama (health/preflight/прочие
    #: вызовы) остаётся прежним, а генерация раздела на CPU 7B может
    #: занимать 3–5 минут. 300 с — запас для qwen2.5:7b на CPU без
    #: чрезмерного ожидания при зависании. Если оператор поднимал
    #: OLLAMA_TIMEOUT_SEC именно ради черновика — задайте
    #: DRAFT_SECTION_TIMEOUT_SEC тем же или большим значением.
    draft_section_timeout_sec: int = 300
    draft_max_tokens: int = 420
    #: Вторая попытка с якорем: лимит выше, потому что первый ответ мог
    #: оборваться на рассуждении.
    draft_max_tokens_retry: int = 760
    #: Сколько знаков сплошных текстов документов отдавать модели на
    #: раздел. Привязано к num_ctx: 4 000 знаков ≈ 1 200 токенов.
    draft_context_chars: int = 4000
    #: V15: строгий контракт `<answer>{JSON}</answer>` для draft-секций.
    #: Выключен по умолчанию, чтобы legacy plain-text путь не менялся.
    draft_structured_output_enabled: bool = False
    #: Версия контракта structured output (см. drafting/draft_output_schema).
    draft_structured_output_schema_version: str = "v1"
    #: Сколько форматных repair-попыток делать. Repair не меняет факты и цитаты.
    draft_structured_max_repairs: int = 1

    # ── Case Knowledge Wiki (CKB, выключено по умолчанию) ───────────────
    #: CKB build/query не выполняется, router не монтируется, production path
    #: не меняется. Включение — только после GATE 3 и решения владельца.
    case_knowledge_wiki_enabled: bool = False
    #: off | build_only | shadow | manual_preview. `active` запрещён.
    case_knowledge_wiki_mode: CaseKnowledgeWikiMode = CaseKnowledgeWikiMode.OFF

    # ── Фоновые задания ─────────────────────────────────────────────────
    #: Возобновлять незавершённые задания после перезапуска службы.
    #: Выключение возвращает прежнее поведение: задание помечается
    #: прерванным и остаётся за пользователем.
    job_resume_enabled: bool = True
    #: Сколько раз одно задание можно повторить. Одна попытка: если
    #: задание валит процесс, повтор после каждого рестарта превратил бы
    #: службу в цикл падений.
    job_resume_max_attempts: int = 1
    #: Сколько генераций выполнять одновременно. Один слот — осознанный
    #: выбор: модель одна и живёт на CPU, параллельные прогоны дают своп
    #: и падение по памяти, а не ускорение. Остальные задания честно ждут
    #: в очереди и видят свою позицию и оценку времени.
    generation_max_concurrency: int = 1

    # ── Case Evidence / 500+ документов (этап 1, выключено по умолчанию) ─
    #: Включает новый слой приёма и трассируемого хранения материалов дела.
    #: По умолчанию выключено: существующий ingestion/pipeline не меняется.
    case_ingest_enabled: bool = False
    case_ingest_max_documents: int = 500
    case_ingest_workers: int = 1
    case_ingest_batch_size: int = 10
    case_ingest_retry_limit: int = 3
    case_index_incremental: bool = True
    case_lexical_search_enabled: bool = True
    case_dense_search_enabled: bool = True
    case_reranker_enabled: bool = False

    # -- Phase 2B: provenance-связка факт/сумма -> evidence span (по умолчанию выключено) --
    # Включает запись link-таблиц fact/amount -> evidence span при dual-write.
    # По умолчанию выключено; каскадно другие флаги не включает.
    case_fact_evidence_linking_enabled: bool = False
    # Включает проверку SourceSpanResolver/EvidenceIntegrityValidator при dual-write
    # ingestion/fact trace. По умолчанию выключено; каскадно другие флаги не включает.
    case_evidence_integrity_enabled: bool = False
    # Разрешает запуск backfill-задачи/CLI для существующих trace-данных.
    # По умолчанию выключено; запуск только ручной, каскадно другие флаги не включает.
    case_evidence_backfill_enabled: bool = False
    # Включает запись source_version/version metadata в trace-строки.
    # По умолчанию выключено; каскадно другие флаги не включает.
    case_evidence_versioning_enabled: bool = False

    # ── Legal verification / sources (этапы 2-4, выключено по умолчанию) ─
    legal_verification_enabled: bool = False
    legal_history_strict: bool = True
    legal_source_provider: str = "local"
    legal_source_snapshot_id: str = ""
    legal_garant_enabled: bool = False
    legal_remote_mcp_enabled: bool = False
    legal_ruslawod_enabled: bool = False
    legal_nli_enabled: bool = False
    cloud_budget_rub: float = 0.0

    # ── Проверка ссылок на судебную практику ────────────────────────────
    # Сверка идёт с локальным корпусом (JSONL практики), без модели и сети:
    # verification синхронна, а проверка не должна зависеть от Ollama/Qdrant.
    # Если файла нет или он пуст, проверка не выдаёт замечаний, но отчёт
    # явно сообщает, что ссылки на практику не проверялись.
    practice_check_enabled: bool = True
    practice_corpus_path: Path = (
        PROJECT_ROOT / "artifacts" / "corpus" / "practice-unverified" / "rag" / "practice.jsonl"
    )

    # ── Model-specific capability harnesses (Phase 1, default off) ──────
    # Harness runtime is additive: disabled means the current pipeline is
    # used unchanged. No profile is selected implicitly.
    model_harness_enabled: bool = False
    model_harness_profile: str = ""
    # Evolution is an offline-only subsystem; it must never run in user runtime.
    harness_capability_evolution_enabled: bool = False
    harness_require_provenance: bool = True
    harness_require_human_approval: bool = True
    harness_allow_cloud_developer: bool = False
    harness_allow_cloud_runtime: bool = False
    harness_trace_enabled: bool = True
    harness_strict_json: bool = True
    harness_max_semantic_retries: int = 1
    harness_default_timeout_sec: int = 120

    # ── Ограничения ресурсов (п.54) ─────────────────────────────────────
    max_upload_mb: int = 50
    # ── OCR сканированных документов ──────────────────────────────────
    # PDF без текстового слоя — это скан: pypdf возвращает пустой текст.
    # Распознавание локальное (Tesseract), без обращения к облаку (п.44).
    ocr_enabled: bool = True
    ocr_languages: str = "rus+eng"
    # Каталог с языками Tesseract. Пусто — каталог установки по умолчанию.
    # Нужен, когда русский язык положен рядом с проектом, а не в
    # Program Files (там требуются права администратора).
    ocr_tessdata_dir: str = ""
    ocr_dpi: int = 200
    # Опциональный локальный OCR: Tesseract остаётся значением по умолчанию,
    # OCRia включается только явно и только для локальных весов (п.44).
    ocr_backend: OCRBackendName = OCRBackendName.TESSERACT
    ocria_tables: bool = False
    ocria_dpi: int = 250
    ocria_models_dir: Path = PROJECT_ROOT / "runtime" / "ocria-nano"
    # Меньше этого числа символов считаем, что текстового слоя нет:
    # у настоящего текстового PDF на страницу приходится больше.
    ocr_min_chars: int = 200
    # Верхняя граница страниц: OCR на CPU дорог, а скан на 80 страниц
    # не должен превращать загрузку в получасовое ожидание.
    ocr_max_pages: int = 30
    embedding_batch_size: int = 16
    concurrency_limit: int = 2
    request_timeout_sec: int = 300

    # ── Хранилище ───────────────────────────────────────────────────────
    # Относительные пути разрешаются от корня репозитория, а не от текущего
    # каталога: иначе запуск из backend/ создавал бы data/ внутри backend/
    # (проверено 07.10.2026). В .env.example тоже стоят абсолютные пути —
    # см. _resolve_path.
    storage_dir: Path = PROJECT_ROOT / "data" / "cases"
    documents_dir: Path = PROJECT_ROOT / "data" / "cases" / "documents"
    demo_dir: Path = PROJECT_ROOT / "data" / "demo"
    laws_dir: Path = BACKEND_DIR / "data" / "laws"
    # Корпус норм (JSONL) — вторая, более полная база законодательства.
    # data/laws остаётся ручным набором часто цитируемых статей; корпус
    # дополняет его, не перекрывая проверенные записи. Записи корпуса
    # помечены «редакция требует проверки» и не считаются проверенными.
    laws_corpus_path: Path = (
        PROJECT_ROOT / "artifacts" / "corpus" / "official-unverified" / "rag" / "laws.jsonl"
    )
    # Реестр подтверждённых редакций норм (официальный источник + периоды
    # действия). Пустой/отсутствующий файл не меняет поведение: проверка
    # остаётся fail-closed.
    law_editions_registry_path: Path = (
        BACKEND_DIR / "data" / "law_editions" / "registry.json"
    )
    templates_dir: Path = PROJECT_ROOT / "data" / "templates"
    # Каталог веб-интерфейса. Интерфейс раздаётся тем же приложением, что и
    # API: отдельный сервер и отдельный порт означали бы лишнюю настройку
    # и проблемы с происхождением запросов (CORS) без выигрыша.
    frontend_dir: Path = PROJECT_ROOT / "frontend"

    # ── CORS (п.44: только локально) ───────────────────────────────────
    # Хранится строкой, а не list[str]: pydantic-settings разбирает сложные
    # типы ДО вызова field_validator, поэтому список из .env ("a,b") падает
    # с SettingsError. Разбор вынесен в свойство cors_origin_list ниже.
    cors_origins: str = "http://localhost:3000"

    # ── Прочее ──────────────────────────────────────────────────────────
    pii_anonymize_demo: bool = True
    eval_cases: int = 20
    eval_top_k: int = 5

    @field_validator(
        "storage_dir", "documents_dir", "demo_dir", "laws_dir", "laws_corpus_path",
        "law_editions_registry_path", "templates_dir",
        "runs_dir", "frontend_dir", "license_file", "ocria_models_dir",
        "audit_log_path",
        mode="after",
    )
    @classmethod
    def _resolve_paths(cls, value: Path) -> Path:
        """Разрешить относительный путь от корня репозитория.

        Без этого `STORAGE_DIR=./data/cases` из .env приводил к созданию
        data/ внутри backend/ — файлы оказывались не там, где их ищут,
        и пути в логах уезжали в корень диска.
        """
        return value if value.is_absolute() else (PROJECT_ROOT / value).resolve()

    @field_validator("embedding_cache_path", mode="before")
    @classmethod
    def _resolve_embedding_cache_path(cls, value: object) -> Path | None:
        """Путь к кэшу эмбеддингов: пустая строка/None = кэш выключен."""
        if value is None or value == "":
            return None
        path = Path(str(value))
        return path if path.is_absolute() else (PROJECT_ROOT / path).resolve()

    @field_validator("practice_corpus_path", mode="after")
    @classmethod
    def _resolve_practice_corpus_path(cls, value: Path) -> Path:
        """Относительный путь корпуса практики — от корня репозитория."""
        return value if value.is_absolute() else (PROJECT_ROOT / value).resolve()

    @field_validator("chunk_overlap")
    @classmethod
    def _overlap_less_than_chunk(cls, value: int, info: object) -> int:
        """Перекрытие обязано быть меньше размера чанка, иначе chunking зациклится."""
        data = getattr(info, "data", {}) or {}
        chunk_size = data.get("chunk_size")
        if chunk_size is not None and value >= chunk_size:
            raise ValueError(
                f"CHUNK_OVERLAP ({value}) должен быть меньше CHUNK_SIZE ({chunk_size})"
            )
        return value

    # ── Производные свойства ────────────────────────────────────────────
    @property
    def allowed_model_sections(self) -> set[str]:
        """Разделы, которые разрешено генерировать модели."""
        return {
            item.strip()
            for item in self.model_sections.split(",")
            if item.strip()
        }

    @property
    def is_real_mode(self) -> bool:
        """True, если включён настоящий ИИ, а не заглушка."""
        return self.llm_provider is not LLMProviderName.MOCK

    @property
    def originals_dir(self) -> Path:
        """Каталог оригиналов файлов дел.

        Выводится из storage_dir, а не задаётся отдельно: иначе данные
        и их оригиналы могли бы оказаться на разных дисках, и перенос
        дела стал бы двумя несогласованными операциями.
        """
        return Path(self.storage_dir) / "originals"

    @property
    def cors_origin_list(self) -> list[str]:
        """Разобранный список Origins.

        Только локальные адреса (п.44). Пустое значение означает «не разрешать
        ничего» — это безопаснее дефолта с внешним хостом.
        """
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    def ensure_dirs(self) -> None:
        """Создать каталоги данных. Вызывается при старте приложения.

        Каталог интерфейса не создаётся: он поставляется с репозиторием, и
        его отсутствие — это повреждённая поставка, а не состояние данных.
        """
        for path in (
            self.storage_dir,
            self.documents_dir,
            self.demo_dir,
            self.laws_dir,
            self.templates_dir,
            self.runs_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)
        self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)

    @property
    def frontend_available(self) -> bool:
        """Есть ли интерфейс.

        Приложение обязано работать и без него: бэкенд полезен сам по себе,
        а отсутствие файлов в frontend/ не должно выглядеть как поломка.
        """
        return (self.frontend_dir / "index.html").is_file()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Настройки приложения (с кэшем — читаются один раз)."""
    return Settings()
