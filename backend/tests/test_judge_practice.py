"""Аналитика практики по суду/составу: агрегаты, фильтры и fail-open.

Тесты идут на подменённом хранилище: проверяется контракт `judge_stats`,
а не Qdrant. Главное, что зафиксировано:

* исход и обжалование считаются только по размеченным полям;
* судья ищется в реквизитах или тексте, а при отсутствии — честный откат
  к агрегатам по суду (`judge_matched=false`);
* пустая коллекция и ошибка хранилища дают пустой ответ с дисклеймером,
  а не исключение.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.routes import practice as practice_route
from app.config import Settings
from app.embeddings.base import Embedding
from app.embeddings.mock import MockEmbeddingProvider
from app.rag.judge_stats import (
    DISCLAIMER,
    MAX_ITEMS,
    JudgePracticeStats,
    classify_appeal,
    classify_outcome,
    judge_practice_stats,
)
from app.rag.practice import PRACTICE_COLLECTION
from app.rag.store import IndexStats, SearchFilters, SearchResult

DIM = 16
COURT = "Арбитражный суд Республики Татарстан"


def make_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "chunk_id": "practice:p1:000",
        "document_id": "2-1/2024",
        "document_type": "PRACTICE",
        "text": "Суд установил обстоятельства дела и применил норму права.",
        "court": COURT,
        "instance": "первая инстанция",
        "region": "Республика Татарстан",
        "year": 2024,
        "category": "civil",
        "composition": "единолично",
        "outcome": "",
        "summary": "Суд отказал во взыскании неустойки по договору.",
        "quote": "В удовлетворении требования отказано.",
        "official": True,
        "official_source": "БСР",
        "kind": "FOR_US",
        "case_ref": "2-1/2024",
        "decision_date": "2024-03-12",
        "source_status": "official",
    }
    payload.update(overrides)
    return payload


def make_result(payload: dict[str, Any], score: float) -> SearchResult:
    return SearchResult(
        embedding=Embedding(
            vector=[],
            chunk_id=str(payload.get("chunk_id", "")),
            document_id=str(payload.get("document_id", "")),
            document_type=str(payload.get("document_type", "")),
            text=str(payload.get("text", "")),
            court=payload.get("court"),
            category=payload.get("category"),
        ),
        score=score,
        collection=PRACTICE_COLLECTION,
        payload=dict(payload),
    )


def _matches_payload(payload: dict[str, Any], filters: SearchFilters | None) -> bool:
    """Повторить must-семантику фильтра хранилища для фейка."""
    if filters is None:
        return True
    checks: tuple[tuple[str, object], ...] = (
        ("document_type", filters.document_type),
        ("court", filters.court),
        ("category", filters.category),
        ("instance", filters.instance),
        ("region", filters.region),
        ("composition", filters.composition),
        ("year", filters.year),
        ("kind", filters.kind),
        ("official", filters.official),
    )
    for key, expected in checks:
        if expected is None or expected == "":
            continue
        if payload.get(key) != expected:
            return False
    return True


class FakePracticeStore:
    """Хранилище без Qdrant: отдаёт payload'ы в заданном порядке."""

    def __init__(
        self,
        payloads: list[dict[str, Any]],
        *,
        exists: bool = True,
        fail: bool = False,
    ) -> None:
        self.payloads = payloads
        self.exists = exists
        self.fail = fail
        self.search_calls = 0

    def stats(self, collection: str) -> IndexStats:
        return IndexStats(
            collection=collection,
            points=len(self.payloads),
            exists=self.exists,
        )

    def search(
        self,
        collection: str,
        vector: Sequence[float],
        *,
        limit: int = 10,
        filters: SearchFilters | None = None,
    ) -> list[SearchResult]:
        self.search_calls += 1
        if self.fail:
            raise RuntimeError("qdrant unavailable")
        rows = [
            payload for payload in self.payloads if _matches_payload(payload, filters)
        ][:limit]
        return [
            make_result(payload, 1.0 - index * 0.01)
            for index, payload in enumerate(rows)
        ]


