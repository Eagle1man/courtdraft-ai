"""Тесты для v15 A/B вариантов output-контракта (Phase 5)."""

from __future__ import annotations

import importlib.util
import sys
import warnings
from pathlib import Path
from typing import Any

import pytest


def _load_v15_variants():
    root = Path(__file__).resolve().parents[2]
    runtime_path = root / "scripts" / "kaggle" / "v15_eval" / "runtime" / "v15_variants.py"
    candidates = [
        runtime_path,
        root / "scripts" / "kaggle" / "v15_eval" / "bundle_overlay" / "eval" / "v15_variants.py",
        root / "artifacts" / "eval_bundle" / "eval" / "v15_variants.py",
    ]
    runtime_dir = runtime_path.parent
    if runtime_dir.exists():
        # Runtime — source of truth. При наличии runtime нельзя молча падать в overlay/artifacts.
        if not runtime_path.exists():
            raise AssertionError(
                f"runtime существует, но v15_variants.py отсутствует: {runtime_path}"
            )
        module_path = runtime_path
    else:
        module_path = next((path for path in candidates[1:] if path.exists()), None)
    if module_path is None:
        pytest.skip(
            f"v15_variants module not found; tried: {candidates}",
            allow_module_level=True,
        )
    spec = importlib.util.spec_from_file_location("v15_variants_under_test", module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


v15 = _load_v15_variants()
V15Variant = v15.V15Variant


class TestResolveVariant:
    def test_default_is_baseline_when_env_missing(self) -> None:
        assert v15.resolve_variant({}) == V15Variant.BASELINE

    def test_default_is_baseline_when_empty(self) -> None:
        assert v15.resolve_variant({"V15_VARIANT": "  "}) == V15Variant.BASELINE

    def test_unknown_falls_back_to_baseline_with_warning(self) -> None:
        with pytest.warns(RuntimeWarning, match="Unknown V15_VARIANT"):
            resolved = v15.resolve_variant({"V15_VARIANT": "mystery_variant"})
        assert resolved == V15Variant.BASELINE

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("baseline", V15Variant.BASELINE),
            ("A", V15Variant.BASELINE),
            ("v7", V15Variant.BASELINE),
            ("schema", V15Variant.SCHEMA),
            ("B", V15Variant.SCHEMA),
            ("json_schema", V15Variant.SCHEMA),
            ("schema_example", V15Variant.SCHEMA_EXAMPLE),
            ("C", V15Variant.SCHEMA_EXAMPLE),
            ("schema-example", V15Variant.SCHEMA_EXAMPLE),
            ("constrained", V15Variant.CONSTRAINED),
            ("D", V15Variant.CONSTRAINED),
            ("evidence_pack", V15Variant.EVIDENCE_PACK),
            ("E", V15Variant.EVIDENCE_PACK),
        ],
    )
    def test_all_supported_variants_resolve(self, raw: str, expected: Any) -> None:
        assert v15.resolve_variant({"V15_VARIANT": raw}) == expected

    def test_supports_courtdraft_prefixed_env(self) -> None:
        assert v15.resolve_variant({"COURTDRAFT_V15_VARIANT": "schema"}) == V15Variant.SCHEMA


class TestBuildOutputInstruction:
    def test_baseline_is_noop(self) -> None:
        assert v15.build_output_instruction(V15Variant.BASELINE) == ""

    def test_schema_contains_schema_but_no_example(self) -> None:
        text = v15.build_output_instruction(V15Variant.SCHEMA)
        assert "JSON Schema" in text
        assert '"properties"' in text
        assert '"citations"' in text
        assert "Пример валидного ответа" not in text
        assert "<answer>" in text

    def test_schema_example_contains_schema_and_example(self) -> None:
        text = v15.build_output_instruction(V15Variant.SCHEMA_EXAMPLE)
        assert "JSON Schema" in text
        assert "Пример валидного ответа" in text
        assert '"doc_id"' in text
        assert '"quote"' in text

    def test_constrained_contains_schema_example_and_marker(self) -> None:
        text = v15.build_output_instruction(V15Variant.CONSTRAINED)
        assert "JSON Schema" in text
        assert "Пример валидного ответа" in text
        assert "Constrained decoding" in text

    def test_evidence_pack_requires_context_ids(self) -> None:
        text = v15.build_output_instruction(V15Variant.EVIDENCE_PACK)
        assert "JSON Schema" in text
        assert "Пример валидного ответа" in text
        for marker in ("fact_id", "evidence_id", "document_id", "page", "quote"):
            assert marker in text
        assert "только из переданного контекста" in text.lower()
        assert "Не придумывай ID" in text

    def test_instruction_is_deterministic(self) -> None:
        for variant in V15Variant:
            assert v15.build_output_instruction(variant) == v15.build_output_instruction(variant)

    def test_schema_example_and_constrained_use_placeholders_not_content_phrases(self) -> None:
        forbidden = "По материалам дела подтверждается только факт, найденный в документе."
        placeholder = "<краткий ответ по существу задания>"
        for variant in (V15Variant.SCHEMA_EXAMPLE, V15Variant.CONSTRAINED):
            text = v15.build_output_instruction(variant)
            assert "Не переноси их в ответ" in text
            assert placeholder in text
            assert forbidden not in text

    def test_evidence_pack_uses_placeholders_not_content_phrases(self) -> None:
        text = v15.build_output_instruction(V15Variant.EVIDENCE_PACK)
        assert "Не переноси их в ответ" in text
        assert "<краткий ответ по существу задания>" in text
        assert "<evidence_id>" in text
        assert "Ответ основан только на переданных evidence/facts." not in text
        assert "Дословная цитата из переданного контекста." not in text


