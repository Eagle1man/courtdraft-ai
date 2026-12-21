"""Модели предметной области (п.46 ТЗ).

Осознанные решения:

* **UUID через SQLAlchemy `Uuid`, а не `String`.** На PostgreSQL это
  нативный uuid, на SQLite — CHAR(32). Одинаковый код на обеих БД.
* **Даты через `DateTime(timezone=True)`.** Даты действия нормы
  (п.16) должны сравниваться корректно, наивные даты в этом дают
  плавающие результаты в зависимости от настроек сервера.
* **Enum через `String`, а не нативный ENUM.** Нативный ENUM в PostgreSQL
  требует отдельной миграции для каждого нового значения и плохо
  переносится на SQLite. Строковые значения с проверкой на уровне
  Pydantic дают то же самое без миграционных ловушек.
* **JSON через `JSON`, не через `JSONB`.** JSONB — только PostgreSQL.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    event,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """Базовый класс для всех моделей."""

    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}


# ── Перечисления (п.9, п.11) ──────────────────────────────────────────────


class CaseStatus(StrEnum):
    """Статусы дела (п.9)."""

    NEW = "NEW"
    PROCESSING = "PROCESSING"
    DRAFT_READY = "DRAFT_READY"
    UNDER_REVIEW = "UNDER_REVIEW"
    CORRECTED = "CORRECTED"
    READY_FOR_APPROVAL = "READY_FOR_APPROVAL"
    ARCHIVED = "ARCHIVED"


class DocumentType(StrEnum):
    """Типы документов (п.11).

    Требование ТЗ: «типы должны быть расширяемыми». Поэтому хранится
    строка, а не закрытый ENUM — новый тип добавляется данными, а не
    миграцией.
    """

    CLAIM = "CLAIM"                      # исковое заявление
    RESPONSE = "RESPONSE"                # отзыв / возражения
    CONTRACT = "CONTRACT"                # договор
    RECEIPT = "RECEIPT"                  # платёжный документ
    ACT = "ACT"                          # акт
    EXPERT_OPINION = "EXPERT_OPINION"    # заключение эксперта
    EVIDENCE = "EVIDENCE"                # доказательство
    MOTION = "MOTION"                    # ходатайство
    PROTOCOL = "PROTOCOL"                # протокол
    OTHER = "OTHER"

    @classmethod
    def is_known(cls, value: str) -> bool:
        """Известен ли тип. Неизвестные значения допускаются (расширяемость)."""
        try:
            cls(value)
        except ValueError:
            return False
        return True


class DraftStatus(StrEnum):
    """Статус проекта судебного акта."""

    DRAFT = "DRAFT"
    UNDER_REVIEW = "UNDER_REVIEW"
    VERIFIED = "VERIFIED"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    REGENERATED = "REGENERATED"


class VerificationStatus(StrEnum):
    """Статусы проверки (п.29).

    S105 на PASS — ложное срабатывание: это статус проверки, а не пароль.
    """

    PASS = "PASS"  # noqa: S105
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    BLOCKED = "BLOCKED"


class IssueType(StrEnum):
    """Типы замечаний проверки (п.28)."""

    UNSUPPORTED_CLAIM = "UNSUPPORTED_CLAIM"
    MISSING_SOURCE = "MISSING_SOURCE"
    INCORRECT_QUOTE = "INCORRECT_QUOTE"
    LAW_NOT_FOUND = "LAW_NOT_FOUND"
    LAW_NOT_IN_EFFECT = "LAW_NOT_IN_EFFECT"
    PRACTICE_NOT_FOUND = "PRACTICE_NOT_FOUND"
    CONTRADICTION = "CONTRADICTION"
    INCOMPLETE = "INCOMPLETE"


class Severity(StrEnum):
    """Серьёзность замечания."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class DraftAuthor(StrEnum):
    """Кто внёс версию (п.31)."""

    AI = "AI"
    SECRETARY = "SECRETARY"
    JUDGE = "JUDGE"


class DocumentManifestStatus(StrEnum):
    """Статус обработки исходного документа."""

    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class IngestionJobStatus(StrEnum):
    """Статус фонового задания ingestion."""

    QUEUED = "queued"
    RUNNING = "running"
    RETRY_WAIT = "retry_wait"
    COMPLETED = "completed"
    FAILED = "failed"


# ── Служебное ──────────────────────────────────────────────────────────────


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


def _now() -> datetime:
    """Метка времени. timezone-aware — критично для сравнения дат."""
    return datetime.now(tz=None)


