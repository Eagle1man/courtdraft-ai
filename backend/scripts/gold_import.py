"""Импорт экспорта разметки в gold-файлы.

Экспорт со страницы разметки превращается в проверяемый Gold JSONL.
Ошибки разметки собираются все сразу, чтобы разметчик видел весь список,
а не исправлял по одной и не пересобирал файл вслепую.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

# Запуск как `python scripts/gold_import.py ...` из backend/.
_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.fav.schema import GoldLink, GoldMention, LinkStatus, TextSpan  # noqa: E402
from scripts.gold_prepare import is_heading  # noqa: E402

SCHEMA_NAME = "gold-v1"
FACT_DECISIONS = {"FACT", "NO_FACT", "UNSURE"}
LINK_LABELS = {"SAME", "DIFFERENT", "UNSURE"}


def _configure_stdio() -> None:
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name)
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def load_export(path: Path) -> dict[str, object]:
    """Прочитать экспорт разметки. Ошибка формата — ValueError, не трейсбек."""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ValueError(f"файл не найден: {path}") from exc
    except OSError as exc:
        raise ValueError(f"не удалось прочитать файл {path}: {exc}") from exc

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"битый JSON в {path}: {exc.msg}") from exc

    if not isinstance(payload, dict):
        raise ValueError("экспорт должен быть JSON-объектом")

    if payload.get("schema") != SCHEMA_NAME:
        raise ValueError(
            f"ожидалась schema={SCHEMA_NAME!r}, получено {payload.get('schema')!r}"
        )
    return payload


def _extract_records(payload: dict[str, object]) -> list[object]:
    for key in ("items", "answers", "records", "pairs", "facts", "links"):
        value = payload.get(key)
        if isinstance(value, list):
            return value
    return []


def _item_label(record: dict[str, Any], key: str) -> str:
    value = record.get(key)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return "<без id>"


def _is_service_source(record: dict[str, object]) -> bool:
    """Служебные файлы (CONTROL.md) — не материал дела, их не размечают."""
    source = str(record.get("source_id", "")).strip().lower()
    return source.startswith("control")


def validate_facts(
    payload: dict[str, object] | Any,
    *,
    default_fact_type: str = "",
) -> tuple[list[dict[str, object]], list[str]]:
    """Проверить факты из экспорта. Возвращает годные записи и все проблемы.

    ``default_fact_type`` заполняет пустой тип только при явно заданном
    флаге: разметчик его не указал, и подставлять значение молча нельзя —
    иначе тип в Gold будет выдуман. Факт подстановки отмечается в записи.
    """
    if not isinstance(payload, dict):
        return [], ["payload должен быть объектом"]

    records = _extract_records(payload)
    problems: list[str] = []
    valid: list[dict[str, object]] = []
    seen: set[str] = set()

    for index, raw in enumerate(records):
        if not isinstance(raw, dict):
            problems.append(f"запись {index}: ожидается объект")
            continue

        item_id = raw.get("item_id")
        if not isinstance(item_id, str) or not item_id.strip():
            problems.append(f"запись {index}: item_id отсутствует или пустой")
            continue
        item_id = item_id.strip()

        if item_id in seen:
            problems.append(f"{item_id}: дублирующийся item_id")
            continue
        seen.add(item_id)

        decision = raw.get("decision")
        if decision not in FACT_DECISIONS:
            allowed = sorted(FACT_DECISIONS)
            problems.append(
                f"{item_id}: decision должен быть одним из {allowed}, получено {decision!r}"
            )
            continue

        if decision == "FACT":
            fact_type = raw.get("fact_type")
            missing_type = not isinstance(fact_type, str) or not fact_type.strip()
            if missing_type and not default_fact_type:
                problems.append(f"{item_id}: decision=FACT требует непустой fact_type")
                continue

        normalized = dict(raw)
        normalized["item_id"] = item_id
        if isinstance(normalized.get("fact_type"), str):
            normalized["fact_type"] = normalized["fact_type"].strip()
        if decision == "FACT" and not normalized.get("fact_type") and default_fact_type:
            normalized["fact_type"] = default_fact_type
            normalized["_defaulted_fact_type"] = True
        if _is_service_source(normalized):
            # CONTROL.md — эталонные значения, а не текст дела: разметка по
            # нему не является золотым упоминанием и не должна попадать в Gold.
            continue
        valid.append(normalized)

    return valid, problems


def validate_linking(payload: dict[str, object] | Any) -> tuple[list[dict[str, object]], list[str]]:
    """Проверить связывание из экспорта. Возвращает годные записи и все проблемы."""
    if not isinstance(payload, dict):
        return [], ["payload должен быть объектом"]

    records = _extract_records(payload)
    problems: list[str] = []
    valid: list[dict[str, object]] = []
    seen: set[str] = set()

    for index, raw in enumerate(records):
        if not isinstance(raw, dict):
            problems.append(f"запись {index}: ожидается объект")
            continue

        pair_id = raw.get("pair_id")
        if not isinstance(pair_id, str) or not pair_id.strip():
            problems.append(f"запись {index}: pair_id отсутствует или пустой")
            continue
        pair_id = pair_id.strip()

        if pair_id in seen:
            problems.append(f"{pair_id}: дублирующийся pair_id")
            continue
        seen.add(pair_id)

        label = raw.get("label")
        if label not in LINK_LABELS:
            problems.append(
                f"{pair_id}: label должен быть одним из {sorted(LINK_LABELS)}, получено {label!r}"
            )
            continue

        normalized = dict(raw)
        normalized["pair_id"] = pair_id
        valid.append(normalized)

    return valid, problems


def _span_dict(span: tuple[int, int, str]) -> dict[str, object]:
    start, end, quote = span
    return {"start": start, "end": end, "quote": quote}


_MONEY_RE = re.compile(
    r"(?P<rubles>\d[\d \u00a0]*)(?:[.,](?P<decimal>\d{1,2}))?"
    r"\s*(?:руб\w*\.?|р\.)"
    r"(?:\s*(?P<kopecks>\d{1,2})\s*коп\w*\.?)?",
    re.IGNORECASE,
)
_KOPECK_ONLY_RE = re.compile(r"(?P<kopecks>\d{1,3})\s*коп\w*\.?", re.IGNORECASE)
_PLAIN_AMOUNT_RE = re.compile(r"\d[\d \u00a0]*(?:[.,]\d{1,2})?")
_DOTTED_DATE_RE = re.compile(r"^(\d{1,2})[.](\d{1,2})[.](\d{4})$")


def _to_float(whole: str, decimal: str | None = None, kopecks: str | None = None) -> float:
    amount = float(re.sub(r"\D", "", whole))
    if decimal:
        amount += int(decimal) / 100
    if kopecks:
        amount += int(kopecks) / 100
    return round(amount, 2)


def _parse_amounts(value: object) -> list[float]:
    """Все суммы из поля разметчика, по порядку и без повторов.

    Разметчик пишет сумму как в документе: «7919 рублей 17 копеек, 72
    копеек и 400 рублей пошлины». Все эти величины — части одного факта, и
    каждая важна: по первой нельзя восстановить остальные. Поэтому список,
    а не одно число.
    """
    if value is None:
        return []
    if isinstance(value, (int, float)):
        return [float(value)]
    text = str(value).replace("\u00a0", " ").strip()
    if not text:
        return []

    found: list[tuple[int, float]] = []
    money_spans: list[tuple[int, int]] = []
    for match in _MONEY_RE.finditer(text):
        whole = re.sub(r"\D", "", match.group("rubles"))
        if not whole:
            continue
        found.append(
            (
                match.start(),
                _to_float(whole, match.group("decimal"), match.group("kopecks")),
            )
        )
        money_spans.append(match.span())
    # «в размере 72 копеек» — сумма без слова «рублей». Пропускаем те
    # совпадения, что уже вошли в денежное выражение целиком.
    for match in _KOPECK_ONLY_RE.finditer(text):
        if any(start <= match.start() < end for start, end in money_spans):
            continue
        found.append((match.start(), round(int(match.group("kopecks")) / 100, 2)))
    if found:
        found.sort(key=lambda pair: pair[0])
        return _unique([amount for _, amount in found])

    # Сумма без слов: «11107,84», «250 000».
    for match in _PLAIN_AMOUNT_RE.finditer(text):
        raw = match.group(0).replace(" ", "").replace(",", ".")
        try:
            found.append((match.start(), float(raw)))
        except ValueError:
            continue
    return _unique([amount for _, amount in found])


def _unique(values: list[float]) -> list[float]:
    seen: set[float] = set()
    result: list[float] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result


def _parse_amount(value: object) -> float | None:
    """Первая сумма из текста. Остальные — в ``_parse_amounts``."""
    amounts = _parse_amounts(value)
    return amounts[0] if amounts else None


def _parse_iso_date(value: object) -> date | None:
    """Дата в машинном виде, если запись однозначна.

    Принимаем ISO и русскую запись ДД.ММ.ГГГГ — так разметчик и пишет.
    Солнечный период («с июня по декабрь 2010 года») в одну дату не
    сводится, поэтому исходная запись всегда сохраняется в ``date_text``.
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    try:
        return date.fromisoformat(text)
    except ValueError:
        pass
    match = _DOTTED_DATE_RE.match(text)
    if match is None:
        return None
    day, month, year = (int(part) for part in match.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _parse_parties(value: object) -> list[str]:
    """Участники: строка через запятую или готовый список."""
    raw: list[str] = []
    if isinstance(value, str):
        raw = value.split(",")
    elif isinstance(value, (list, tuple)):
        raw = [str(item) for item in value]
    result: list[str] = []
    for item in raw:
        text = item.strip().strip(" .;")
        if text and text not in result:
            result.append(text)
    return result


def _is_service_text(quote: object) -> bool:
    """Служебная пометка в тексте, а не факт дела.

    В выгрузках, собранных из Markdown, после документа идёт блок «Связь с
    делом: …» — комментарий составителя. Он попадал в кандидаты, и один
    такой абзац стал «фактом» с типом «заседание». Эталон не должен
    учиться на комментариях к материалу.
    """
    text = str(quote or "").strip().lower()
    return text.startswith(("связь с делом:", "проверка типовых ошибок", "допустимые ответы:"))


def to_gold_facts(
    answers: list[dict[str, object]],
    *,
    annotation_id: str,
    case_id_of: dict[str, str],
    span_of: dict[str, tuple[int, int, str]],
) -> list[dict[str, object]]:
    """Преобразовать валидные FACT-ответы в dicts под GoldMention."""
    result: list[dict[str, object]] = []
    seq = 0
    for answer in answers:
        decision = answer.get("decision")
        if decision != "FACT":
            continue
        span = answer.get("span")
        quote = span.get("quote") if isinstance(span, dict) else ""
        if _is_service_text(quote):
            continue

        item_id = str(answer.get("item_id", "")).strip()
        if not item_id:
            continue

        if item_id not in case_id_of:
            raise ValueError(f"{item_id}: нет case_id в case_id_of")
        if item_id not in span_of:
            raise ValueError(f"{item_id}: нет span в span_of")

        seq += 1
        span_data = _span_dict(span_of[item_id])
        # Проверяем span через контракт TextSpan: импорт не должен создавать
        # битую цитату, которая потом развалит gold-пайплайн молча.
        TextSpan.model_validate(span_data)

        note = str(answer.get("comment", "") or "")
        if answer.get("_defaulted_fact_type"):
            marker = "тип не указан разметчиком, проставлено значение по умолчанию"
            note = f"{note} | {marker}" if note else marker

        amounts = _parse_amounts(answer.get("amount"))
        mention: dict[str, object] = {
            "gold_id": f"{annotation_id}-{seq:05d}",
            "annotation_id": annotation_id,
            "case_id": case_id_of[item_id],
            "fact_type": str(answer.get("fact_type", "")).strip(),
            "span": span_data,
            "amount": amounts[0] if amounts else None,
            "amounts": amounts,
            "date_text": str(answer.get("date", "") or "").strip(),
            "fact_date": _parse_iso_date(answer.get("date")),
            "parties": _parse_parties(answer.get("parties")),
            "negation": bool(answer.get("negation", False)),
            "is_negative_example": False,
            "note": note,
        }

        # Валидация под целевой контракт, чтобы экспорт не расходился со схемой.
        GoldMention.model_validate(mention)
        result.append(mention)
    return result


_LINK_STATUS_BY_LABEL: dict[str, LinkStatus] = {
    "SAME": LinkStatus.LINK_CONFIRMED,
    "DIFFERENT": LinkStatus.LINK_SEPARATE,
}


def _has_heading_side(answer: dict[str, object]) -> bool:
    """Сравнение с заголовком раздела — не связь событий."""
    for side in ("mention_a", "mention_b"):
        value = answer.get(side)
        if not isinstance(value, dict):
            continue
        if is_heading(str(value.get("quote") or "")):
            return True
    return False


def to_gold_links(
    answers: list[dict[str, object]],
    *,
    annotation_id: str,
    case_id_of: dict[str, str],
    mention_of: dict[str, tuple[str, str]],
) -> list[dict[str, object]]:
    """Преобразовать валидные ответы связывания в dicts под GoldLink.

    Пары с заголовком раздела отбрасываются: «ХОД СУДЕБНОГО ЗАСЕДАНИЯ» — не
    событие, и связь с ним ничего не значит. В фактах заголовок остаётся
    полезным отрицательным примером, а в связях только портит эталон.
    """
    result: list[dict[str, object]] = []
    seq = 0
    for answer in answers:
        label = answer.get("label")
        if label == "UNSURE":
            continue
        if label not in _LINK_STATUS_BY_LABEL:
            continue

        pair_id = str(answer.get("pair_id", "")).strip()
        if not pair_id:
            continue
        if _has_heading_side(answer):
            continue

        if pair_id not in case_id_of:
            raise ValueError(f"{pair_id}: нет case_id в case_id_of")
        if pair_id not in mention_of:
            raise ValueError(f"{pair_id}: нет mention/event в mention_of")

        seq += 1
        mention_id, event_id = mention_of[pair_id]
        link: dict[str, object] = {
            "gold_id": f"{annotation_id}-{seq:05d}",
            "annotation_id": annotation_id,
            "case_id": case_id_of[pair_id],
            "mention_id": mention_id,
            "event_id": event_id,
            "expected_status": _LINK_STATUS_BY_LABEL[str(label)].value,
            "note": str(answer.get("comment", "") or ""),
        }

        GoldLink.model_validate(link)
        result.append(link)
    return result


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Импорт экспорта разметки в Gold JSONL")
    parser.add_argument("--input", required=True, help="Путь к export.json")
    parser.add_argument("--kind", required=True, choices=["facts", "linking"], help="Тип экспорта")
    parser.add_argument("--annotation-id", required=True, help="Идентификатор аннотации")
    parser.add_argument("--out", required=True, help="Путь для gold.jsonl")
    parser.add_argument(
        "--default-fact-type",
        default="",
        help="Тип для FACT без указанного типа (по умолчанию запрещено)",
    )
    parser.add_argument(
        "--input-linking",
        type=Path,
        default=None,
        help="input-linking.json дела: из него берутся дело и упоминания пары",
    )
    return parser


def _json_default(value: object) -> str:
    """Дата и datetime в JSONL — строкой ISO.

    ``date`` из разбора даты не сериализуется сам, а падение на середине
    записи оставляет половину файла и порченый эталон.
    """
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"не сериализуется: {type(value).__name__}")


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Сначала собираем весь текст: частично записанный файл хуже, чем его
    # отсутствие — его легко принять за готовый эталон.
    text = "".join(
        json.dumps(row, ensure_ascii=False, sort_keys=True, default=_json_default) + "\n"
        for row in rows
    )
    path.write_text(text, encoding="utf-8")


