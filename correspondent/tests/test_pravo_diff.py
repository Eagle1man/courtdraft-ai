"""Якорный диф: нормализация, три исхода, даты вступления, hash-цепочка."""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path

from db import connect
from pravo_diff import (
    DiffResult,
    anchor_hash,
    collect_fragments,
    compare_norm,
    diff_run,
    extract_mentioned_articles,
    norm_status,
    normalize,
    parse_effective_date,
    seed_norm,
    verify_chain,
)
from tests.helpers import read_fixture

PUBLISHED = date(2026, 8, 1)
NOW = datetime(2026, 8, 1, 12, tzinfo=UTC)
SOURCE = "https://pravo.gov.ru/document/0001202608010001"


def _codex(name: str) -> str:
    return read_fixture(name)


def _seed_all(db_path: Path, text: str) -> None:
    for article, fragment in collect_fragments(text).items():
        seed_norm(
            db_path,
            article=article,
            code="УПК",
            fragment=fragment,
            published_date=date(2018, 10, 30),
            in_force_from=date(2018, 10, 30),
            source_url="https://pravo.gov.ru/document/0001201810300001",
        )


def _run(
    db_path: Path,
    text: str,
    *,
    run_id: str,
    amendment: str | None = None,
    published: date = PUBLISHED,
) -> DiffResult:
    return diff_run(
        db_path,
        text,
        published,
        SOURCE,
        run_id,
        code="УПК",
        amendment_text=amendment,
        now=NOW,
    )


def _editions(db_path: Path, ref: str) -> list[sqlite3.Row]:
    with connect(db_path) as connection:
        return connection.execute(
            "SELECT e.anchor_hash, e.status, e.in_force_from, e.published_date "
            "FROM norm_editions e JOIN norms n ON n.norm_id = e.norm_id "
            "WHERE n.ref = ? ORDER BY e.edition_id",
            (ref,),
        ).fetchall()


def test_normalize_removes_layout_noise() -> None:
    clean = _codex("upk_v1.txt")
    noisy = "\r\n".join(line + "   " for line in clean.split("\n"))
    noisy = noisy.replace(" ", "\u00a0").replace("—", "–")

    assert normalize(noisy) == normalize(clean)
    assert anchor_hash(noisy) == anchor_hash(clean)


def test_article_fragments_respect_boundaries() -> None:
    fragments = collect_fragments(_codex("upk_v1.txt"))
    assert set(fragments) == {"75", "76", "199"}
    assert fragments["76"].startswith("Статья 76")
    assert "Статья 199" not in fragments["76"]
    assert fragments["199"].startswith("Статья 199")


def test_collect_fragments_prefers_body_over_table_of_contents() -> None:
    text = (
        "Статья 75. Недопустимые доказательства .......... 12\n"
        "\n"
        "Статья 75. Недопустимые доказательства\n"
        "1. Доказательства, полученные с нарушением требований настоящего Кодекса,\n"
        "являются недопустимыми.\n"
    )
    fragments = collect_fragments(text)
    assert fragments["75"].endswith("являются недопустимыми.")


def test_formatting_noise_creates_no_editions(db_path: Path) -> None:
    clean = _codex("upk_v1.txt")
    _seed_all(db_path, clean)
    noisy = clean.replace("\n", "\r\n").replace(" ", "\u00a0").replace("  ", " ")

    result = _run(db_path, noisy, run_id="run-noise")

    assert result.changed == []
    assert len(result.unchanged) == 3
    assert result.revoked == []
    assert len(_editions(db_path, "ст. 75 УПК")) == 1


def test_changed_article_gets_new_edition_with_effective_date(db_path: Path) -> None:
    _seed_all(db_path, _codex("upk_v1.txt"))
    amendment = _codex("amendment_fixed_date.txt")

    result = _run(
        db_path,
        _codex("upk_v3_changed.txt"),
        run_id="run-changed",
        amendment=amendment,
    )

    assert [item.ref for item in result.changed] == ["ст. 75 УПК"]
    changed = result.changed[0]
    assert changed.in_force_from == date(2026, 9, 1)
    assert changed.effective_unknown is False
    assert set(result.unchanged) == {"ст. 76 УПК", "ст. 199 УПК"}
    assert len(_editions(db_path, "ст. 75 УПК")) == 2