class TestAugmentMessages:
    def test_baseline_returns_new_list_without_instruction(self) -> None:
        messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "question"}]
        result = v15.augment_messages(messages, V15Variant.BASELINE)
        assert result == messages
        assert result is not messages
        assert result[0] is not messages[0]
        assert result[1] is not messages[1]

    def test_augment_does_not_mutate_input(self) -> None:
        messages = [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "user question"},
        ]
        original = [dict(m) for m in messages]
        _ = v15.augment_messages(messages, V15Variant.SCHEMA_EXAMPLE)
        assert messages == original

    def test_adds_instruction_only_to_last_user_message(self) -> None:
        messages = [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "first"},
            {"role": "assistant", "content": "ack"},
            {"role": "user", "content": "last"},
        ]
        result = v15.augment_messages(messages, V15Variant.SCHEMA)
        assert result[0]["content"] == "system"
        assert result[1]["content"] == "first"
        assert result[2]["content"] == "ack"
        assert result[3]["content"].startswith("last")
        assert "JSON Schema" in result[3]["content"]
        # Не трогаем системное и предыдущие user.
        assert "JSON Schema" not in result[0]["content"]
        assert "JSON Schema" not in result[1]["content"]

    def test_falls_back_to_system_when_no_user_message(self) -> None:
        messages = [{"role": "system", "content": "system only"}]
        result = v15.augment_messages(messages, V15Variant.SCHEMA)
        assert "JSON Schema" in result[0]["content"]
        assert result[0]["content"].startswith("system only")

    def test_creates_user_message_when_no_messages(self) -> None:
        result = v15.augment_messages([], V15Variant.SCHEMA)
        assert len(result) == 1
        assert result[0]["role"] == "user"
        assert "JSON Schema" in result[0]["content"]


class TestVariantMetadata:
    def test_metadata_has_required_fields(self) -> None:
        meta = v15.variant_metadata(V15Variant.EVIDENCE_PACK)
        assert meta["variant"] == "evidence_pack"
        assert meta["variant_name"] == "EVIDENCE_PACK"
        assert "must_not_change" in meta
        assert "expected_difference" in meta
        assert meta["evidence_pack_contract"] is True

    def test_metadata_marks_unchanged_axes(self) -> None:
        for variant in V15Variant:
            meta = v15.variant_metadata(variant)
            unchanged = meta["must_not_change"]
            assert "retrieval" in unchanged
            assert "model" in unchanged
            assert "LoRA adapter" in unchanged
            assert "dataset" in unchanged

    def test_baseline_metadata_no_schema_flags(self) -> None:
        meta = v15.variant_metadata(V15Variant.BASELINE)
        assert meta["schema_included"] is False
        assert meta["example_included"] is False
        assert meta["constrained_decoding_requested"] is False
        assert meta["evidence_pack_contract"] is False


class TestFallbackWithoutBackend:
    def test_schema_available_without_backend_import(self) -> None:
        # Модуль должен вернуть fallback-схему даже если backend-модули недоступны.
        schema = v15.get_answer_schema()
        assert isinstance(schema, dict)
        assert schema.get("type") == "object"
        props = schema.get("properties", {})
        for key in ("answer", "citations", "norms", "needs_review", "gaps"):
            assert key in props

    def test_unknown_variant_warning_does_not_raise(self) -> None:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            resolved = v15.resolve_variant({"V15_VARIANT": "nope"})
        assert resolved == V15Variant.BASELINE
        assert any("Unknown V15_VARIANT" in str(w.message) for w in caught)


class TestEvalContract:
    def test_default_contract_is_explicit_eval_contract(self, monkeypatch: Any) -> None:
        monkeypatch.delenv(v15.USE_BACKEND_SCHEMA_ENV, raising=False)
        info = v15.eval_contract_info()
        assert info["schema_version"] == v15.EVAL_ANSWER_SCHEMA_VERSION
        assert info["source"] == "eval:reduced_answer"
        assert info["required_fields"] == ["answer", "citations", "norms", "needs_review", "gaps"]

    def test_backend_schema_not_loaded_without_opt_in(self, monkeypatch: Any) -> None:
        monkeypatch.delenv(v15.USE_BACKEND_SCHEMA_ENV, raising=False)
        schema = v15.get_answer_schema()
        assert "sections" not in schema.get("properties", {})

    def test_valid_payload_has_no_errors(self) -> None:
        payload = {
            "answer": "Ответ",
            "citations": [{"doc_id": "d1", "quote": "цитата"}],
            "norms": [],
            "needs_review": False,
            "gaps": [],
            "facts": [{"fact": "факт", "quote": "цитата", "doc_id": "d1"}],
        }
        assert v15.validate_answer_contract(payload) == []

    def test_missing_fields_and_wrong_types_are_reported(self) -> None:
        errors = v15.validate_answer_contract(
            {"answer": "", "citations": "bad", "norms": [], "needs_review": "no", "gaps": []}
        )
        assert any("citations" in err for err in errors)
        assert any("needs_review" in err for err in errors)

    def test_citation_without_source_is_reported(self) -> None:
        errors = v15.validate_answer_contract(
            {
                "answer": "Ответ",
                "citations": [{"quote": "цитата"}],
                "norms": [],
                "needs_review": False,
                "gaps": [],
            }
        )
        assert any("doc_id" in err for err in errors)

    def test_non_object_payload_is_reported(self) -> None:
        assert v15.validate_answer_contract("nope") == ["answer должен быть JSON-объектом"]