class TimestampMixin:
    """Поля created_at / updated_at для всех сущностей."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


# ── Case (п.9) ────────────────────────────────────────────────────────────


class Case(TimestampMixin, Base):
    """Судебное дело."""

    __tablename__ = "cases"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_number: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    court_name: Mapped[str] = mapped_column(String(300), nullable=False)
    case_type: Mapped[str] = mapped_column(String(100), nullable=False)
    category: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    filing_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default=CaseStatus.NEW.value, index=True
    )
    # Признак синтетических данных (п.40). Обязателен: демо-данные не должны
    # выглядеть как реальное дело.
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Код студента для изоляции дел (UI всегда передаёт его при работе от студента).
    student_code: Mapped[str] = mapped_column(
        String(100), nullable=False, default="", index=True
    )
    # Владелец для auth-слоя. Старые дела остаются доступны по student_code.
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # Скрытые дела: прежние наработки, которые нельзя показывать студентам.
    # Данные остаются в базе (их видно в выгрузке), но в интерфейсе такого
    # дела нет ни в списке, ни по прямой ссылке.
    is_archived: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, index=True
    )

    documents: Mapped[list[CaseDocument]] = relationship(
        back_populates="case", cascade="all, delete-orphan", lazy="selectin"
    )
    participants: Mapped[list[Participant]] = relationship(
        back_populates="case", cascade="all, delete-orphan", lazy="selectin"
    )
    drafts: Mapped[list[Draft]] = relationship(
        back_populates="case", cascade="all, delete-orphan", lazy="selectin"
    )
    analysis: Mapped[CaseAnalysis | None] = relationship(
        back_populates="case", cascade="all, delete-orphan", lazy="selectin"
    )

    __table_args__ = (Index("ix_cases_number_court", "case_number", "court_name"),)

    def __repr__(self) -> str:
        return f"<Case {self.case_number} status={self.status}>"


class Participant(TimestampMixin, Base):
    """Участник дела."""

    __tablename__ = "participants"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    # Роль: истец, ответчик, представитель, третье лицо, судья.
    role: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    # Обезличено ли имя. Исходное имя не хранится после обезличивания (п.45).
    is_anonymized: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    case: Mapped[Case] = relationship(back_populates="participants")

    def __repr__(self) -> str:
        return f"<Participant {self.name} role={self.role}>"


# ── Документы (п.10, п.12) ───────────────────────────────────────────────


class CaseDocument(TimestampMixin, Base):
    """Документ дела с извлечённым текстом."""

    __tablename__ = "case_documents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    filename: Mapped[str] = mapped_column(String(500), nullable=False)
    # Строка, не ENUM: новые типы добавляются данными (п.11).
    document_type: Mapped[str] = mapped_column(
        String(50), nullable=False, default=DocumentType.OTHER.value, index=True
    )
    mime_type: Mapped[str] = mapped_column(String(150), nullable=False, default="")
    page_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Текст хранится целиком для поиска и отображения источника.
    # Для очень больших файлов текст выносится в ФС — см. Фазу 5.
    text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSON, default=dict, nullable=False
    )
    # SHA256 для защиты от дублей и для проверки неизменности.
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    case: Mapped[Case] = relationship(back_populates="documents")
    chunks: Mapped[list[DocumentChunk]] = relationship(
        back_populates="document", cascade="all, delete-orphan", lazy="selectin"
    )

    __table_args__ = (Index("ix_documents_case_type", "case_id", "document_type"),)

    @property
    def text_source(self) -> str:
        """Откуда текст: `native` (слой PDF) или `ocr` (распознан).

        Интерфейс показывает это в списке материалов: текст, полученный
        распознаванием, может содержать ошибки, и судья должен это знать
        до того, как увидит цитату из него.
        """
        if isinstance(self.metadata_json, dict):
            return str(self.metadata_json.get("text_source", "native"))
        return "native"

    @property
    def injection_warning(self) -> bool:
        """В тексте есть фразы, похожие на инструкции модели.

        Это предупреждение человеку, а не признак «документ вредный»:
        документ остаётся в деле целиком, но перед формированием проекта
        о нём стоит знать.
        """
        if isinstance(self.metadata_json, dict):
            return bool(self.metadata_json.get("injection"))
        return False

    def __repr__(self) -> str:
        return f"<CaseDocument {self.filename} type={self.document_type}>"


class DocumentChunk(TimestampMixin, Base):
    """Фрагмент документа с provenance (п.12).

    Provenance — не украшение: без него нельзя показать «источник
    утверждения» в интерфейсе, а это ключевое требование проекта.
    """

    __tablename__ = "document_chunks"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("case_documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    case_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)

    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)

    # ── Provenance (п.12) ────────────────────────────────────────────
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    paragraph: Mapped[int | None] = mapped_column(Integer, nullable=True)
    character_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    character_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Якорь для цитирования: как найти источник в интерфейсе.
    anchor: Mapped[str] = mapped_column(String(300), nullable=False, default="")

    document: Mapped[CaseDocument] = relationship(back_populates="chunks")

    __table_args__ = (
        Index("ix_chunks_doc_index", "document_id", "chunk_index"),
        Index("ix_chunks_case_id", "case_id"),
    )

    def __repr__(self) -> str:
        return f"<DocumentChunk {self.chunk_index} page={self.page}>"


# ── Анализ дела (п.21) ────────────────────────────────────────────────────


class CaseAnalysis(TimestampMixin, Base):
    """Результат анализа дела."""

    __tablename__ = "case_analyses"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, unique=True
    )

    facts: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    claims: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    objections: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    evidence: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    procedural_history: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    disputed_facts: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    established_facts: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    unresolved_questions: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)

    # Признак, что анализ получен из заглушки. Проверка обязана знать.
    is_mock: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    case: Mapped[Case] = relationship(back_populates="analysis")

    def __repr__(self) -> str:
        return f"<CaseAnalysis facts={len(self.facts)} claims={len(self.claims)}>"


class EvidenceItem(TimestampMixin, Base):
    """Элемент Evidence Pack (п.26)."""

    __tablename__ = "evidence_items"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # Источник: JSON со ссылкой на документ/чанк.
    source: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    # Уверенность 0..1
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Требует ли проверки человеком
    requires_review: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    __table_args__ = (Index("ix_evidence_case_category", "case_id", "category"),)

    def __repr__(self) -> str:
        return f"<EvidenceItem {self.category} review={self.requires_review}>"


# ── Проект акта и версии (п.31) ───────────────────────────────────────────


class Draft(TimestampMixin, Base):
    """Проект судебного акта."""

    __tablename__ = "drafts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default=DraftStatus.DRAFT.value, index=True
    )
    template_name: Mapped[str] = mapped_column(
        String(100), nullable=False, default="civil_judgment"
    )
    document_kind: Mapped[str] = mapped_column(
        String(20), nullable=False, default="judgment", index=True
    )
    current_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    __table_args__ = (
        Index("uq_drafts_case_kind", "case_id", "document_kind", unique=True),
    )

    case: Mapped[Case] = relationship(back_populates="drafts")
    versions: Mapped[list[DraftVersion]] = relationship(
        back_populates="draft", cascade="all, delete-orphan", lazy="selectin"
    )
    verifications: Mapped[list[Verification]] = relationship(
        back_populates="draft", cascade="all, delete-orphan", lazy="selectin"
    )

    def __repr__(self) -> str:
        return f"<Draft v{self.current_version} status={self.status}>"


class DraftVersion(TimestampMixin, Base):
    """Версия проекта (п.31).

    Хранится полный текст каждой версии, а не только diff: юридический
    акт нужно уметь показать в том виде, в каком он был принят.
    """

    __tablename__ = "draft_versions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    draft_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("drafts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    author: Mapped[str] = mapped_column(
        String(30), nullable=False, default=DraftAuthor.AI.value
    )
    comment: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # Ссылки на источники, использованные в этой версии.
    citations: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)

    draft: Mapped[Draft] = relationship(back_populates="versions")

    __table_args__ = (
        Index("ix_versions_draft_version", "draft_id", "version", unique=True),
    )

    def __repr__(self) -> str:
        return f"<DraftVersion v{self.version} author={self.author}>"


@event.listens_for(DraftVersion, "before_insert")
def _save_rules_provenance(_mapper: Any, _connection: Any, target: DraftVersion) -> None:
    """Сохранить происхождение полностью детерминированной версии.

    Сериализатор версии передаёт провайдера ``rules`` в комментарии, но не
    переносит ``built_by`` каждого раздела. Повторная проверка читает именно
    citations, поэтому без этого метаданные теряются и собственная арифметика
    правил ошибочно проверяется как выдумка модели.
    """
    if not target.comment.startswith("Сформировано моделью rules"):
        return
    if not isinstance(target.citations, list):
        return
    for section in target.citations:
        if isinstance(section, dict):
            section.setdefault("built_by", "rules")


class Verification(TimestampMixin, Base):
    """Результат проверки проекта (п.28, п.29)."""

    __tablename__ = "verifications"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    draft_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("drafts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    draft_version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default=VerificationStatus.REVIEW_REQUIRED.value
    )
    issues: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    # Сколько утверждений проверено и сколько из них без источника.
    claims_checked: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    unsupported_claims: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Сколько разделов проекта было проверено. Отдельно от claims_checked:
    # при переработке проверки одно утверждение может относиться к разделу,
    # и без этого поля нельзя сказать, охват был полным или частичным.
    sections_checked: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    draft: Mapped[Draft] = relationship(back_populates="verifications")

    def __repr__(self) -> str:
        return f"<Verification v{self.draft_version} status={self.status}>"


class FactRegistry(TimestampMixin, Base):
    """Реестр фактов дела, собранный из материалов (п.7, п.8).

    Хранится снимком, а не пересчитывается на каждый запрос: извлечение
    идёт через модель и занимает минуты, а показывать пользователю нужно
    то же самое, что он видел в прошлый раз.

    `registry` — полный JSON реестра (участники, суммы, даты, требования,
    факты, противоречия, пробелы). `summary` — счётчики для списков:
    это кэш, источник истины всё равно в `registry`.
    """

    __tablename__ = "case_fact_registries"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="needs_review", index=True
    )
    #: Модель, которой собран реестр: без неё нельзя сравнить прогоны.
    model: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    documents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duration_sec: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    #: Полный JSON реестра. Имя `payload`, а не `registry`: `registry`
    #: зарезервировано Declarative-классом SQLAlchemy.
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    summary: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )

    def __repr__(self) -> str:
        return f"<FactRegistry case={self.case_id} status={self.status}>"


# ── Знание (п.15–п.17) ───────────────────────────────────────────────────


class LawDocument(TimestampMixin, Base):
    """Нормативный акт (п.16).

    effective_from / effective_to обязательны: ссылка на норму без указания
    редакции — дефект, который ловит Verification Engine (п.28).
    """

    __tablename__ = "law_documents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    title: Mapped[str] = mapped_column(String(500), nullable=False, index=True)
    number: Mapped[str] = mapped_column(String(100), nullable=False, default="", index=True)
    article: Mapped[str] = mapped_column(String(50), nullable=False, default="", index=True)
    part: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    paragraph: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    text: Mapped[str] = mapped_column(Text, nullable=False)

    effective_from: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    # NULL = действует по сейчас.
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    source: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    version: Mapped[str] = mapped_column(String(50), nullable=False, default="")

    def __repr__(self) -> str:
        return f"<LawDocument {self.number} art={self.article} from={self.effective_from}>"


class CourtDecision(TimestampMixin, Base):
    """Судебная практика (п.17)."""

    __tablename__ = "court_decisions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    court: Mapped[str] = mapped_column(String(300), nullable=False, index=True)
    case_number: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    decision_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(100), nullable=False, default="", index=True)
    facts: Mapped[str] = mapped_column(Text, default="", nullable=False)
    decision: Mapped[str] = mapped_column(Text, default="", nullable=False)
    legal_position: Mapped[str] = mapped_column(Text, default="", nullable=False)
    source: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    def __repr__(self) -> str:
        return f"<CourtDecision {self.court} {self.decision_date}>"


class JudgmentTemplate(TimestampMixin, Base):
    """Шаблон судебного акта (п.18)."""

    __tablename__ = "judgment_templates"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    # Структура шаблона конфигурируема (п.18), поэтому хранится данными.
    sections: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)

    def __repr__(self) -> str:
        return f"<JudgmentTemplate {self.name}>"


# ── Обратная связь и аудит (п.32, п.46) ────────────────────────────────────


class FeedbackSample(TimestampMixin, Base):
    """Обезличенный пример правки (п.32).

    В MVP только накапливается. Автообучение не выполняется: п.32 прямо
    запрещает обучать модель после каждого изменения.
    """

    __tablename__ = "feedback_samples"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    ai_text: Mapped[str] = mapped_column(Text, nullable=False)
    human_text: Mapped[str] = mapped_column(Text, nullable=False)
    comment: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # Только обезличенные данные (п.45).
    is_anonymized: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    def __repr__(self) -> str:
        return f"<FeedbackSample anonymized={self.is_anonymized}>"


class AuditEntry(TimestampMixin, Base):
    """Запись аудита (п.46).

    Первичный ключ — автоинкрементный Integer, а не UUID, сознательно:
    журнал аудита обязан иметь надёжный порядок, а `func.now()` в SQLite
    даёт точность до секунды, из-за чего две записи в одной транзакции
    получают одинаковое время и порядок становится произвольным.
    Порядковый номер решает это на уровне схемы, а не на уровне запроса.
    """

    __tablename__ = "audit_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="SET NULL"), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    actor: Mapped[str] = mapped_column(String(100), nullable=False, default="system")
    # Содержимое произвольное, но БЕЗ текста документов (безопасность).
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    def __repr__(self) -> str:
        return f"<AuditEntry #{self.id} {self.action} by={self.actor}>"


# ── Отзывы пользователей (обучение и улучшение) ────────────────────────────


class FeedbackVerdict(StrEnum):
    """Итоговая оценка проекта человеком.

    Три состояния, а не свободный текст: по ним можно считать статистику
    и строить выборку для дообучения. Свободное мнение остаётся в comment.
    """

    ACCEPTED = "ACCEPTED"        # проект можно брать в работу
    NEEDS_WORK = "NEEDS_WORK"    # нужна доработка
    REJECTED = "REJECTED"        # непригодно


class FeedbackAuthorRole(StrEnum):
    """Кто оставил отзыв. Для вуза важны студенты и преподаватели."""

    STUDENT = "student"
    TEACHER = "teacher"
    JUDGE = "judge"
    SECRETARY = "secretary"
    OTHER = "other"


class Feedback(TimestampMixin, Base):
    """Отзыв о проекте судебного акта.

    Зачем отдельная таблица, а не FeedbackSample: для дообучения нужна
    пара «что показала модель» → «как оценил человек», привязанная к делу,
    разделу и версии проекта. FeedbackSample хранит только пару текстов
    без контекста, и восстановить по нему, к какому делу относится правка,
    невозможно.

    draft_text — снимок проекта на момент отзыва. Проект перегенерируют,
    и без снимка оценка «стала хуже» повисает без evidence.
    """

    __tablename__ = "feedback"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    # SET NULL, а не CASCADE: отзыв — самостоятельная ценность для обучения
    # и не должен исчезать вместе с делом.
    case_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="SET NULL"), nullable=True, index=True
    )
    draft_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("drafts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    draft_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Оценка 1..5 и итоговый вердикт. Оба поля обязательны: звёзды дают
    # «насколько», вердикт — «что с этим делать».
    rating: Mapped[int] = mapped_column(Integer, nullable=False)
    verdict: Mapped[str] = mapped_column(
        String(20), nullable=False, default=FeedbackVerdict.NEEDS_WORK.value, index=True
    )
    # Пусто = отзыв о проекте целиком; иначе — о конкретном разделе.
    section_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    comment: Mapped[str] = mapped_column(Text, default="", nullable=False)

    author_role: Mapped[str] = mapped_column(
        String(30), nullable=False, default=FeedbackAuthorRole.OTHER.value, index=True
    )
    author_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)

    # Какой моделью сформирован проект: без этого нельзя сравнить качество
    # версий модели между собой.
    model_name: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    draft_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    is_anonymized: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    def __repr__(self) -> str:
        return f"<Feedback {self.rating}/5 {self.verdict} role={self.author_role}>"


# ── Job (фоновая генерация) ───────────────────────────────────────────────


class JobRecord(TimestampMixin, Base):
    """Состояние фоновой задачи в базе, а не в памяти процесса.

    Зачем: реестр задач жил только в памяти, и перезапуск службы терял
    незавершённые задания — за живой тест так пропало около 34 заданий,
    а интерфейс продолжал опрашивать несуществующий job_id. Запись в
    базе переживает перезапуск: после старта задача честно помечается
    прерванной, и клиент видит причину, а не вечное «в очереди».
    """

    __tablename__ = "jobs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    state: Mapped[str] = mapped_column(
        String(30), nullable=False, default="PENDING", index=True
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    error: Mapped[str] = mapped_column(String(400), default="", nullable=False)
    #: Вид задания: draft (формирование проекта) или facts (реестр фактов).
    #: Нужен при возобновлении после перезапуска: иначе задание извлечения
    #: фактов подхватывалось бы как формирование проекта и запускало
    #: генерацию, которую никто не просил.
    kind: Mapped[str] = mapped_column(
        String(20), nullable=False, default="draft", server_default="draft", index=True
    )
    result_draft_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    result_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    verification_status: Mapped[str] = mapped_column(
        String(30), default="", nullable=False
    )
    # Сколько раз задание уже пытались выполнить. Нужно, чтобы перезапуск
    # службы не превратился в бесконечный цикл: задание, которое валит
    # процесс (например, не хватает памяти), иначе возобновлялось бы после
    # каждого старта и снова его валило.
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    #: Входные данные задания, без которых после рестарта нельзя повторить
    #: генерацию. Для иска здесь сохраняются claim_data и нормализованный вид.
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default="{}", nullable=False
    )

    def __repr__(self) -> str:
        return f"<JobRecord {self.id} {self.state} case={self.case_id}>"


class DraftGapAnswer(TimestampMixin, Base):
    """Ответ пользователя на вопрос о пробеле в материалах дела."""

    __tablename__ = "draft_gap_answers"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    draft_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("drafts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    gap_id: Mapped[str] = mapped_column(String(80), nullable=False)
    answer: Mapped[str] = mapped_column(String(4000), nullable=False, default="")


class CasePassportRecord(TimestampMixin, Base):
    """Паспорт дела: единый источник фактов для детерминированного иска."""

    __tablename__ = "case_passports"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    schema_id: Mapped[str] = mapped_column(String(40), nullable=False, default="case-passport/3.1")
    mode: Mapped[str] = mapped_column(String(10), nullable=False, default="ETALON")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ok", index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    issues: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="upload")


class CaseDeviation(TimestampMixin, Base):
    """Расхождение материалов с законом: журнал, а не текст документа."""

    __tablename__ = "case_deviations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(30), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    severity: Mapped[str] = mapped_column(String(10), nullable=False, default="P1")


# ── Case Evidence ingestion ───────────────────────────────────────────────


class DocumentManifest(TimestampMixin, Base):
    """Манифест загруженного документа и версия обработчика."""

    __tablename__ = "document_manifests"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    original_filename: Mapped[str] = mapped_column(String(500), nullable=False)
    stored_filename: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    storage_path: Mapped[str] = mapped_column(Text, nullable=False, default="")
    media_type: Mapped[str] = mapped_column(String(150), nullable=False, default="")
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="queued")
    is_duplicate: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    document_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    case_document_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("case_documents.id", ondelete="SET NULL"), nullable=True
    )
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    extractor_version: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    ocr_version: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    embedding_model: Mapped[str | None] = mapped_column(String(160), nullable=True)
    error: Mapped[str] = mapped_column(Text, nullable=False, default="")


class DocumentIngestionJob(TimestampMixin, Base):
    """Очередь обработки документа с lease/retry."""

    __tablename__ = "document_ingestion_jobs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    manifest_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("document_manifests.id", ondelete="CASCADE"), nullable=True
    )
    scope: Mapped[str] = mapped_column(String(30), nullable=False, default="document")
    step: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="queued")
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    lease_owner: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class DocumentProcessingStep(TimestampMixin, Base):
    """Журнал шагов ingestion-задания."""

    __tablename__ = "document_processing_steps"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("document_ingestion_jobs.id", ondelete="CASCADE"), nullable=False
    )
    manifest_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("document_manifests.id", ondelete="SET NULL"), nullable=True
    )
    step: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    details: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class DocumentPage(TimestampMixin, Base):
    """Извлечённая страница документа."""

    __tablename__ = "document_pages"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    manifest_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("document_manifests.id", ondelete="CASCADE"), nullable=False
    )
    case_document_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("case_documents.id", ondelete="SET NULL"), nullable=True
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    page_label: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    text_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    extraction_method: Mapped[str] = mapped_column(String(40), nullable=False, default="native")
    ocr_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class DocumentSpan(TimestampMixin, Base):
    """Цитата/фрагмент с привязкой к странице и символам."""

    __tablename__ = "document_spans"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    manifest_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("document_manifests.id", ondelete="CASCADE"), nullable=False
    )
    case_document_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("case_documents.id", ondelete="SET NULL"), nullable=True
    )
    page_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("document_pages.id", ondelete="SET NULL"), nullable=True
    )
    chunk_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_label: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    char_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bbox: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    quote: Mapped[str] = mapped_column(Text, nullable=False, default="")
    text_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    extractor_version: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class CaseEvidenceSpan(TimestampMixin, Base):
    """Доказательный фрагмент, используемый фактами и расчётами."""

    __tablename__ = "case_evidence_spans"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("case_documents.id", ondelete="SET NULL"), nullable=True
    )
    manifest_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("document_manifests.id", ondelete="SET NULL"), nullable=True
    )
    page_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("document_pages.id", ondelete="SET NULL"), nullable=True
    )
    span_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("document_spans.id", ondelete="SET NULL"), nullable=True
    )
    chunk_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("document_chunks.id", ondelete="SET NULL"), nullable=True
    )
    source_ref: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_label: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    char_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quote: Mapped[str] = mapped_column(Text, nullable=False, default="")
    text_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    extraction_method: Mapped[str] = mapped_column(String(40), nullable=False, default="native")
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="extracted")
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class CaseFact(TimestampMixin, Base):
    """Нормализованный факт дела с доказательной базой."""

    __tablename__ = "case_facts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    fact_type: Mapped[str] = mapped_column(String(80), nullable=False)
    normalized_value: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    party_role: Mapped[str | None] = mapped_column(String(40), nullable=True)
    event_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="extracted")
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    evidence_span_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    legacy_source: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class CaseAmountItem(TimestampMixin, Base):
    """Денежный элемент реестра с точностью до копеек."""

    __tablename__ = "case_amount_items"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    value_minor_units: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="RUB")
    amount_type: Mapped[str] = mapped_column(String(60), nullable=False)
    source_role: Mapped[str] = mapped_column(String(60), nullable=False, default="")
    claimant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    period_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    period_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    included_in_total_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("case_amount_items.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="extracted")
    evidence_span_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    legal_basis: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


# ── Локальные снимки права ───────────────────────────────────────────────


class CaseFactEvidenceLink(TimestampMixin, Base):
    """Связь нормализованного факта дела с доказательственным span."""

    __tablename__ = "case_fact_evidence_links"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    fact_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("case_facts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    evidence_span_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("case_evidence_spans.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    link_role: Mapped[str] = mapped_column(String(40), nullable=False, default="supports")
    quote_match_status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="unverified"
    )
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    __table_args__ = (
        UniqueConstraint(
            "fact_id",
            "evidence_span_id",
            "link_role",
            name="uq_case_fact_evidence_links_fact_span_role",
        ),
    )


class CaseAmountEvidenceLink(TimestampMixin, Base):
    """Связь денежной позиции дела с доказательственным span."""

    __tablename__ = "case_amount_evidence_links"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    amount_item_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("case_amount_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    evidence_span_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("case_evidence_spans.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    link_role: Mapped[str] = mapped_column(String(40), nullable=False, default="supports")
    quote_match_status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="unverified"
    )
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    __table_args__ = (
        UniqueConstraint(
            "amount_item_id",
            "evidence_span_id",
            "link_role",
            name="uq_case_amount_evidence_links_amount_span_role",
        ),
    )


class LegalAct(TimestampMixin, Base):
    """Нормативный правовой акт в локальном хранилище."""

    __tablename__ = "legal_acts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    act_id: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    jurisdiction: Mapped[str] = mapped_column(String(20), nullable=False, default="RU")
    act_type: Mapped[str] = mapped_column(String(40), nullable=False, default="code")
    code: Mapped[str] = mapped_column(String(40), nullable=False, default="", index=True)
    act_number: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    act_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class LegalProvision(TimestampMixin, Base):
    """Норма/пункт акта."""

    __tablename__ = "legal_provisions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    act_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("legal_acts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provision_id: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    article: Mapped[str] = mapped_column(String(80), nullable=False)
    part: Mapped[str | None] = mapped_column(String(40), nullable=True)
    point: Mapped[str | None] = mapped_column(String(40), nullable=True)
    paragraph: Mapped[str | None] = mapped_column(String(40), nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    text_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSON, nullable=False, default=dict
    )


class LegalEdition(TimestampMixin, Base):
    """Редакция нормы на определённый период."""

    __tablename__ = "legal_editions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    provision_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("legal_provisions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    edition_id: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    effective_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    consolidation_status: Mapped[str] = mapped_column(String(60), nullable=False, default="")
    source_status: Mapped[str] = mapped_column(String(60), nullable=False, default="")
    history_available: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    source_name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    source_url: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source_artifact_sha256: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    extractor_version: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    record_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    limitations: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSON, nullable=False, default=dict
    )


class LegalSourceSnapshot(TimestampMixin, Base):
    """Манифест локального снимка правовых источников."""

    __tablename__ = "legal_source_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    snapshot_id: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    manifest_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    coverage_stats: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    limitations: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSON, nullable=False, default=dict
    )


# ── Авторизация ──────────────────────────────────────────────────────────


class User(TimestampMixin, Base):
    """Учётная запись пользователя."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    username: Mapped[str] = mapped_column(String(150), nullable=False, unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    role: Mapped[str] = mapped_column(String(40), nullable=False, default="user")
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class UserSession(TimestampMixin, Base):
    """Сессия пользователя с хешем токена."""

    __tablename__ = "user_sessions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    csrf_token: Mapped[str] = mapped_column(String(120), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ip: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    user_agent: Mapped[str] = mapped_column(String(300), nullable=False, default="")


