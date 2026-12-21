"""Тесты реестра версионированных датасетов CDTP."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.distillation.datasets.registry import (
    DatasetEntry,
    DatasetManifest,
    DatasetRegistry,
    SplitName,
    SplitPolicy,
)
from app.distillation.schema import ExampleStatus, SourceMode, TaskType, TrainingExample


def _example(
    example_id: str,
    *,
    case_id: str = "case-1",
    task_type: TaskType = TaskType.FACT_EXTRACTION,
    status: ExampleStatus = ExampleStatus.APPROVED,
    task_id: str | None = None,
) -> TrainingExample:
    return TrainingExample(
        example_id=example_id,
        task_id=task_id or f"task-{example_id}",
        task_type=task_type,
        source_mode=SourceMode.SYNTHETIC,
        input={"case_id": case_id, "text": f"text-{example_id}"},
        output={"result": example_id},
        teacher_provider="mock",
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        status=status,
    )


def _make_examples() -> list[TrainingExample]:
    examples: list[TrainingExample] = []
    # 5 дел, по 2 примера в каждом = 10 примеров. С политикой 0.8/0.1/0.1
    # по делам это даёт детерминированное распределение.
    for case_idx in range(5):
        case_id = f"case-{case_idx}"
        for item_idx in range(2):
            ex_id = f"ex-{case_idx}-{item_idx}"
            examples.append(_example(ex_id, case_id=case_id))
    return examples


def _create_registry(tmp_path: Path) -> DatasetRegistry:
    return DatasetRegistry(tmp_path / "datasets")


def test_create_writes_jsonl_and_manifest_counts_sum(tmp_path: Path) -> None:
    registry = _create_registry(tmp_path)
    examples = _make_examples()

    manifest = registry.create(
        examples,
        dataset_id="ds1",
        version="v1",
        created_at=datetime(2026, 6, 1, tzinfo=UTC),
    )

    data_path = tmp_path / "datasets" / "ds1" / "v1.jsonl"
    manifest_path = tmp_path / "datasets" / "ds1" / "v1.manifest.json"
    assert data_path.exists()
    assert manifest_path.exists()

    lines = [line for line in data_path.read_text(encoding="utf-8").splitlines() if line]
    assert len(lines) == len(examples)
    assert sum(manifest.counts.values()) == len(examples)
    assert set(manifest.counts) == {"TRAIN", "VALIDATION", "TEST"}


def test_same_case_key_stays_in_one_split(tmp_path: Path) -> None:
    registry = _create_registry(tmp_path)
    examples = _make_examples()

    manifest = registry.create(
        examples,
        dataset_id="ds1",
        version="v1",
        created_at=datetime(2026, 6, 1, tzinfo=UTC),
    )

    split_by_case: dict[str, set[str]] = {}
    for entry in manifest.entries:
        split_by_case.setdefault(entry.case_key, set()).add(entry.split.value)

    assert all(len(splits) == 1 for splits in split_by_case.values())
    # Проверяем, что у одного дела действительно несколько примеров в тестовых данных.
    case_counts: dict[str, int] = {}
    for entry in manifest.entries:
        case_counts[entry.case_key] = case_counts.get(entry.case_key, 0) + 1
    assert any(count > 1 for count in case_counts.values())


def test_check_leakage_on_correct_manifest_returns_empty(tmp_path: Path) -> None:
    registry = _create_registry(tmp_path)
    manifest = registry.create(
        _make_examples(),
        dataset_id="ds1",
        version="v1",
        created_at=datetime(2026, 6, 1, tzinfo=UTC),
    )

    assert registry.check_leakage(manifest) == []


def test_check_leakage_detects_artificial_leakage(tmp_path: Path) -> None:
    registry = _create_registry(tmp_path)
    manifest = registry.create(
        _make_examples(),
        dataset_id="ds1",
        version="v1",
        created_at=datetime(2026, 6, 1, tzinfo=UTC),
    )

    entries = list(manifest.entries)
    # Искусственно переносим один пример в другой сплит, сохраняя case_key.
    first = entries[0]
    other_split = SplitName.VALIDATION if first.split != SplitName.VALIDATION else SplitName.TEST
    entries[0] = DatasetEntry(
        example_id=first.example_id,
        task_type=first.task_type,
        case_key=first.case_key,
        payload_hash=first.payload_hash,
        split=other_split,
    )
    leaked_manifest = DatasetManifest(
        dataset_id=manifest.dataset_id,
        version=manifest.version,
        created_at=manifest.created_at,
        split_policy=manifest.split_policy,
        entries=entries,
        counts=manifest.counts,
        content_sha256=manifest.content_sha256,
        parent_version=manifest.parent_version,
        notes=manifest.notes,
    )

    assert first.case_key in registry.check_leakage(leaked_manifest)


def test_verify_true_for_untouched_and_false_after_jsonl_change(tmp_path: Path) -> None:
    registry = _create_registry(tmp_path)
    registry.create(
        _make_examples(),
        dataset_id="ds1",
        version="v1",
        created_at=datetime(2026, 6, 1, tzinfo=UTC),
    )

    assert registry.verify("ds1", "v1") is True

    data_path = tmp_path / "datasets" / "ds1" / "v1.jsonl"
    lines = data_path.read_text(encoding="utf-8").splitlines()
    payload = json.loads(lines[0])
    payload["output"]["result"] = "tampered"
    lines[0] = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    data_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    assert registry.verify("ds1", "v1") is False


def test_repeated_version_raises(tmp_path: Path) -> None:
    registry = _create_registry(tmp_path)
    examples = _make_examples()
    kwargs = {
        "dataset_id": "ds1",
        "version": "v1",
        "created_at": datetime(2026, 6, 1, tzinfo=UTC),
    }
    registry.create(examples, **kwargs)

    with pytest.raises(ValueError, match="уже существует"):
        registry.create(examples, **kwargs)


def test_non_approved_example_raises(tmp_path: Path) -> None:
    registry = _create_registry(tmp_path)
    examples = _make_examples()
    examples[3] = _example("ex-bad", case_id="case-x", status=ExampleStatus.VALIDATED)

    with pytest.raises(ValueError, match="APPROVED"):
        registry.create(
            examples,
            dataset_id="ds1",
            version="v1",
            created_at=datetime(2026, 6, 1, tzinfo=UTC),
        )


def test_empty_list_raises(tmp_path: Path) -> None:
    registry = _create_registry(tmp_path)

    with pytest.raises(ValueError, match="пустого списка"):
        registry.create(
            [],
            dataset_id="ds1",
            version="v1",
            created_at=datetime(2026, 6, 1, tzinfo=UTC),
        )


def test_split_policy_sum_not_one_raises() -> None:
    with pytest.raises(ValueError, match="сумма долей"):
        SplitPolicy(train=0.7, validation=0.2, test=0.2)


def test_determinism_same_data_same_content_sha256(tmp_path: Path) -> None:
    examples = _make_examples()
    registry_a = DatasetRegistry(tmp_path / "a")
    registry_b = DatasetRegistry(tmp_path / "b")
    kwargs = {
        "dataset_id": "ds1",
        "version": "v1",
        "created_at": datetime(2026, 6, 1, tzinfo=UTC),
    }

    manifest_a = registry_a.create(list(examples), **kwargs)
    manifest_b = registry_b.create(list(reversed(examples)), **kwargs)

    assert manifest_a.content_sha256 == manifest_b.content_sha256
    assert [e.model_dump(mode="json") for e in manifest_a.entries] == [
        e.model_dump(mode="json") for e in manifest_b.entries
    ]


def test_list_versions_and_load_split(tmp_path: Path) -> None:
    registry = _create_registry(tmp_path)
    examples = _make_examples()
    registry.create(
        examples,
        dataset_id="ds1",
        version="v1",
        created_at=datetime(2026, 6, 1, tzinfo=UTC),
    )
    registry.create(
        examples,
        dataset_id="ds1",
        version="v2",
        created_at=datetime(2026, 6, 2, tzinfo=UTC),
    )

    assert registry.list_versions("ds1") == ["v1", "v2"]
    assert registry.list_versions("missing") == []

    manifest = registry.load_manifest("ds1", "v1")
    assert manifest.dataset_id == "ds1"
    assert manifest.version == "v1"

    for split in SplitName:
        items = registry.load_split("ds1", "v1", split)
        assert len(items) == manifest.counts[split.value]
        assert all(isinstance(item, dict) for item in items)
        ids = [str(item.get("example_id")) for item in items]
        assert ids == sorted(ids)

    all_ids = {
        str(item.get("example_id"))
        for split in SplitName
        for item in registry.load_split("ds1", "v1", split)
    }
    assert all_ids == {e.example_id for e in examples}
