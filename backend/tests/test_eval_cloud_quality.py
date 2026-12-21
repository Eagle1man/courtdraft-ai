"""Генератор расширенной выборки для облачного сравнения."""

from __future__ import annotations

from app.masking.detector import detect
from scripts.eval_cloud_quality import build_cases


class TestCaseGeneration:
    def test_counts(self) -> None:
        cases = build_cases(360)
        assert len(cases) == 720
        assert sum(1 for item in cases if item["profile"] == "civil") == 360
        assert sum(1 for item in cases if item["profile"] == "criminal") == 360
        assert len({item["document_id"] for item in cases}) == 720

    def test_no_pii_in_generated_texts(self) -> None:
        for case in build_cases(360):
            assert detect(case["text"], secret="test") == ()

    def test_small_run(self) -> None:
        assert len(build_cases(2)) == 4