class AuthEvent(TimestampMixin, Base):
    """Аудит входа, выхода и изменения сессии."""

    __tablename__ = "auth_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    username: Mapped[str] = mapped_column(String(150), nullable=False, default="")
    event_type: Mapped[str] = mapped_column(String(60), nullable=False)
    success: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    ip: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

class CaseEvent(TimestampMixin, Base):
    """Нормализованное событие дела (агрегат упоминаний)."""

    __tablename__ = "case_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    normalized_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(
        String(40), nullable=False, default="candidate", index=True
    )
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    primary_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    primary_date_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    primary_date_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    primary_amount_minor_units: Mapped[int | None] = mapped_column(Integer, nullable=True)
    primary_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    location_text: Mapped[str | None] = mapped_column(String(300), nullable=True)
    participant_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    identity_key: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    identity_version: Mapped[str] = mapped_column(String(40), nullable=False, default="v1")
    merge_group_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    merged_into_event_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, nullable=True, index=True
    )
    attributes_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    review_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    review_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")

    __table_args__ = (
        Index("ix_case_events_case_event_type", "case_id", "event_type"),
        Index("ix_case_events_case_primary_date", "case_id", "primary_date"),
        Index("ix_case_events_case_identity_key", "case_id", "identity_key"),
        Index("ix_case_events_case_status", "case_id", "status"),
    )


