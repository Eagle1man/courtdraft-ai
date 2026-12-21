"""CLI ручной проверки FAV-кластеров.

Читает связи из append-only хранилища, показывает карточки и записывает
решения ревьюера как ReviewEvent. JSON руками не редактируется.
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

# Скрипт запускают из backend/ как `python scripts/fav_review.py ...`,
# поэтому корень backend добавляем в sys.path для импорта пакета app.
_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.fav.review import ReviewCard, apply_review, blind_mask, build_cards  # noqa: E402
from app.fav.schema import ReviewAction  # noqa: E402
from app.fav.store import FavStore  # noqa: E402


def _configure_stdio() -> None:
    """Не падать на символах, которые консоль Windows не умеет показывать."""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name)
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Ручная проверка FAV-кластеров из терминала.",
    )
    parser.add_argument("--store", required=True, help="Каталог хранилища FAV")
    parser.add_argument("--case", dest="case_id", help="Фильтр по case_id")
    parser.add_argument(
        "--blind",
        action="store_true",
        help="Скрыть статус и score перед проверкой",
    )
    parser.add_argument(
        "--apply",
        dest="apply_spec",
        help="Действие в формате <cluster_id>:<ACTION>",
    )
    parser.add_argument("--actor", help="Кто выполняет действие")
    parser.add_argument("--reason", default="", help="Причина решения")
    return parser


def _load_cards(store: FavStore, case_id: str | None, blind: bool) -> list[ReviewCard]:
    cards = build_cards(store.links())
    if case_id is not None:
        cards = [card for card in cards if card.case_id == case_id]
    if blind:
        cards = blind_mask(cards)
    return cards


def _print_cards(cards: list[ReviewCard]) -> None:
    print("cluster_id | status | mentions | score")
    for card in cards:
        mentions = ",".join(card.mentions)
        score = "" if card.score is None else str(card.score)
        status = card.status.value
        print(f"{card.cluster_id} | {status} | {mentions} | {score}")


def _parse_apply_spec(apply_spec: str) -> tuple[str, str]:
    cluster_id, sep, action_raw = apply_spec.rpartition(":")
    if not sep or not cluster_id or not action_raw:
        raise ValueError("Формат --apply: <cluster_id>:<ACTION>")
    return cluster_id, action_raw


def _resolve_action(action_raw: str) -> ReviewAction | None:
    try:
        return ReviewAction(action_raw)
    except ValueError:
        return None


def _handle_apply(store: FavStore, args: argparse.Namespace) -> int:
    if not args.actor:
        print("Для --apply требуется --actor", file=sys.stderr)
        return 2

    try:
        cluster_id, action_raw = _parse_apply_spec(args.apply_spec)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    action = _resolve_action(action_raw)
    if action is None:
        allowed = ", ".join(item.value for item in ReviewAction)
        print(
            f"Неверный ACTION: {action_raw}. Допустимые: {allowed}",
            file=sys.stderr,
        )
        return 2

    cards = build_cards(store.links())
    if args.case_id is not None:
        cards = [card for card in cards if card.case_id == args.case_id]
    card = next((item for item in cards if item.cluster_id == cluster_id), None)
    if card is None:
        print(f"Кластер не найден: {cluster_id}", file=sys.stderr)
        return 2

    event = apply_review(
        card,
        action,
        actor=args.actor,
        reason=args.reason,
        store=store,
        now=datetime.now(UTC),
    )
    print(f"Записано: {event.review_id}")
    return 0


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = _build_parser()
    args = parser.parse_args(argv)

    store = FavStore(Path(args.store))

    if args.apply_spec is not None:
        return _handle_apply(store, args)

    cards = _load_cards(store, args.case_id, args.blind)
    if not cards:
        print("Нет кластеров для проверки")
        return 0
    _print_cards(cards)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