def test_reissue_keeps_untouched_articles_at_one_edition(db_path: Path) -> None:
    _seed_all(db_path, _codex("upk_v1.txt"))
    _run(db_path, _codex("upk_v3_changed.txt"), run_id="run-reissue")

    assert len(_editions(db_path, "ст. 75 УПК")) == 2
    assert len(_editions(db_path, "ст. 76 УПК")) == 1
    assert len(_editions(db_path, "ст. 199 УПК")) == 1
    statuses = [str(row["status"]) for row in _editions(db_path, "ст. 75 УПК")]
    assert statuses == ["superseded", "current"]


def test_revoked_article_marks_norm(db_path: Path) -> None:
    _seed_all(db_path, _codex("upk_v1.txt"))

    result = _run(db_path, _codex("upk_v4_revoked.txt"), run_id="run-revoked")

    assert result.revoked == ["ст. 76 УПК"]
    assert norm_status(db_path, "ст. 76 УПК") == "norm_revoked"
    assert norm_status(db_path, "ст. 75 УПК") == "active"


def test_mass_revocation_is_blocked_by_coverage_floor(db_path: Path) -> None:
    fragments = collect_fragments(_codex("upk_v1.txt"))
    _seed_all(db_path, _codex("upk_v1.txt"))
    truncated = fragments["75"]

    result = _run(db_path, truncated, run_id="run-truncated")

    assert result.revoked == []
    assert any("покрытие документа" in error for error in result.errors)
    assert norm_status(db_path, "ст. 76 УПК") == "active"


def test_unknown_effective_date_is_flagged_not_guessed(db_path: Path) -> None:
    _seed_all(db_path, _codex("upk_v1.txt"))

    result = _run(
        db_path,
        _codex("upk_v3_changed.txt"),
        run_id="run-unknown",
        amendment=_codex("amendment_unknown.txt"),
    )

    changed = result.changed[0]
    assert changed.effective_unknown is True
    assert changed.in_force_from is None
    assert _editions(db_path, "ст. 75 УПК")[1]["in_force_from"] is None


def test_effective_date_before_publication_is_treated_as_unknown(db_path: Path) -> None:
    _seed_all(db_path, _codex("upk_v1.txt"))
    amendment = "Настоящий Федеральный закон вступает в силу с 1 января 2026 года."

    result = _run(
        db_path,
        _codex("upk_v3_changed.txt"),
        run_id="run-early",
        amendment=amendment,
    )

    assert result.changed[0].in_force_from is None
    assert any("раньше публикации" in error for error in result.errors)


def test_effective_date_rule_days_after_publication() -> None:
    parsed = parse_effective_date(_codex("amendment_days.txt"), PUBLISHED)
    assert parsed.rule == "days_after_publication"
    assert parsed.in_force_from == date(2026, 8, 11)


def test_effective_date_rule_fixed_date() -> None:
    parsed = parse_effective_date(_codex("amendment_fixed_date.txt"), PUBLISHED)
    assert parsed.rule == "fixed_date"
    assert parsed.in_force_from == date(2026, 9, 1)


def test_effective_date_rule_publication_day() -> None:
    parsed = parse_effective_date(_codex("amendment_publication_day.txt"), PUBLISHED)
    assert parsed.rule == "publication_day"
    assert parsed.in_force_from == PUBLISHED


def test_effective_date_unknown_when_rule_missing() -> None:
    parsed = parse_effective_date(_codex("amendment_unknown.txt"), PUBLISHED)
    assert parsed.rule == "unknown"
    assert parsed.in_force_from is None


