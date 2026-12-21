from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from app.fav.schema import DecisionMethod, EventLink, LinkStatus, ReviewAction
from app.fav.store import FavStore
from scripts.fav_review import main


def _dt(hour: int = 10) -> datetime:
    return datetime(2026, 1, 1, hour, tzinfo=UTC)


def _link(
    *,
    link_id: str,
    case_id: str = "case-1",
    case_family_id: str = "family-1",
    event_id: str = "cluster-1",
    mention_id: str = "m-1",
    status: LinkStatus = LinkStatus.LINK_PROPOSED,
    method: DecisionMethod = DecisionMethod.PROBABILISTIC,
    score: float | None = 0.9,
    policy_version: str = "p1",
    decided_by: str | None = None,
    decided_at: datetime | None = None,
) -> EventLink:
    # Подтверждённая связь требует автора решения; тесты задают это явно.
    if status is LinkStatus.LINK_CONFIRMED:
        decided_by = decided_by or "reviewer"
        decided_at = decided_at or _dt()
    # Невероятностные методы в этих тестах не нуждаются в policy_version.
    if method is not DecisionMethod.PROBABILISTIC:
        policy_version = ""
    return EventLink(
        link_id=link_id,
        case_id=case_id,
        case_family_id=case_family_id,
        event_id=event_id,
        mention_id=mention_id,
        status=status,
        method=method,
        score=score,
        policy_version=policy_version,
        rationale="test",
        decided_by=decided_by,
        decided_at=decided_at,
        created_at=_dt(),
    )


def _seed_store(tmp_path: Path, links: list[EventLink]) -> Path:
    store = FavStore(tmp_path)
    for link in links:
        store.append_link(link)
    return tmp_path


def test_empty_store_returns_zero_and_message(tmp_path: Path, capsys) -> None:
    code = main(["--store", str(tmp_path)])

    captured = capsys.readouterr()
    assert code == 0
    assert "Нет кластеров для проверки" in captured.out


def test_cards_print_cluster_id(tmp_path: Path, capsys) -> None:
    _seed_store(tmp_path, [_link(link_id="l1", event_id="cluster-42")])

    code = main(["--store", str(tmp_path)])

    captured = capsys.readouterr()
    assert code == 0
    assert "cluster-42" in captured.out
    assert "cluster_id | status | mentions | score" in captured.out


def test_blind_hides_status(tmp_path: Path, capsys) -> None:
    _seed_store(
        tmp_path,
        [_link(link_id="l1", status=LinkStatus.LINK_PROPOSED, score=0.8)],
    )

    code = main(["--store", str(tmp_path), "--blind"])

    captured = capsys.readouterr()
    assert code == 0
    assert "LINK_PROPOSED" not in captured.out
    assert "LINK_UNRESOLVED" in captured.out


def test_apply_writes_review_event(tmp_path: Path, capsys) -> None:
    _seed_store(tmp_path, [_link(link_id="l1", event_id="cluster-1")])

    code = main(
        [
            "--store",
            str(tmp_path),
            "--apply",
            "cluster-1:CONFIRM",
            "--actor",
            "alice",
        ]
    )

    captured = capsys.readouterr()
    assert code == 0
    assert "Записано:" in captured.out
    reviews = FavStore(tmp_path).reviews()
    assert len(reviews) == 1
    assert reviews[0].action is ReviewAction.CONFIRM
    assert reviews[0].actor == "alice"


def test_apply_unknown_cluster_returns_2(tmp_path: Path, capsys) -> None:
    _seed_store(tmp_path, [_link(link_id="l1", event_id="cluster-1")])

    code = main(
        [
            "--store",
            str(tmp_path),
            "--apply",
            "missing:CONFIRM",
            "--actor",
            "alice",
        ]
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "не найден" in captured.err.lower() or "не найден" in captured.out.lower()


def test_apply_invalid_action_returns_2(tmp_path: Path, capsys) -> None:
    _seed_store(tmp_path, [_link(link_id="l1", event_id="cluster-1")])

    code = main(
        [
            "--store",
            str(tmp_path),
            "--apply",
            "cluster-1:BAD_ACTION",
            "--actor",
            "alice",
        ]
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "Неверный ACTION" in captured.err or "Неверный ACTION" in captured.out


def test_case_filter_limits_cards(tmp_path: Path, capsys) -> None:
    _seed_store(
        tmp_path,
        [
            _link(link_id="l1", case_id="case-a", event_id="cluster-a"),
            _link(link_id="l2", case_id="case-b", event_id="cluster-b"),
        ],
    )

    code = main(["--store", str(tmp_path), "--case", "case-a"])

    captured = capsys.readouterr()
    assert code == 0
    assert "cluster-a" in captured.out
    assert "cluster-b" not in captured.out


def test_repeated_apply_appends_second_event(tmp_path: Path) -> None:
    _seed_store(tmp_path, [_link(link_id="l1", event_id="cluster-1")])
    args = [
        "--store",
        str(tmp_path),
        "--apply",
        "cluster-1:CONFIRM",
        "--actor",
        "alice",
    ]

    first = main(args)
    second = main(args)

    assert first == 0
    assert second == 0
    reviews = FavStore(tmp_path).reviews()
    assert len(reviews) == 2
    assert reviews[0].review_id != reviews[1].review_id


def test_reason_is_stored_in_review_event(tmp_path: Path) -> None:
    _seed_store(tmp_path, [_link(link_id="l1", event_id="cluster-1")])

    code = main(
        [
            "--store",
            str(tmp_path),
            "--apply",
            "cluster-1:REJECT",
            "--actor",
            "alice",
            "--reason",
            "недостаточно данных",
        ]
    )

    assert code == 0
    reviews = FavStore(tmp_path).reviews()
    assert len(reviews) == 1
    assert reviews[0].reason == "недостаточно данных"
