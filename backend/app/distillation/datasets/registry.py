"""Версионированный реестр датасетов CDTP.

Датасет — версия с манифестом и хэшами, а не папка с jsonl. Сплиты
делятся по делам, чтобы один и тот же документ не попал в train и test
и не превратил метрику в фикцию.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from datetime import datetime
from enum import StrEnum, unique
from pathlib import Path

from pydantic import model_validator

from app.distillation.schema import CdtpModel, ExampleStatus, Id, TaskType, TrainingExample


@unique
class SplitName(StrEnum):
    """Имя сплита датасета."""

    TRAIN = "TRAIN"
    VALIDATION = "VALIDATION"
    TEST = "TEST"


class SplitPolicy(CdtpModel):
    """Доли сплитов. Сумма должна быть равна 1.0."""

    train: float = 0.8
    validation: float = 0.1
    test: float = 0.1

    @model_validator(mode="after")
    def _validate_policy(self) -> SplitPolicy:
        for name, value in (
            ("train", self.train),
            ("validation", self.validation),
            ("test", self.test),
        ):
            if value < 0:
                msg = f"доля сплита {name!r} не может быть отрицательной: {value!r}"
                raise ValueError(msg)
        total = self.train + self.validation + self.test
        if abs(total - 1.0) > 1e-9:
            msg = f"сумма долей сплитов должна быть 1.0, получено {total!r}"
            raise ValueError(msg)
        return self


class DatasetEntry(CdtpModel):
    """Запись одного примера в манифесте датасета."""

    example_id: str
    task_type: TaskType
    case_key: str
    payload_hash: str
    split: SplitName


class DatasetManifest(CdtpModel):
    """Манифест версии датасета."""

    dataset_id: Id
    version: str
    created_at: datetime
    split_policy: SplitPolicy
    entries: list[DatasetEntry]
    counts: dict[str, int]
    content_sha256: str
    parent_version: str | None = None
    notes: str = ""


def _canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _payload_hash(example: TrainingExample) -> str:
    payload = example.model_dump(mode="json")
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _entries_sha256(entries: list[DatasetEntry]) -> str:
    payload = [entry.model_dump(mode="json") for entry in entries]
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _default_case_key(example: TrainingExample) -> str:
    raw = example.input.get("case_id")
    if isinstance(raw, str) and raw.strip():
        return raw
    return example.task_id


def _split_case_keys(
    case_keys: list[str], policy: SplitPolicy
) -> dict[str, SplitName]:
    n = len(case_keys)
    if n == 0:
        return {}

    raw = {
        SplitName.TRAIN: n * policy.train,
        SplitName.VALIDATION: n * policy.validation,
        SplitName.TEST: n * policy.test,
    }
    counts: dict[SplitName, int] = {name: int(value) for name, value in raw.items()}
    remainder = n - sum(counts.values())
    if remainder > 0:
        # Раздаём остаток сплитам с наибольшей дробной частью, затем по приоритету.
        priority = [SplitName.TRAIN, SplitName.VALIDATION, SplitName.TEST]
        fractions = sorted(
            priority,
            key=lambda name: (raw[name] - counts[name], -priority.index(name)),
            reverse=True,
        )
        for name in fractions:
            if remainder == 0:
                break
            counts[name] += 1
            remainder -= 1

    # Гарантируем, что все дела распределены даже при экстремальных политиках.
    total = sum(counts.values())
    if total != n:
        counts[SplitName.TRAIN] += n - total

    assignment: dict[str, SplitName] = {}
    index = 0
    for split_name in (SplitName.TRAIN, SplitName.VALIDATION, SplitName.TEST):
        take = counts[split_name]
        for case_key in case_keys[index : index + take]:
            assignment[case_key] = split_name
        index += take
    # На случай погрешности округления добавляем хвост в TRAIN.
    for case_key in case_keys[index:]:
        assignment[case_key] = SplitName.TRAIN
    return assignment


class DatasetRegistry:
    """Файловый реестр версий датасетов."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def _dataset_dir(self, dataset_id: str) -> Path:
        return self._root / dataset_id

    def _manifest_path(self, dataset_id: str, version: str) -> Path:
        return self._dataset_dir(dataset_id) / f"{version}.manifest.json"

    def _data_path(self, dataset_id: str, version: str) -> Path:
        return self._dataset_dir(dataset_id) / f"{version}.jsonl"

    def create(
        self,
        examples: Sequence[TrainingExample],
        *,
        dataset_id: str,
        version: str,
        created_at: datetime,
        case_key_of: Callable[[TrainingExample, str], str] | None = None,
        policy: SplitPolicy | None = None,
        parent_version: str | None = None,
    ) -> DatasetManifest:
        """Создать версию датасета из одобренных примеров."""
        if not examples:
            msg = "нельзя создать датасет из пустого списка примеров"
            raise ValueError(msg)

        manifest_path = self._manifest_path(dataset_id, version)
        data_path = self._data_path(dataset_id, version)
        if manifest_path.exists() or data_path.exists():
            msg = f"версия датасета уже существует: {dataset_id!r}/{version!r}"
            raise ValueError(msg)

        for example in examples:
            if example.status is not ExampleStatus.APPROVED:
                msg = (
                    f"пример {example.example_id!r} имеет статус "
                    f"{example.status.value!r}, ожидается APPROVED"
                )
                raise ValueError(msg)

        split_policy = policy or SplitPolicy()
        sorted_examples = sorted(examples, key=lambda item: item.example_id)

        case_keys: dict[str, str] = {}
        for example in sorted_examples:
            default_key = _default_case_key(example)
            case_key = (
                default_key
                if case_key_of is None
                else case_key_of(example, default_key)
            )
            if not isinstance(case_key, str) or not case_key.strip():
                msg = f"пустой case_key для примера {example.example_id!r}"
                raise ValueError(msg)
            case_keys[example.example_id] = case_key

        unique_case_keys = sorted(set(case_keys.values()))
        case_split = _split_case_keys(unique_case_keys, split_policy)

        entries: list[DatasetEntry] = []
        for example in sorted_examples:
            case_key = case_keys[example.example_id]
            split = case_split[case_key]
            entries.append(
                DatasetEntry(
                    example_id=example.example_id,
                    task_type=example.task_type,
                    case_key=case_key,
                    payload_hash=_payload_hash(example),
                    split=split,
                )
            )

        counts = {split.value: 0 for split in SplitName}
        for entry in entries:
            counts[entry.split.value] += 1

        content_sha256 = _entries_sha256(entries)
        manifest = DatasetManifest(
            dataset_id=dataset_id,
            version=version,
            created_at=created_at,
            split_policy=split_policy,
            entries=entries,
            counts=counts,
            content_sha256=content_sha256,
            parent_version=parent_version,
        )

        dataset_dir = self._dataset_dir(dataset_id)
        dataset_dir.mkdir(parents=True, exist_ok=True)

        with data_path.open("w", encoding="utf-8") as handle:
            for example in sorted_examples:
                line = _canonical_json(example.model_dump(mode="json"))
                handle.write(line)
                handle.write("\n")

        manifest_path.write_text(
            _canonical_json(manifest.model_dump(mode="json")),
            encoding="utf-8",
        )
        return manifest

    def list_versions(self, dataset_id: str) -> list[str]:
        """Вернуть версии датасета в лексикографическом порядке."""
        dataset_dir = self._dataset_dir(dataset_id)
        if not dataset_dir.exists():
            return []
        versions = []
        for path in dataset_dir.glob("*.manifest.json"):
            name = path.name
            if name.endswith(".manifest.json"):
                versions.append(name[: -len(".manifest.json")])
        return sorted(versions)

    def load_manifest(self, dataset_id: str, version: str) -> DatasetManifest:
        """Загрузить манифест версии датасета."""
        manifest_path = self._manifest_path(dataset_id, version)
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        return DatasetManifest.model_validate(raw)

    def verify(self, dataset_id: str, version: str) -> bool:
        """Проверить, что содержимое jsonl соответствует манифесту."""
        manifest = self.load_manifest(dataset_id, version)
        data_path = self._data_path(dataset_id, version)
        if not data_path.exists():
            return False
        entries: list[DatasetEntry] = []
        with data_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                stripped = line.strip()
                if not stripped:
                    continue
                payload = json.loads(stripped)
                example = TrainingExample.model_validate(payload)
                case_key = ""
                for manifest_entry in manifest.entries:
                    if manifest_entry.example_id == example.example_id:
                        case_key = manifest_entry.case_key
                        break
                if not case_key:
                    # Пример есть в файле, но отсутствует в манифесте.
                    return False
                split = SplitName.TRAIN
                for manifest_entry in manifest.entries:
                    if manifest_entry.example_id == example.example_id:
                        split = manifest_entry.split
                        break
                entries.append(
                    DatasetEntry(
                        example_id=example.example_id,
                        task_type=example.task_type,
                        case_key=case_key,
                        payload_hash=_payload_hash(example),
                        split=split,
                    )
                )
        entries.sort(key=lambda item: item.example_id)
        if len(entries) != len(manifest.entries):
            return False
        actual_sha = _entries_sha256(entries)
        return actual_sha == manifest.content_sha256

    def check_leakage(self, manifest: DatasetManifest) -> list[str]:
        """Найти дела, попавшие в несколько сплитов."""
        split_by_case: dict[str, set[SplitName]] = {}
        for entry in manifest.entries:
            split_by_case.setdefault(entry.case_key, set()).add(entry.split)
        leaked = sorted(
            case_key for case_key, splits in split_by_case.items() if len(splits) > 1
        )
        return leaked

    def load_split(
        self, dataset_id: str, version: str, split: SplitName
    ) -> list[dict[str, object]]:
        """Загрузить примеры указанного сплита как словари."""
        manifest = self.load_manifest(dataset_id, version)
        allowed_ids = {
            entry.example_id for entry in manifest.entries if entry.split is split
        }
        data_path = self._data_path(dataset_id, version)
        result: list[dict[str, object]] = []
        with data_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                stripped = line.strip()
                if not stripped:
                    continue
                payload = json.loads(stripped)
                example_id = payload.get("example_id")
                if (
                    isinstance(example_id, str)
                    and example_id in allowed_ids
                    and isinstance(payload, dict)
                ):
                    result.append(payload)
        result.sort(key=lambda item: str(item.get("example_id", "")))
        return result
