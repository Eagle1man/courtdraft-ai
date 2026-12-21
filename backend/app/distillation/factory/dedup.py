"""Дедупликация примеров CDTP: точные и почти-дубли."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict

from app.distillation.schema import TrainingExample

_WORD_RE = re.compile(r"[0-9a-zа-яё]+", re.IGNORECASE)


def example_fingerprint(example: TrainingExample) -> str:
    """SHA-256 канонического JSON: task_type + input + output."""
    payload = {
        "task_type": example.task_type.value,
        "input": example.input,
        "output": example.output,
    }
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _normalize_text(example: TrainingExample) -> str:
    # Сравниваем содержимое примера, а не метаданные учителя/статуса.
    raw = json.dumps(
        {
            "task_type": example.task_type.value,
            "input": example.input,
            "output": example.output,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    raw = raw.lower().replace("ё", "е")
    tokens = _WORD_RE.findall(raw)
    return " ".join(tokens)


def token_signature(example: TrainingExample, *, shingle: int = 5) -> frozenset[str]:
    """Нормализованный текст -> множество шинглов длиной `shingle` слов."""
    if shingle <= 0:
        raise ValueError("shingle должен быть положительным")
    tokens = _normalize_text(example).split()
    if not tokens:
        return frozenset()
    if len(tokens) < shingle:
        return frozenset({" ".join(tokens)})
    return frozenset(
        " ".join(tokens[i : i + shingle]) for i in range(len(tokens) - shingle + 1)
    )


def jaccard(left: frozenset[str], right: frozenset[str]) -> float:
    """Коэффициент Жаккара; 0.0, если оба множества пусты."""
    if not left and not right:
        return 0.0
    union = left | right
    if not union:
        return 0.0
    return len(left & right) / len(union)


class DuplicateGroup(BaseModel):  # frozen, extra="forbid"
    model_config = ConfigDict(extra="forbid", frozen=True)

    fingerprint: str
    example_ids: list[str]
    kind: str  # "EXACT" или "NEAR"
    similarity: float  # 1.0 для EXACT


def find_duplicates(
    examples: Sequence[TrainingExample],
    *,
    threshold: float = 0.9,
) -> list[DuplicateGroup]:
    """Найти группы точных и почти-дубликатов.

    Примеры не удаляются: возвращаются только группы. Одиночки не попадают
    в результат. O(n^2) на этапе NEAR допустим.
    """
    if not examples:
        return []

    # Сначала точные дубли по fingerprint.
    by_fingerprint: dict[str, list[TrainingExample]] = {}
    for example in examples:
        fp = example_fingerprint(example)
        by_fingerprint.setdefault(fp, []).append(example)

    groups: list[DuplicateGroup] = []
    # Представители для NEAR: одна запись на fingerprint-группу/одиночку.
    representatives: list[tuple[str, TrainingExample, list[str]]] = []

    for fp in sorted(by_fingerprint):
        bucket = by_fingerprint[fp]
        ids = sorted(example.example_id for example in bucket)
        representatives.append((fp, bucket[0], ids))
        if len(bucket) > 1:
            groups.append(
                DuplicateGroup(
                    fingerprint=fp,
                    example_ids=ids,
                    kind="EXACT",
                    similarity=1.0,
                )
            )

    # NEAR: сравниваем представителей разных fingerprint-групп.
    signatures = {fp: token_signature(rep) for fp, rep, _ids in representatives}
    seen_near: set[tuple[str, tuple[str, ...], float]] = set()
    for i in range(len(representatives)):
        fp_i, _rep_i, ids_i = representatives[i]
        sig_i = signatures[fp_i]
        for j in range(i + 1, len(representatives)):
            fp_j, _rep_j, ids_j = representatives[j]
            sim = jaccard(sig_i, signatures[fp_j])
            if sim >= threshold:
                pair_ids = tuple(sorted(set(ids_i) | set(ids_j)))
                pair_fp = min(fp_i, fp_j)
                key = (pair_fp, pair_ids, sim)
                if key in seen_near:
                    continue
                seen_near.add(key)
                groups.append(
                    DuplicateGroup(
                        fingerprint=pair_fp,
                        example_ids=list(pair_ids),
                        kind="NEAR",
                        similarity=sim,
                    )
                )

    groups.sort(key=lambda g: (g.kind, g.fingerprint, g.example_ids))
    return groups
