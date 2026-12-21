"""POST /api/practice/judge: контракт, валидация, приватность ФИО.

ФИО судьи — ПДн. POST переносит параметры в JSON-тело, чтобы они не попадали
в URL/query-логи. Тесты фиксируют эквивалентность GET/POST и отсутствие ФИО
в логах приложения.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.routes import practice as practice_route
from app.config import Settings
from app.rag.judge_stats import DISCLAIMER, JudgePracticeStats


def make_app() -> FastAPI:
    app = FastAPI()
    app.state.settings = Settings(_env_file=None)
    app.include_router(practice_route.router)
    return app


def stats_payload(**overrides: Any) -> dict[str, Any]:
    base = {
        "court": "Арбитражный суд города Москвы",
        "judge": "",
        "judge_matched": False,
        "article": "333",
        "year_from": None,
        "year_to": None,
        "total": 0,
        "outcomes": {"satisfied": 0, "denied": 0, "partial": 0, "other": 0},
        "outcome_reported": 0,
        "appeal": {"upheld": 0, "overturned": 0, "other": 0},
        "appeal_reported": 0,
        "motivations": [],
        "items": [],
        "disclaimer": DISCLAIMER,
        "empty_reason": "practice_unavailable_or_empty",
        "notes": [],
    }
    base.update(overrides)
    return base


async def post_judge(app: FastAPI, payload: dict[str, Any]) -> Any:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post("/api/practice/judge", json=payload)


async def get_judge(app: FastAPI, params: dict[str, Any]) -> Any:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get("/api/practice/judge", params=params)


class TestPracticePostContract:
    async def test_post_200_empty_contract(self, monkeypatch: Any) -> None:
        async def fake_stats(**kwargs: Any) -> JudgePracticeStats:
            return JudgePracticeStats(
                court=kwargs["court"],
                judge=kwargs["judge"],
                article=kwargs["article"],
                year_from=kwargs["year_from"],
                year_to=kwargs["year_to"],
                total=0,
                empty_reason="practice_unavailable_or_empty",
            )

        monkeypatch.setattr(practice_route, "judge_practice_stats", fake_stats)
        response = await post_judge(
            make_app(),
            {"court": "АС города Москвы", "article": "333"},
        )

        assert response.status_code == 200
        body = response.json()
        assert body["total"] == 0
        assert body["items"] == []
        assert body["disclaimer"] == DISCLAIMER
        assert body["empty_reason"] == "practice_unavailable_or_empty"
        assert body["outcomes"] == {
            "satisfied": 0,
            "denied": 0,
            "partial": 0,
            "other": 0,
        }

    async def test_post_court_required_missing(self, monkeypatch: Any) -> None:
        async def fail_if_called(**kwargs: Any) -> JudgePracticeStats:
            raise AssertionError("не должен вызываться без court")

        monkeypatch.setattr(practice_route, "judge_practice_stats", fail_if_called)
        response = await post_judge(make_app(), {"article": "333"})

        assert response.status_code == 422

    async def test_post_court_required_empty_string(self, monkeypatch: Any) -> None:
        async def fail_if_called(**kwargs: Any) -> JudgePracticeStats:
            raise AssertionError("не должен вызываться с пустым court")

        monkeypatch.setattr(practice_route, "judge_practice_stats", fail_if_called)
        response = await post_judge(make_app(), {"court": ""})

        assert response.status_code == 422

    async def test_post_year_from_greater_than_year_to_rejected(
        self, monkeypatch: Any
    ) -> None:
        async def fail_if_called(**kwargs: Any) -> JudgePracticeStats:
            raise AssertionError("валидация должна сработать до статистики")

        monkeypatch.setattr(practice_route, "judge_practice_stats", fail_if_called)
        response = await post_judge(
            make_app(),
            {"court": "АС города Москвы", "year_from": 2024, "year_to": 2020},
        )

        # Та же валидация, что и у GET: 422 (unprocessable entity).
        assert response.status_code == 422
        assert "year_from" in response.json()["detail"]

    async def test_post_year_bounds_validated(self, monkeypatch: Any) -> None:
        async def fail_if_called(**kwargs: Any) -> JudgePracticeStats:
            raise AssertionError("не должен вызываться при невалидном годе")

        monkeypatch.setattr(practice_route, "judge_practice_stats", fail_if_called)
        response = await post_judge(
            make_app(),
            {"court": "АС города Москвы", "year_from": 1800},
        )

        assert response.status_code == 422

    async def test_post_passes_judge_to_stats(self, monkeypatch: Any) -> None:
        captured: dict[str, Any] = {}

        async def fake_stats(**kwargs: Any) -> JudgePracticeStats:
            captured.update(kwargs)
            return JudgePracticeStats(
                court=kwargs["court"],
                judge=kwargs["judge"],
                article=kwargs["article"],
                year_from=kwargs["year_from"],
                year_to=kwargs["year_to"],
                total=0,
            )

        monkeypatch.setattr(practice_route, "judge_practice_stats", fake_stats)
        response = await post_judge(
            make_app(),
            {
                "court": "АС города Москвы",
                "judge": "Иванов Иван Иванович",
                "article": "1102",
                "year_from": 2021,
                "year_to": 2024,
            },
        )

        assert response.status_code == 200
        assert captured["court"] == "АС города Москвы"
        assert captured["judge"] == "Иванов Иван Иванович"
        assert captured["article"] == "1102"
        assert captured["year_from"] == 2021
        assert captured["year_to"] == 2024

    async def test_post_judge_not_written_to_logs(
        self, monkeypatch: Any, caplog: Any
    ) -> None:
        fio = "Петров Пётр Петрович"

        async def fake_stats(**kwargs: Any) -> JudgePracticeStats:
            return JudgePracticeStats(
                court=kwargs["court"],
                judge=kwargs["judge"],
                article=kwargs["article"],
                year_from=kwargs["year_from"],
                year_to=kwargs["year_to"],
                total=1,
                judge_matched=True,
            )

        monkeypatch.setattr(practice_route, "judge_practice_stats", fake_stats)
        caplog.set_level(logging.DEBUG)

        response = await post_judge(
            make_app(),
            {"court": "АС города Москвы", "judge": fio, "article": "333"},
        )

        assert response.status_code == 200
        assert fio not in caplog.text
        # Также не должно быть фамилии отдельно в логах роутера.
        assert "Петров" not in caplog.text

    async def test_post_equivalent_to_get_on_same_data(
        self, monkeypatch: Any
    ) -> None:
        async def fake_stats(**kwargs: Any) -> JudgePracticeStats:
            return JudgePracticeStats(
                court=kwargs["court"],
                judge=kwargs["judge"],
                article=kwargs["article"],
                year_from=kwargs["year_from"],
                year_to=kwargs["year_to"],
                total=2,
                judge_matched=kwargs["judge"] == "Иванов И.И.",
                outcomes={"satisfied": 1, "denied": 1, "partial": 0, "other": 0},
                outcome_reported=2,
                appeal={"upheld": 0, "overturned": 0, "other": 0},
                appeal_reported=0,
                motivations=[],
                items=[],
                disclaimer=DISCLAIMER,
                empty_reason="",
                notes=["пример"],
            )

        monkeypatch.setattr(practice_route, "judge_practice_stats", fake_stats)
        app = make_app()
        params = {
            "court": "АС города Москвы",
            "judge": "Иванов И.И.",
            "article": "333",
            "year_from": 2020,
            "year_to": 2024,
        }
        get_resp = await get_judge(app, params)
        post_resp = await post_judge(app, params)

        assert get_resp.status_code == 200
        assert post_resp.status_code == 200
        assert post_resp.json() == get_resp.json()

    async def test_post_keeps_disclaimer_and_does_not_change_claims(
        self, monkeypatch: Any
    ) -> None:
        async def fake_stats(**kwargs: Any) -> JudgePracticeStats:
            return JudgePracticeStats(
                court=kwargs["court"],
                judge=kwargs["judge"],
                article=kwargs["article"],
                year_from=kwargs["year_from"],
                year_to=kwargs["year_to"],
                total=3,
                outcomes={"satisfied": 2, "denied": 1, "partial": 0, "other": 0},
                outcome_reported=3,
            )

        monkeypatch.setattr(practice_route, "judge_practice_stats", fake_stats)
        response = await post_judge(
            make_app(),
            {"court": "АС города Москвы", "judge": "Иванов И.И."},
        )

        assert response.status_code == 200
        body = response.json()
        assert body["disclaimer"] == DISCLAIMER
        # Ответ не содержит полей "вердикта/решения" — только наблюдения.
        assert "claims_allowed" not in body
        assert "verdict" not in body
        assert "decision" not in body
        assert body["total"] == 3
        assert body["outcomes"]["satisfied"] == 2

    async def test_post_minimal_body_only_court(self, monkeypatch: Any) -> None:
        captured: dict[str, Any] = {}

        async def fake_stats(**kwargs: Any) -> JudgePracticeStats:
            captured.update(kwargs)
            return JudgePracticeStats(
                court=kwargs["court"],
                judge=kwargs["judge"],
                article=kwargs["article"],
                year_from=kwargs["year_from"],
                year_to=kwargs["year_to"],
                total=0,
            )

        monkeypatch.setattr(practice_route, "judge_practice_stats", fake_stats)
        response = await post_judge(make_app(), {"court": "АС города Москвы"})

        assert response.status_code == 200
        assert captured["judge"] == ""
        assert captured["article"] == ""
        assert captured["year_from"] is None
        assert captured["year_to"] is None

    async def test_post_returns_full_contract_shape(self, monkeypatch: Any) -> None:
        async def fake_stats(**kwargs: Any) -> JudgePracticeStats:
            return JudgePracticeStats(
                court=kwargs["court"],
                judge=kwargs["judge"],
                article=kwargs["article"],
                year_from=kwargs["year_from"],
                year_to=kwargs["year_to"],
                total=0,
            )

        monkeypatch.setattr(practice_route, "judge_practice_stats", fake_stats)
        response = await post_judge(make_app(), {"court": "АС города Москвы"})

        assert response.status_code == 200
        assert set(response.json().keys()) == {
            "court",
            "judge",
            "judge_matched",
            "article",
            "year_from",
            "year_to",
            "total",
            "outcomes",
            "outcome_reported",
            "appeal",
            "appeal_reported",
            "motivations",
            "items",
            "disclaimer",
            "empty_reason",
            "notes",
        }

    async def test_get_still_works_for_compatibility(self, monkeypatch: Any) -> None:
        async def fake_stats(**kwargs: Any) -> JudgePracticeStats:
            return JudgePracticeStats(
                court=kwargs["court"],
                judge=kwargs["judge"],
                article=kwargs["article"],
                year_from=kwargs["year_from"],
                year_to=kwargs["year_to"],
                total=0,
            )

        monkeypatch.setattr(practice_route, "judge_practice_stats", fake_stats)
        response = await get_judge(make_app(), {"court": "АС города Москвы"})

        assert response.status_code == 200
        assert response.json()["court"] == "АС города Москвы"