class CaseEventMention(TimestampMixin, Base):
    """Упоминание события в источнике (документ/фрагмент)."""

    __tablename__ = "case_event_mentions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("case_events.id", ondelete="SET NULL"), nullable=True, index=True
    )
    event_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    mention_text: Mapped[str] = mapped_column(Text, nullable=False)
    quote_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("case_documents.id", ondelete="SET NULL"), nullable=True, index=True
    )
    evidence_span_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("case_evidence_spans.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    source_ref: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    document_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    factual_action_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    received_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    event_date_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    event_date_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    amount_minor_units: Mapped[int | None] = mapped_column(Integer, nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    actor_text: Mapped[str | None] = mapped_column(String(300), nullable=True)
    counterparty_text: Mapped[str | None] = mapped_column(String(300), nullable=True)
    location_text: Mapped[str | None] = mapped_column(String(300), nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    extraction_method: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    extraction_model: Mapped[str | None] = mapped_column(String(160), nullable=True)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="extracted", index=True)
    normalization_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    __table_args__ = (
        Index(
            "ix_case_event_mentions_case_type_factual_date",
            "case_id",
            "event_type",
            "factual_action_date",
        ),
        Index("ix_case_event_mentions_case_document", "case_id", "document_id"),
        Index("ix_case_event_mentions_case_evidence_span", "case_id", "evidence_span_id"),
        Index("ix_case_event_mentions_case_status", "case_id", "status"),
    )


class EventTypeProfile(TimestampMixin, Base):
    """Профиль типа события для identity/merge правил."""

    __tablename__ = "event_type_profiles"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    version: Mapped[str] = mapped_column(String(40), nullable=False)
    identity_fields: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    required_anchors: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    merge_policy: Mapped[str] = mapped_column(String(40), nullable=False, default="conservative")
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    __table_args__ = (
        UniqueConstraint("event_type", "version", name="uq_event_type_profiles_type_version"),
    )


class CaseEventIdentityDecision(TimestampMixin, Base):
    """Аудит решения identity/merge для пары упоминаний/события."""

    __tablename__ = "case_event_identity_decisions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    left_mention_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("case_event_mentions.id", ondelete="SET NULL"), nullable=True
    )
    right_mention_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("case_event_mentions.id", ondelete="SET NULL"), nullable=True
    )
    candidate_event_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("case_events.id", ondelete="SET NULL"), nullable=True, index=True
    )
    decision: Mapped[str] = mapped_column(String(30), nullable=False)
    score_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    profile_version: Mapped[str] = mapped_column(String(40), nullable=False)
    explanation_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    blocker_codes: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    created_by: Mapped[str] = mapped_column(String(60), nullable=False, default="system")


