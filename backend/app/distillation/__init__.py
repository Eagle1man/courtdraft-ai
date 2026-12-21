"""CDTP — платформа дистилляции и обучения локальных моделей.

Пакет намеренно не импортирует тяжёлые зависимости: он должен
импортироваться на машине без torch и без сети.
"""

from __future__ import annotations

from .approval import (
    AUTO_APPROVAL_ID,
    ApprovalRequiredError,
    ApprovalStore,
    TeacherApproval,
    assert_approved,
    auto_approval,
    load_or_create_auto,
)
from .config import DEFAULT_SETTINGS, DistillationSettings, TeacherDataPolicy
from .datasets.registry import (
    DatasetEntry,
    DatasetManifest,
    DatasetRegistry,
    SplitName,
    SplitPolicy,
)
from .errors import ErrorKind, ErrorRecord, ErrorRegistry, record_from_validation
from .evaluation.active import ReviewCandidate, review_batch, select_for_review
from .evaluation.compare import (
    BootstrapInterval,
    Comparison,
    TaskScore,
    bootstrap_delta,
    compare,
    score_examples,
)
from .evaluation.report import EvaluationReport, build_report, to_markdown, write_report
from .evaluation.summary import (
    SummaryAggregate,
    SummaryScore,
    aggregate_summary,
    score_summary,
)
from .factory.base import Severity, ValidationIssue, ValidationResult, Validator
from .factory.dedup import (
    DuplicateGroup,
    example_fingerprint,
    find_duplicates,
    jaccard,
    token_signature,
)
from .factory.examples import ExampleBuildError, example_from_response, examples_from_batch
from .factory.pipeline import ExampleReport, FactoryPipeline
from .factory.validators import (
    AmountPreservationValidator,
    GroundingValidator,
    SchemaValidator,
)
from .policy import DataPolicyViolation, as_anonymized_copy, assert_sendable, audit_line
from .registry.models import (
    ALLOWED_MODEL_TRANSITIONS,
    ModelEvent,
    ModelRecord,
    ModelRegistry,
    ModelStatus,
)
from .schema import (
    TASK_CONTRACT_VERSION,
    CdtpModel,
    Difficulty,
    ExampleStatus,
    SourceMode,
    TaskRecord,
    TaskType,
    TeacherRequest,
    TeacherResponse,
    TrainingExample,
)
from .tasks import TaskRegistry, TaskSpec, default_registry
from .tasks_generator import event_linking_tasks, fact_extraction_tasks, teacher_requests
from .teacher.base import TeacherError, TeacherProvider
from .teacher.factory import build_teacher
from .teacher.local import LocalTeacher
from .teacher.mock import MockTeacher
from .teacher.orchestrator import TeacherOrchestrator, build_orchestrator
from .training.config import (
    CheckpointConfig,
    LoraConfig,
    QuantizationConfig,
    TrainingConfig,
    effective_batch_size,
    validate_for_run,
)
from .training.kaggle import KaggleJob, build_kernel_metadata, job_command, write_job
from .training.preflight import (
    PreflightReport,
    Requirement,
    TrainingNotPossible,
    check_environment,
    require_environment,
)

__all__ = [
    "ALLOWED_MODEL_TRANSITIONS",
    "AUTO_APPROVAL_ID",
    "DEFAULT_SETTINGS",
    "TASK_CONTRACT_VERSION",
    "AmountPreservationValidator",
    "ApprovalRequiredError",
    "ApprovalStore",
    "BootstrapInterval",
    "CdtpModel",
    "CheckpointConfig",
    "Comparison",
    "DataPolicyViolation",
    "DatasetEntry",
    "DatasetManifest",
    "DatasetRegistry",
    "Difficulty",
    "DistillationSettings",
    "DuplicateGroup",
    "ExampleReport",
    "ExampleStatus",
    "ExampleBuildError",
    "ErrorKind",
    "ErrorRecord",
    "ErrorRegistry",
    "EvaluationReport",
    "FactoryPipeline",
    "GroundingValidator",
    "KaggleJob",
    "LocalTeacher",
    "LoraConfig",
    "MockTeacher",
    "ModelEvent",
    "ModelRecord",
    "ModelRegistry",
    "ModelStatus",
    "PreflightReport",
    "QuantizationConfig",
    "Requirement",
    "ReviewCandidate",
    "SchemaValidator",
    "Severity",
    "SourceMode",
    "SplitName",
    "SplitPolicy",
    "SummaryAggregate",
    "SummaryScore",
    "TaskRecord",
    "TaskRegistry",
    "TaskScore",
    "TaskSpec",
    "TaskType",
    "TeacherApproval",
    "TeacherDataPolicy",
    "TeacherError",
    "TeacherOrchestrator",
    "TeacherProvider",
    "TeacherRequest",
    "TeacherResponse",
    "TrainingConfig",
    "TrainingExample",
    "TrainingNotPossible",
    "ValidationIssue",
    "ValidationResult",
    "Validator",
    "as_anonymized_copy",
    "assert_approved",
    "assert_sendable",
    "aggregate_summary",
    "audit_line",
    "auto_approval",
    "bootstrap_delta",
    "build_kernel_metadata",
    "build_orchestrator",
    "build_report",
    "build_teacher",
    "check_environment",
    "compare",
    "default_registry",
    "effective_batch_size",
    "event_linking_tasks",
    "example_fingerprint",
    "example_from_response",
    "examples_from_batch",
    "fact_extraction_tasks",
    "find_duplicates",
    "jaccard",
    "job_command",
    "load_or_create_auto",
    "record_from_validation",
    "require_environment",
    "review_batch",
    "score_examples",
    "score_summary",
    "select_for_review",
    "teacher_requests",
    "to_markdown",
    "token_signature",
    "validate_for_run",
    "write_job",
    "write_report",
]
