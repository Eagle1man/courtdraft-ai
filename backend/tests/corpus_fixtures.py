"""Синтетические фикстуры импортёра корпуса.

Никаких реальных материалов дел и выгрузок: только придуманные тексты
для проверки разбора, классификации и гейтов.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.corpus.pipeline import ImportOptions

MASK_SECRET = "corpus-test-secret-very-long-0123456789"
FIXED_NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)

UK_TEXT = (
    "1. Убийство, то есть умышленное причинение смерти другому человеку, "
    "наказывается лишением свободы на срок от шести до пятнадцати лет."
)
UPK_TEXT = (
    "1. Уголовное судопроизводство осуществляется только судом. "
    "2. Никто не может быть признан виновным без приговора суда."
)

PRACTICE_TEXT = (
    "Именем Российской Федерации\n"
    "12 марта 2026 года Ленинский районный суд г. Казани решил:\n"
    "УСТАНОВИЛ: гражданин Иванов Иван Иванович обратился в суд. "
    "Дело № 1-245/2026 рассмотрено в открытом судебном заседании.\n"
    "РЕШИЛ: в удовлетворении требования отказать."
)

CODEX_TEXT = (
    "Уголовный кодекс Российской Федерации\n"
    "Часть особенная\n"
    "Статья 105. Убийство\n"
    "1. Убийство, то есть умышленное причинение смерти другому человеку, "
    "наказывается лишением свободы.\n"
    "Статья 106. Убийство матерью новорожденного ребенка\n"
    "Убийство матерью новорожденного ребенка наказывается лишением свободы "
    "на срок от пяти до пятнадцати лет."
)


def license_data(
    *,
    machine: bool = True,
    training: bool = True,
    redistribution: bool = False,
    **extra: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "holder": "Тестовая организация",
        "document": "Договор № 1 от 27.11.2026",
        "granted_at": "2026-11-27",
        "allows_machine_processing": machine,
        "allows_ml_training": training,
        "allows_redistribution": redistribution,
        "scope": ["УК РФ", "УПК РФ"],
        "notes": "Синтетическое основание для тестов",
    }
    payload.update(extra)
    return payload


def write_license(tmp_path: Path, **kwargs: Any) -> Path:
    path = tmp_path / "corpus_license.json"
    path.write_text(
        json.dumps(license_data(**kwargs), ensure_ascii=False),
        encoding="utf-8",
    )
    return path


def norm_record(
    *,
    article: str = "105",
    title: str = "Убийство",
    text: str = UK_TEXT,
    code: str = "УК",
    effective_from: str = "1997-01-01",
    effective_to: str = "",
    edition: str = "",
) -> dict[str, Any]:
    return {
        "kind": "law",
        "code": code,
        "article": article,
        "title": title,
        "text": text,
        "effective_from": effective_from,
        "effective_to": effective_to,
        "edition": edition,
    }


def practice_record(**extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "kind": "practice",
        "case_number": "1-245/2026",
        "court": "Ленинский районный суд г. Казани",
        "decision_date": "12.03.2026",
        "text": PRACTICE_TEXT,
    }
    payload.update(extra)
    return payload


def write_json(tmp_path: Path, name: str, payload: Any) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def options_for(
    tmp_path: Path,
    inputs: list[Path],
    *,
    license_path: Path | None = None,
    no_license: bool = False,
    **kwargs: Any,
) -> ImportOptions:
    return ImportOptions(
        inputs=tuple(inputs),
        license_path=None if no_license else (license_path or write_license(tmp_path)),
        output_dir=tmp_path / "out",
        mask_secret=MASK_SECRET,
        now=FIXED_NOW,
        **kwargs,
    )