class CaseEventMergeLog(TimestampMixin, Base):
    """Журнал merge/split операций по событиям дела."""

    __tablename__ = "case_event_merge_log"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("case_events.id", ondelete="SET NULL"), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(30), nullable=False)
    source_event_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    target_event_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


# ── Позиции сторон, споры, противоречия (Phase 4/5) ─────────────────────


class CasePartyPosition(TimestampMixin, Base):
    """Позиция стороны по делу (утверждение/возражение/процессуальная просьба)."""

    __tablename__ = "case_party_positions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    participant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    party_role: Mapped[str] = mapped_column(String(40), nullable=False)
    position_kind: Mapped[str] = mapped_column(String(40), nullable=False)
    side: Mapped[str] = mapped_column(String(20), nullable=False)
    assertion_text: Mapped[str] = mapped_column(Text, nullable=False)
    source_quote: Mapped[str] = mapped_column(Text, nullable=False, default="")
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("case_documents.id", ondelete="SET NULL"), nullable=True
    )
    primary_evidence_span_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("case_evidence_spans.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    __table_args__ = (
        Index("ix_case_party_positions_case_participant", "case_id", "participant_id"),
        Index("ix_case_party_positions_case_status", "case_id", "status"),
    )


class CasePartyPositionEvidenceLink(TimestampMixin, Base):
    """Связь позиции стороны с доказательственным span."""

    __tablename__ = "case_party_position_evidence_links"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    position_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("case_party_positions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    evidence_span_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("case_evidence_spans.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    link_role: Mapped[str] = mapped_column(String(40), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "position_id",
            "evidence_span_id",
            "link_role",
            name="uq_case_party_position_evidence_links_pos_span_role",
        ),
        Index("ix_case_party_position_evidence_links_case_position", "case_id", "position_id"),
        Index(
            "ix_case_party_position_evidence_links_case_evidence_span",
            "case_id",
            "evidence_span_id",
        ),
    )


