"""Метрики FAV: где конвейер теряет факты, а не только итоговое качество."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from math import log

from pydantic import BaseModel, ConfigDict


class _FrozenModel(BaseModel):
    """Базовая модель метрик: неизменяемая, без лишних полей."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class StageRecall(_FrozenModel):
    """Покрытие gold-фактов по этапам конвейера."""

    candidate: float  # доля gold-фактов, попавших в пул кандидатов
    selected: float  # доля gold-фактов, прошедших отбор
    end_to_end: float  # доля gold-фактов в финальном ответе
    facts_total: int  # сколько gold-фактов всего


class MergeQuality(_FrozenModel):
    """Качество склейки/разделения упоминаний в кластеры."""

    vfs: float  # variation of information-ish: 0 = идеально
    mfr: float  # merge false rate: доля ложных склеек
    over_merge: int
    under_merge: int


def _ratio(hits: int, total: int) -> float:
    if total == 0:
        return 0.0
    return hits / total


def stage_recall(
    gold_ids: Sequence[str],
    candidate_ids: Sequence[str],
    selected_ids: Sequence[str],
    final_ids: Sequence[str],
) -> StageRecall:
    """Считает recall gold-фактов на трёх этапах конвейера.

    Пустой gold -> все доли 0.0, facts_total=0 (без деления на ноль).
    """
    gold = list(gold_ids)
    total = len(gold)
    if total == 0:
        return StageRecall(candidate=0.0, selected=0.0, end_to_end=0.0, facts_total=0)

    candidate_set = set(candidate_ids)
    selected_set = set(selected_ids)
    final_set = set(final_ids)

    candidate_hits = sum(1 for gid in gold if gid in candidate_set)
    selected_hits = sum(1 for gid in gold if gid in selected_set)
    final_hits = sum(1 for gid in gold if gid in final_set)

    return StageRecall(
        candidate=_ratio(candidate_hits, total),
        selected=_ratio(selected_hits, total),
        end_to_end=_ratio(final_hits, total),
        facts_total=total,
    )


def _normalize_partition(
    partition: Mapping[str, Sequence[str]], universe: Sequence[str]
) -> dict[str, str]:
    """Строит отображение mention -> cluster_id для заданной вселенной.

    Упоминания из universe, отсутствующие в разбиении, становятся синглетонами,
    чтобы pair-counting и энтропия считались на одном и том же множестве.
    """
    mention_to_cluster: dict[str, str] = {}
    for cluster_id, mentions in partition.items():
        for mention in mentions:
            # Первое вхождение определяет кластер; дубликаты в данных игнорируем,
            # чтобы не ломать разбиение.
            if mention not in mention_to_cluster:
                mention_to_cluster[mention] = str(cluster_id)

    for mention in universe:
        if mention not in mention_to_cluster:
            mention_to_cluster[mention] = f"__singleton__:{mention}"
    return mention_to_cluster


def _universe(
    predicted: Mapping[str, Sequence[str]], gold: Mapping[str, Sequence[str]]
) -> list[str]:
    seen: set[str] = set()
    items: list[str] = []
    for partition in (predicted, gold):
        for mentions in partition.values():
            for mention in mentions:
                if mention not in seen:
                    seen.add(mention)
                    items.append(mention)
    return items


def _pair_counts(
    predicted: Mapping[str, Sequence[str]], gold: Mapping[str, Sequence[str]]
) -> tuple[int, int, int]:
    """Возвращает (over_merge, under_merge, n)."""
    universe = _universe(predicted, gold)
    n = len(universe)
    if n < 2:
        return 0, 0, n

    pred_map = _normalize_partition(predicted, universe)
    gold_map = _normalize_partition(gold, universe)

    over_merge = 0
    under_merge = 0
    for i in range(n):
        left = universe[i]
        for j in range(i + 1, n):
            right = universe[j]
            same_pred = pred_map[left] == pred_map[right]
            same_gold = gold_map[left] == gold_map[right]
            if same_pred and not same_gold:
                over_merge += 1
            elif (not same_pred) and same_gold:
                under_merge += 1
    return over_merge, under_merge, n


def merge_quality(
    predicted: Mapping[str, Sequence[str]], gold: Mapping[str, Sequence[str]]
) -> MergeQuality:
    """Считает качество разбиения упоминаний на кластеры."""
    over_merge, under_merge, _ = _pair_counts(predicted, gold)
    denom = over_merge + under_merge
    mfr = over_merge / denom if denom > 0 else 0.0
    return MergeQuality(
        vfs=vfs(predicted, gold),
        mfr=mfr,
        over_merge=over_merge,
        under_merge=under_merge,
    )


def cluster_loss(
    predicted: Mapping[str, Sequence[str]],
    gold: Mapping[str, Sequence[str]],
    *,
    over_merge_cost: float = 10.0,
    under_merge_cost: float = 1.0,
    review_cost: float = 2.0,
) -> float:
    """Стоимость ошибок разбиения с фиксированной стоимостью одной проверки."""
    over_merge, under_merge, _ = _pair_counts(predicted, gold)
    return over_merge * over_merge_cost + under_merge * under_merge_cost + review_cost


def _cluster_sizes(partition: Mapping[str, Sequence[str]], universe: Sequence[str]) -> list[int]:
    mapping = _normalize_partition(partition, universe)
    sizes: dict[str, int] = {}
    for mention in universe:
        cluster_id = mapping[mention]
        sizes[cluster_id] = sizes.get(cluster_id, 0) + 1
    return list(sizes.values())


def _entropy(sizes: Sequence[int], n: int) -> float:
    total = 0.0
    for size in sizes:
        if size <= 0:
            continue
        p = size / n
        total -= p * log(p)
    return total


def _intersection_sizes(
    predicted: Mapping[str, Sequence[str]],
    gold: Mapping[str, Sequence[str]],
    universe: Sequence[str],
) -> list[int]:
    pred_map = _normalize_partition(predicted, universe)
    gold_map = _normalize_partition(gold, universe)
    counts: dict[tuple[str, str], int] = {}
    for mention in universe:
        key = (pred_map[mention], gold_map[mention])
        counts[key] = counts.get(key, 0) + 1
    return list(counts.values())


def vfs(predicted: Mapping[str, Sequence[str]], gold: Mapping[str, Sequence[str]]) -> float:
    """Нормированная Variation of Information между двумя разбиениями.

    Одинаковые разбиения -> 0.0. Нормировка на log(n), n<2 -> 0.0.
    """
    universe = _universe(predicted, gold)
    n = len(universe)
    if n < 2:
        return 0.0

    h_pred = _entropy(_cluster_sizes(predicted, universe), n)
    h_gold = _entropy(_cluster_sizes(gold, universe), n)
    h_joint = _entropy(_intersection_sizes(predicted, gold, universe), n)
    mutual_info = h_pred + h_gold - h_joint
    vi = h_pred + h_gold - 2 * mutual_info
    # Численная защита от крошечных отрицательных значений из-за float-арифметики.
    vi = max(0.0, vi)
    norm = log(n)
    if norm == 0.0:
        return 0.0
    value = vi / norm
    # Ограничиваем сверху 1.0 на случай численного шума.
    return min(1.0, max(0.0, value))