def _mapping_from_payload(payload: dict[str, object], key: str) -> dict[str, Any]:
    value = payload.get(key)
    if isinstance(value, dict):
        return dict(value)
    return {}


def _case_id_of(
    payload: dict[str, object],
    records: list[dict[str, object]],
    id_key: str,
) -> dict[str, str]:
    mapping = _mapping_from_payload(payload, "case_id_of")
    if mapping:
        return {str(k): str(v) for k, v in mapping.items()}
    result: dict[str, str] = {}
    for record in records:
        rec_id = str(record.get(id_key, "")).strip()
        case_id = record.get("case_id")
        if rec_id and isinstance(case_id, str) and case_id.strip():
            result[rec_id] = case_id.strip()
    return result


def _span_of(
    payload: dict[str, object],
    records: list[dict[str, object]],
) -> dict[str, tuple[int, int, str]]:
    mapping = _mapping_from_payload(payload, "span_of")
    result: dict[str, tuple[int, int, str]] = {}
    for key, value in mapping.items():
        if isinstance(value, (list, tuple)) and len(value) == 3:
            start, end, quote = value
            result[str(key)] = (int(start), int(end), str(quote))
    for record in records:
        item_id = str(record.get("item_id", "")).strip()
        if not item_id or item_id in result:
            continue
        span = record.get("span")
        if isinstance(span, dict):
            try:
                result[item_id] = (
                    int(span["start"]),
                    int(span["end"]),
                    str(span["quote"]),
                )
            except (KeyError, TypeError, ValueError):
                continue
    return result