def test_hash_chain_verifies_and_detects_tampering(db_path: Path) -> None:
    _seed_all(db_path, _codex("upk_v1.txt"))
    first = _run(db_path, _codex("upk_v1.txt"), run_id="run-1")
    second = _run(db_path, _codex("upk_v3_changed.txt"), run_id="run-2")

    assert first.prev_run_hash == ""
    assert second.prev_run_hash == first.run_hash
    assert verify_chain(db_path).ok is True
    assert verify_chain(db_path).checked_runs == 2

    with connect(db_path) as connection:
        connection.execute(
            "UPDATE diff_log SET changed_norms_json = changed_norms_json || ' ' "
            "WHERE run_id = 'run-1'"
        )

    broken = verify_chain(db_path)
    assert broken.ok is False
    assert broken.broken_run_id == "run-1"


def test_repeated_run_is_unchanged(db_path: Path) -> None:
    _seed_all(db_path, _codex("upk_v1.txt"))
    _run(db_path, _codex("upk_v1.txt"), run_id="run-1")

    repeated = _run(db_path, _codex("upk_v1.txt"), run_id="run-2")

    assert repeated.changed == []
    assert repeated.revoked == []
    assert verify_chain(db_path).ok is True


def test_diff_run_writes_event_log(db_path: Path) -> None:
    _seed_all(db_path, _codex("upk_v1.txt"))
    _run(db_path, _codex("upk_v1.txt"), run_id="run-1")

    with connect(db_path) as connection:
        rows = connection.execute("SELECT kind FROM events WHERE run_id = 'run-1'").fetchall()

    assert [str(row["kind"]) for row in rows] == ["diff_run"]


def test_amendment_marks_mentioned_article_pending_check(db_path: Path) -> None:
    _seed_all(db_path, _codex("upk_v1.txt"))
    amendment = "Статья 1. Внести изменения: статью 199 изложить в новой редакции."

    result = _run(db_path, _codex("upk_v1.txt"), run_id="run-pending", amendment=amendment)

    assert result.pending_check == ["ст. 199 УПК"]
    assert norm_status(db_path, "ст. 199 УПК") == "pending_check"


def test_mentioned_articles_are_rendered_as_refs() -> None:
    refs = extract_mentioned_articles(
        "Дополнить статьёй 199.1 и изменить статью 75.",
        code="УПК",
    )
    assert refs == ["ст. 75 УПК", "ст. 199.1 УПК"]


def test_compare_norm_reports_unchanged(db_path: Path) -> None:
    _seed_all(db_path, _codex("upk_v1.txt"))

    result = compare_norm(db_path, "ст. 75 УПК", date(2026, 3, 14))

    assert result.status == "unchanged_since_2026-03-14"
    assert result.current_edition is not None
    assert result.current_edition.anchor_hash == anchor_hash(
        collect_fragments(_codex("upk_v1.txt"))["75"]
    )


def test_compare_norm_reports_change_after_date(db_path: Path) -> None:
    _seed_all(db_path, _codex("upk_v1.txt"))
    _run(
        db_path,
        _codex("upk_v3_changed.txt"),
        run_id="run-changed",
        amendment=_codex("amendment_fixed_date.txt"),
    )

    result = compare_norm(db_path, "ст. 75 УПК", date(2026, 3, 14))

    assert result.status == "changed_after_2026-03-14"
    assert result.change_date == date(2026, 9, 1)


def test_compare_norm_keeps_unknown_effective_date(db_path: Path) -> None:
    seed_norm(
        db_path,
        article="75",
        code="УПК",
        fragment="Статья 75. Недопустимые доказательства\n1. Текст.",
        published_date=date(2026, 8, 1),
        in_force_from=None,
    )

    result = compare_norm(db_path, "ст. 75 УПК", date(2026, 3, 14))

    assert result.status == "unknown"
    assert result.flag == "effective_unknown"


def test_compare_norm_reports_revoked_and_missing(db_path: Path) -> None:
    _seed_all(db_path, _codex("upk_v1.txt"))
    _run(db_path, _codex("upk_v4_revoked.txt"), run_id="run-revoked")

    assert compare_norm(db_path, "ст. 76 УПК", date(2026, 3, 14)).status == "revoked"
    assert compare_norm(db_path, "ст. 105 УК", date(2026, 3, 14)).status == "no_registry_entry"