async def collect(
    store: FakePracticeStore,
    *,
    court: str = COURT,
    judge: str = "",
    article: str = "",
    year_from: int | None = None,
    year_to: int | None = None,
    limit: int = MAX_ITEMS,
) -> JudgePracticeStats:
    return await judge_practice_stats(
        court=court,
        judge=judge,
        article=article,
        year_from=year_from,
        year_to=year_to,
        limit=limit,
        store=store,
        embedder=MockEmbeddingProvider(DIM),
    )


class TestOutcomeAggregates:
    async def test_outcomes_are_counted_by_marked_values(self) -> None:
        store = FakePracticeStore(
            [
                make_payload(chunk_id="a", outcome="удовлетворено"),
                make_payload(chunk_id="b", outcome="отказано"),
                make_payload(chunk_id="c", outcome="удовлетворено частично"),
                make_payload(chunk_id="d", outcome="прекращено производство"),
                make_payload(chunk_id="e", outcome=""),
            ]
        )

        stats = await collect(store)

        assert stats.total == 5
        assert stats.outcomes == {
            "satisfied": 1,
            "denied": 1,
            "partial": 1,
            "other": 1,
        }
        # Пятый акт без поля outcome не попал ни в один исход.
        assert stats.outcome_reported == 4

    async def test_negated_satisfaction_is_denied_not_satisfied(self) -> None:
        assert classify_outcome("в удовлетворении отказано") == "denied"
        assert classify_outcome("не удовлетворено") == "denied"
        assert classify_outcome("удовлетворено частично") == "partial"
        assert classify_outcome("") == ""
        assert classify_outcome("оставлено без рассмотрения") == "other"

    async def test_appeal_counts_upheld_overturned_other(self) -> None:
        store = FakePracticeStore(
            [
                make_payload(
                    chunk_id="a", appeal_result="оставлено без изменения"
                ),
                make_payload(chunk_id="b", appeal_result="отменено"),
                make_payload(chunk_id="c", appeal_result="изменено"),
                make_payload(chunk_id="d"),
            ]
        )

        stats = await collect(store)

        assert stats.appeal == {"upheld": 1, "overturned": 1, "other": 1}
        assert stats.appeal_reported == 3
        assert classify_appeal("оставлено в силе") == "upheld"
        assert classify_appeal("отменено") == "overturned"
        # «Изменено» — не «отменено»: иначе агрегат соврёт.
        assert classify_appeal("изменено") == "other"
        assert classify_appeal("") == ""


class TestMotivations:
    async def test_repeated_phrase_across_acts_reaches_top(self) -> None:
        store = FakePracticeStore(
            [
                make_payload(
                    chunk_id="a",
                    summary="Суд отказал во взыскании неустойки по договору.",
                ),
                make_payload(
                    chunk_id="b",
                    summary="Суд отказал во взыскании процентов по договору.",
                ),
                make_payload(
                    chunk_id="c",
                    summary="Требование о расторжении договора оставлено без удовлетворения.",
                ),
            ]
        )

        stats = await collect(store)

        assert stats.motivations
        top = stats.motivations[0]
        assert "суд отказал взыскании" in top.text
        assert top.count == 2

    async def test_no_motivations_when_nothing_repeats(self) -> None:
        store = FakePracticeStore(
            [
                make_payload(chunk_id="a", summary="Первое уникальное основание."),
                make_payload(chunk_id="b", summary="Совсем другое основание решения."),
            ]
        )

        stats = await collect(store)

        assert stats.motivations == []