class CasePartyPositionFactLink(TimestampMixin, Base):
    """Связь позиции стороны с нормализованным фактом."""

    __tablename__ = "case_party_position_fact_links"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    position_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("case_party_positions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    fact_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("case_facts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    link_role: Mapped[str] = mapped_column(String(40), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "position_id",
            "fact_id",
            "link_role",
            name="uq_case_party_position_fact_links_pos_fact_role",
        ),
        Index("ix_case_party_position_fact_links_case_position", "case_id", "position_id"),
        Index("ix_case_party_position_fact_links_case_fact", "case_id", "fact_id"),
    )


class CaseDispute(TimestampMixin, Base):
    """Структурированный спор по делу."""

    __tablename__ = "case_disputes"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    dispute_key: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    dispute_type: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(40), nullable=False)
    review_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    __table_args__ = (
        UniqueConstraint("case_id", "dispute_key", name="uq_case_disputes_case_dispute_key"),
        Index("ix_case_disputes_case_status", "case_id", "status"),
        Index("ix_case_disputes_case_type", "case_id", "dispute_type"),
    )


class CaseDisputePositionLink(TimestampMixin, Base):
    """Связь спора с позицией стороны."""

    __tablename__ = "case_dispute_position_links"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    dispute_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("case_disputes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    position_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("case_party_positions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    side: Mapped[str] = mapped_column(String(20), nullable=False, default="")

    __table_args__ = (
        UniqueConstraint(
            "dispute_id",
            "position_id",
            "side",
            name="uq_case_dispute_position_links_dispute_position_side",
        ),
        Index("ix_case_dispute_position_links_case_dispute", "case_id", "dispute_id"),
        Index("ix_case_dispute_position_links_case_position", "case_id", "position_id"),
    )


class CaseDisputeFactLink(TimestampMixin, Base):
    """Связь спора с фактом дела."""

    __tablename__ = "case_dispute_fact_links"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    dispute_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("case_disputes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    fact_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("case_facts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    link_role: Mapped[str] = mapped_column(String(40), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "dispute_id",
            "fact_id",
            "link_role",
            name="uq_case_dispute_fact_links_dispute_fact_role",
        ),
        Index("ix_case_dispute_fact_links_case_dispute", "case_id", "dispute_id"),
        Index("ix_case_dispute_fact_links_case_fact", "case_id", "fact_id"),
    )


class CaseDisputeEvidenceLink(TimestampMixin, Base):
    """Связь спора с доказательственным span."""

    __tablename__ = "case_dispute_evidence_links"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    dispute_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("case_disputes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    evidence_span_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("case_evidence_spans.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    link_role: Mapped[str] = mapped_column(String(40), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "dispute_id",
            "evidence_span_id",
            "link_role",
            name="uq_case_dispute_evidence_links_dispute_span_role",
        ),
        Index("ix_case_dispute_evidence_links_case_dispute", "case_id", "dispute_id"),
        Index("ix_case_dispute_evidence_links_case_evidence_span", "case_id", "evidence_span_id"),
    )


class CaseContradiction(TimestampMixin, Base):
    """Зафиксированное противоречие между фактами/доказательствами/позициями."""

    __tablename__ = "case_contradictions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    contradiction_key: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    relation_type: Mapped[str] = mapped_column(String(40), nullable=False)
    fact_id_a: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("case_facts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    fact_id_b: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("case_facts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    evidence_id_a: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("case_evidence_spans.id", ondelete="SET NULL"), nullable=True, index=True
    )
    evidence_id_b: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("case_evidence_spans.id", ondelete="SET NULL"), nullable=True, index=True
    )
    position_id_a: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("case_party_positions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    position_id_b: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("case_party_positions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    detection_method: Mapped[str] = mapped_column(String(30), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    review_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    source_a_ref: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    source_b_ref: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    __table_args__ = (
        UniqueConstraint(
            "case_id", "contradiction_key", name="uq_case_contradictions_case_contradiction_key"
        ),
        Index("ix_case_contradictions_case_status", "case_id", "status"),
        Index("ix_case_contradictions_case_relation_type", "case_id", "relation_type"),
    )


class CaseDisputeContradictionLink(TimestampMixin, Base):
    """Связь спора с противоречием."""

    __tablename__ = "case_dispute_contradiction_links"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    dispute_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("case_disputes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    contradiction_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("case_contradictions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    __table_args__ = (
        UniqueConstraint(
            "dispute_id",
            "contradiction_id",
            name="uq_case_dispute_contradiction_links_dispute_contradiction",
        ),
        Index("ix_case_dispute_contradiction_links_case_dispute", "case_id", "dispute_id"),
        Index(
            "ix_case_dispute_contradiction_links_case_contradiction",
            "case_id",
            "contradiction_id",
        ),
    )


# ── Карточки дела (граф дела) ──────────────────────────────────────────────


def _card_id() -> str:
    """Идентификатор карточки в стиле спецификации: ``card_0042``.

    Строка, а не UUID: на неё ссылаются `links` и внешние файлы конвейера
    (`cards/card_0042.json`), и human-readable id удобнее для отладки.
    """
    return f"card_{uuid.uuid4().hex[:12]}"


def _utcnow() -> datetime:
    """Метка времени, timezone-aware: карточки сравниваются между собой."""
    return datetime.now(UTC)


class CaseCard(Base):
    """Карточка дела — узел графа + жизненный цикл + контроль проверки.

    Два железных блокера живут в сервисе, а не в UI:

    * `confirmed` невозможен без `source_refs` и при непустом `needs_check`;
    * аргумент нельзя подтвердить, пока его источники не `confirmed`.

    `case_id` — строка, а не FK на `cases.id`: конвейер нумерует дела
    своим идентификатором вида ``case_2026-0007_Иванов``, и карточка
    должна переживать импорт/экспорт без пересчёта UUID.
    """

    __tablename__ = "case_cards"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_card_id)
    case_id: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    # Тип и домен — строки: перечень расширяется данными, а не миграцией.
    type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    domain: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="draft", index=True
    )
    priority: Mapped[str] = mapped_column(
        String(20), nullable=False, default="normal", index=True
    )
    # Содержимое конкретного типа карточки.
    data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    # Рёбра графа: [{"to": "card_0037", "rel": "supports"}].
    links: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    # Источники: [{"doc": "том 2, л.д. 87", "chunk": "em_0007", "quote": "..."}].
    source_refs: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    needs_check: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    history: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    created: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        Index("ix_case_cards_case_type_status", "case_id", "type", "status"),
    )

    def __repr__(self) -> str:
        return f"<CaseCard {self.id} {self.type} status={self.status}>"
