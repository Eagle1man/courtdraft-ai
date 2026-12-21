"""Замена PII стабильными токенами и fail-closed проверка исходящего текста."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from typing import Any

from .detector import detect, fingerprint, token_label
from .models import Detection, MaskingError, MaskingPolicy, MaskingResult, PIIFinding


class TokenAllocator:
    """Единый реестр токенов для всех частей одного документа."""

    def __init__(self) -> None:
        self._tokens: dict[tuple[str, str], str] = {}
        self._counters: dict[str, int] = {}

    def token_for(self, category: str, mark: str) -> str:
        key = (category, mark)
        if key not in self._tokens:
            self._counters[category] = self._counters.get(category, 0) + 1
            self._tokens[key] = f"<{token_label(category)}{self._counters[category]}>"
        return self._tokens[key]


def _finding_id(detection: Detection, secret: str, location: Mapping[str, Any]) -> str:
    payload = json.dumps(
        {
            "category": detection.category,
            "fingerprint": fingerprint(detection.value, secret),
            "location": dict(location),
            "start": detection.start,
            "end": detection.end,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def mask_text(
    text: str,
    *,
    policy: MaskingPolicy | None = None,
    known_names: Iterable[str] = (),
    secret: str = "change-me-in-production",  # noqa: S107
    base_location: Mapping[str, Any] | None = None,
    allocator: TokenAllocator | None = None,
    max_passes: int = 1,
) -> MaskingResult:
    """Заменить найденные PII токенами и проверить остаточные совпадения.

    ``max_passes > 1`` полезен для длинных текстов: после первой замены
    соседние токены иногда образуют новое совпадение, которое детектор
    видит как ФИО. Повтор прохода убирает его, а итоговая проверка всё равно
    fail-closed.
    """
    if max_passes < 1:
        raise ValueError("max_passes должен быть не меньше 1")

    active = policy or MaskingPolicy()
    names = tuple(known_names)
    registry = allocator or TokenAllocator()
    public: list[PIIFinding] = []
    all_detections: list[Detection] = []
    masked = text

    for _ in range(max_passes):
        detections = detect(masked, policy=active, known_names=names, secret=secret)
        if not detections:
            break
        all_detections.extend(detections)
        replacements: list[tuple[int, int, str]] = []
        for detection in detections:
            mark = fingerprint(detection.value, secret)
            token = registry.token_for(detection.category, mark)
            location = dict(base_location or {})
            location.update(detection.location)
            public.append(
                PIIFinding(
                    id=_finding_id(detection, secret, location),
                    category=detection.category,
                    token=token,
                    fingerprint=mark,
                    confidence=detection.confidence,
                    start=detection.start,
                    end=detection.end,
                    location=location,
                    context=f"…{token}…",
                    requires_review=detection.confidence < 0.95,
                )
            )
            replacements.append((detection.start, detection.end, token))
        for start, end, token in sorted(replacements, reverse=True):
            masked = masked[:start] + token + masked[end:]

    residual = detect(masked, policy=active, known_names=names, secret=secret)
    if residual:
        raise MaskingError(
            "После замены остались распознаваемые персональные данные; "
            "текст не будет сохранён."
        )
    return MaskingResult(
        text=masked,
        findings=tuple(public),
        residual=(),
        detections=tuple(all_detections),
    )


def assert_external_safe(
    text: str,
    *,
    policy: MaskingPolicy | None = None,
    known_names: Iterable[str] = (),
    secret: str = "change-me-in-production",  # noqa: S107
    metadata: Mapping[str, Any] | None = None,
) -> None:
    """Запретить внешнюю отправку, если в тексте остались распознаваемые PII.

    ``metadata`` принимается для совместимости с LLMRequest и аудита, но не
    отключает проверку: подтверждение человека не делает сырые персональные
    данные безопасными для облачной модели.
    """

    del metadata
    detections = detect(
        text,
        policy=policy or MaskingPolicy(),
        known_names=known_names,
        secret=secret,
    )
    if detections:
        categories = ", ".join(sorted({item.category for item in detections}))
        raise MaskingError(
            "Внешняя отправка заблокирована: обнаружены персональные данные "
            f"({categories}). Сначала примените маскирование и проверьте отчёт."
        )