class TestJudgeMatching:
    async def test_judge_matches_payload_and_filters_out_others(self) -> None:
        store = FakePracticeStore(
            [
                make_payload(
                    chunk_id="ivanov",
                    judge="Иванов И.И.",
                    composition="судья Иванов И.И.",
                ),
                make_payload(
                    chunk_id="petrov",
                    judge="Петров П.П.",
                    composition="судья Петров П.П.",
                ),
            ]
        )

        stats = await collect(store, judge="Иванов")

        assert stats.judge_matched is True
        assert stats.total == 1
        assert [item.chunk_id for item in stats.items] == ["ivanov"]
        assert stats.items[0].judge == "Иванов И.И."
        assert not any("не найден" in note for note in stats.notes)

    async def test_judge_found_by_text_when_payload_has_no_field(self) -> None:
        store = FakePracticeStore(
            [
                make_payload(
                    chunk_id="a",
                    text="Судья Иванов И.И. рассмотрел дело в открытом заседании.",
                ),
                make_payload(
                    chunk_id="b",
                    text="Судья Петров П.П. рассмотрел другое дело.",
                ),
            ]
        )

        stats = await collect(store, judge="Иванов И.И.")

        assert stats.judge_matched is True
        assert [item.chunk_id for item in stats.items] == ["a"]

    async def test_unknown_judge_falls_back_to_court_honestly(self) -> None:
        store = FakePracticeStore(
            [
                make_payload(chunk_id="a", summary="Первое дело по договору."),
                make_payload(chunk_id="b", summary="Второе дело по договору."),
            ]
        )

        stats = await collect(store, judge="Неизвестный А.А.")

        assert stats.judge_matched is False
        # Агрегаты по суду, а не пустота и не выдуманный состав.
        assert stats.total == 2
        assert len(stats.items) == 2
        assert any("не найден" in note and "по суду" in note for note in stats.notes)

    async def test_service_words_do_not_match_every_act(self) -> None:
        store = FakePracticeStore(
            [
                make_payload(chunk_id="a", composition="судья единолично"),
                make_payload(chunk_id="b", composition="судья единолично"),
            ]
        )

        stats = await collect(store, judge="судья")

        assert stats.judge_matched is False
        assert stats.total == 2


class TestFilters:
    async def test_article_filter_uses_requisites_or_text(self) -> None:
        store = FakePracticeStore(
            [
                make_payload(chunk_id="333", articles=["ст. 333 ГК РФ"]),
                make_payload(
                    chunk_id="330",
                    articles=["ст. 330 ГК РФ"],
                    text="Спор о взыскании по статье 330 ГК РФ.",
                ),
            ]
        )

        stats = await collect(store, article="333")

        assert stats.total == 1
        assert [item.chunk_id for item in stats.items] == ["333"]

    async def test_year_range_excludes_unknown_year_and_reports_it(self) -> None:
        store = FakePracticeStore(
            [
                make_payload(
                    chunk_id="2019", year=2019, decision_date="2019-05-01"
                ),
                make_payload(
                    chunk_id="2021", year=2021, decision_date="2021-05-01"
                ),
                make_payload(
                    chunk_id="2023", year=2023, decision_date="2023-05-01"
                ),
                make_payload(chunk_id="unknown", year=None, decision_date=None),
            ]
        )

        stats = await collect(store, year_from=2020, year_to=2022)

        assert stats.total == 1
        assert [item.chunk_id for item in stats.items] == ["2021"]
        assert any("Вне диапазона лет" in note for note in stats.notes)

    async def test_no_year_matches_returns_honest_empty(self) -> None:
        store = FakePracticeStore([make_payload(year=2019)])

        stats = await collect(store, year_from=2023, year_to=2024)

        assert stats.total == 0
        assert stats.empty_reason == "no_year_matches"
        assert stats.disclaimer == DISCLAIMER

    async def test_no_article_matches_returns_honest_empty(self) -> None:
        store = FakePracticeStore([make_payload(articles=["ст. 330 ГК РФ"])])

        stats = await collect(store, article="333")

        assert stats.total == 0
        assert stats.empty_reason == "no_article_matches"


