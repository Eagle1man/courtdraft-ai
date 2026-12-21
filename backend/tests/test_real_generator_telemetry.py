"""Тесты телеметрии raw-выхода RealGenerator (eval harness)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest


def _load_real_generator():
    root = Path(__file__).resolve().parents[2]
    runtime_path = root / "scripts" / "kaggle" / "v15_eval" / "runtime" / "real_generator.py"
    artifact_path = root / "artifacts" / "eval_bundle" / "eval" / "real_generator.py"
    runtime_dir = runtime_path.parent
    if runtime_dir.exists():
        # Runtime — source of truth. При наличии runtime нельзя молча пропускать тест.
        if not runtime_path.exists():
            raise AssertionError(
                f"runtime существует, но real_generator.py отсутствует: {runtime_path}"
            )
        module_path = runtime_path
    elif artifact_path.exists():
        module_path = artifact_path
    else:
        pytest.skip(
            f"eval-код недоступен (нет runtime и artifacts): {runtime_path}",
            allow_module_level=True,
        )
    module_dir = str(module_path.parent)
    if module_dir not in sys.path:
        sys.path.insert(0, module_dir)
    spec = importlib.util.spec_from_file_location("real_generator_under_test", module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module

rg = _load_real_generator()


class TestClassifyFinishReason:
    def test_length_when_generated_tokens_reach_max(self) -> None:
        assert rg.classify_finish_reason(128, 42, 99, 128) == "length"

    def test_length_has_priority_over_eos(self) -> None:
        # Если лимит достигнут, это length даже если последний токен eos.
        assert rg.classify_finish_reason(64, 99, 99, 64) == "length"

    def test_eos_when_last_token_is_eos(self) -> None:
        assert rg.classify_finish_reason(10, 99, 99, 128) == "eos"

    def test_stop_when_not_length_and_not_eos(self) -> None:
        assert rg.classify_finish_reason(10, 42, 99, 128) == "stop"

    def test_empty_when_zero_tokens(self) -> None:
        assert rg.classify_finish_reason(0, None, 99, 128) == "empty"

    def test_length_ignored_when_max_new_tokens_non_positive(self) -> None:
        # Защитный случай: max_new_tokens <= 0 не должен помечать как length.
        assert rg.classify_finish_reason(10, 42, 99, 0) == "stop"


class TestSetVariant:
    def test_set_variant_updates_v15_variant(self) -> None:
        gen = rg.RealGenerator(cases_dir="pilot/cases_does_not_matter")
        gen.set_variant("schema")
        assert gen.v15_variant == "schema"
        gen.set_variant("evidence_pack")
        assert gen.v15_variant == "evidence_pack"
        gen.set_variant("baseline")
        assert gen.v15_variant == "baseline"


class TestBuildRealGenerators:
    def test_build_real_generators_passes_variant_without_loading_model(self) -> None:
        generators = rg.build_real_generators(
            cases_dir="pilot/cases_does_not_matter",
            model_id="dummy-model",
            base_adapter=None,
            lora_adapter=None,
            load_in_4bit=True,
            max_new_tokens=16,
            max_steps=2,
            variant="schema",
        )
        assert set(generators.keys()) == {"drtulu_base", "drtulu_lora"}
        assert generators["drtulu_base"].v15_variant == "schema"
        assert generators["drtulu_lora"].v15_variant == "schema"
        # Конструктор не должен загружать модель.
        assert generators["drtulu_base"]._loaded is False
        assert generators["drtulu_lora"]._loaded is False