def _load_json_file(path: Path) -> dict[str, object]:
    """Файл данных без проверки schema: input-linking.json — не экспорт."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"файл не найден: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"битый JSON в {path}: {exc.msg}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"{path}: ожидается объект")
    return payload


def _fill_linking_context(
    payload: dict[str, object], linking: dict[str, object]
) -> dict[str, object]:
    """Дополнить ответы связей сведениями из входа дела.

    Старый экспорт связей содержал только номер пары и метку: без дела и без
    упоминаний. Вход дела знает, какие упоминания в паре, — этого хватает,
    чтобы собрать GoldLink, не заставляя разметчика экспортировать заново.
    """
    pairs = linking.get("pairs")
    if not isinstance(pairs, list):
        return payload
    known = {str(pair.get("pair_id")): pair for pair in pairs if isinstance(pair, dict)}
    answers = payload.get("answers")
    if not isinstance(answers, list):
        return payload
    enriched: list[dict[str, object]] = []
    for answer in answers:
        if not isinstance(answer, dict):
            enriched.append(answer)
            continue
        pair = known.get(str(answer.get("pair_id")), {})
        item = dict(answer)
        if not item.get("case_id") and isinstance(pair, dict):
            item["case_id"] = pair.get("case_id", "")
        for side in ("mention_a", "mention_b"):
            if not item.get(side) and isinstance(pair, dict) and isinstance(pair.get(side), dict):
                item[side] = pair[side]
        enriched.append(item)
    result = dict(payload)
    result["answers"] = enriched
    return result


def _mention_of(
    payload: dict[str, object],
    records: list[dict[str, object]],
) -> dict[str, tuple[str, str]]:
    mapping = _mapping_from_payload(payload, "mention_of")
    result: dict[str, tuple[str, str]] = {}
    for key, value in mapping.items():
        if isinstance(value, (list, tuple)) and len(value) == 2:
            mention_id, event_id = value
            result[str(key)] = (str(mention_id), str(event_id))
    for record in records:
        pair_id = str(record.get("pair_id", "")).strip()
        if not pair_id or pair_id in result:
            continue
        mention_id = record.get("mention_id")
        event_id = record.get("event_id")
        if isinstance(mention_id, str) and isinstance(event_id, str):
            result[pair_id] = (mention_id, event_id)
            continue
        # Пара из страницы: вопрос был «B — то же событие, что A». Значит B
        # привязывается к событию, которое представляет A. Имя события —
        # якорь по A: группировка в события идёт отдельным шагом, а здесь
        # сохраняется именно решение разметчика.
        left = record.get("mention_a")
        right = record.get("mention_b")
        if isinstance(left, dict) and isinstance(right, dict):
            left_id = str(left.get("id") or "").strip()
            right_id = str(right.get("id") or "").strip()
            if left_id and right_id:
                result[pair_id] = (right_id, f"ev-{left_id}")
    return result


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = _build_parser()
    args = parser.parse_args(argv)

    input_path = Path(args.input)
    out_path = Path(args.out)

    try:
        payload = load_export(input_path)
    except ValueError as exc:
        print(f"ошибка: {exc}")
        return 2

    try:
        if args.kind == "facts":
            valid, problems = validate_facts(
                payload, default_fact_type=args.default_fact_type
            )
            if problems:
                print(f"принято: 0; проблем: {len(problems)}")
                for problem in problems:
                    print(f"- {problem}")
                return 2
            case_id_of = _case_id_of(payload, valid, "item_id")
            span_of = _span_of(payload, valid)
            rows = to_gold_facts(
                valid,
                annotation_id=args.annotation_id,
                case_id_of=case_id_of,
                span_of=span_of,
            )
        else:
            if args.input_linking is not None:
                payload = _fill_linking_context(
                    payload, _load_json_file(args.input_linking)
                )
            valid, problems = validate_linking(payload)
            if problems:
                print(f"принято: 0; проблем: {len(problems)}")
                for problem in problems:
                    print(f"- {problem}")
                return 2
            case_id_of = _case_id_of(payload, valid, "pair_id")
            mention_of = _mention_of(payload, valid)
            rows = to_gold_links(
                valid,
                annotation_id=args.annotation_id,
                case_id_of=case_id_of,
                mention_of=mention_of,
            )
    except ValueError as exc:
        print(f"ошибка: {exc}")
        return 2

    _write_jsonl(out_path, rows)
    print(f"принято: {len(rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