class TestFailOpenAndLimits:
    async def test_empty_collection_returns_200_style_empty(self) -> None:
        store = FakePracticeStore([], exists=False)

        stats = await collect(store)

        assert stats.total == 0
        assert stats.items == []
        assert stats.outcomes == {
            "satisfied": 0,
            "denied": 0,
            "partial": 0,
            "other": 0,
        }
        assert stats.empty_reason == "practice_unavailable_or_empty"
        assert stats.disclaimer == DISCLAIMER
        assert store.search_calls == 0

    async def test_store_error_is_fail_open(self) -> None:
        store = FakePracticeStore([make_payload()], fail=True)

        stats = await collect(store)

        assert stats.total == 0
        assert stats.empty_reason == "practice_unavailable_or_empty"
        assert stats.disclaimer == DISCLAIMER

    async def test_items_are_capped_but_total_is_not(self) -> None:
        payloads = [
            make_payload(chunk_id=f"item-{index:02d}", document_id=f"d-{index}")
            for index in range(MAX_ITEMS + 10)
        ]
        store = FakePracticeStore(payloads)

        stats = await collect(store)

        assert stats.total == MAX_ITEMS + 10
        assert len(stats.items) == MAX_ITEMS

    async def test_disclaimer_present_for_non_empty_result(self) -> None:
        store = FakePracticeStore([make_payload()])

        stats = await collect(store)

        assert stats.total == 1
        assert stats.disclaimer == DISCLAIMER
        assert stats.empty_reason == ""

    async def test_invalid_year_range_is_explained(self) -> None:
        store = FakePracticeStore([make_payload()])

        stats = await collect(store, year_from=2024, year_to=2020)

        assert stats.total == 0
        assert stats.empty_reason == "invalid_year_range"
        assert stats.disclaimer == DISCLAIMER
        assert store.search_calls == 0

    async def test_missing_court_is_explained(self) -> None:
        store = FakePracticeStore([make_payload()])

        stats = await collect(store, court="   ")

        assert stats.total == 0
        assert stats.empty_reason == "court_required"
        assert store.search_calls == 0

    async def test_as_dict_contains_full_contract(self) -> None:
        store = FakePracticeStore([make_payload(outcome="отказано")])

        data = (await collect(store)).as_dict()

        assert set(data) == {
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
        assert data["disclaimer"] == DISCLAIMER
        assert data["outcomes"]["denied"] == 1


class TestJudgePracticeEndpoint:
    async def test_endpoint_returns_contract_and_passes_filters(
        self, monkeypatch: Any
    ) -> None:
        captured: dict[str, Any] = {}

        async def fake_stats(**kwargs: Any) -> JudgePracticeStats:
            captured.update(kwargs)
            return JudgePracticeStats(
                court=kwargs["court"],
                judge=kwargs["judge"],
                article=kwargs["article"],
                year_from=kwargs["year_from"],
                year_to=kwargs["year_to"],
                total=2,
            )

        monkeypatch.setattr(practice_route, "judge_practice_stats", fake_stats)

        app = FastAPI()
        app.state.settings = Settings(_env_file=None)
        app.include_router(practice_route.router)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/api/practice/judge",
                params={
                    "court": COURT,
                    "judge": "Иванов",
                    "article": "333",
                    "year_from": 2020,
                    "year_to": 2024,
                },
            )

        assert response.status_code == 200
        body = response.json()
        assert body["total"] == 2
        assert body["judge_matched"] is False
        assert body["disclaimer"] == DISCLAIMER
        assert body["empty_reason"] == ""
        assert captured["judge"] == "Иванов"
        assert captured["article"] == "333"
        assert captured["year_from"] == 2020
        assert captured["year_to"] == 2024

    async def test_endpoint_rejects_reversed_year_range(
        self, monkeypatch: Any
    ) -> None:
        async def fail_if_called(**kwargs: Any) -> JudgePracticeStats:
            raise AssertionError("агрегатор не должен вызываться при 422")

        monkeypatch.setattr(practice_route, "judge_practice_stats", fail_if_called)

        app = FastAPI()
        app.state.settings = Settings(_env_file=None)
        app.include_router(practice_route.router)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/api/practice/judge",
                params={"court": COURT, "year_from": 2024, "year_to": 2020},
            )

        assert response.status_code == 422
