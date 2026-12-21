"""Подготовка входных файлов для страницы Gold-разметки.

Скрипт не размечает и не оценивает: он нарезает материал на кандидатов и
раскладывает их в формат, который читает `docs/gold-site`. Решение по каждому
кандидату принимает юрист.

Почему кандидаты, а не сразу «факты»: если показать весь текст, разметчик
пропускает половину; если показать только «хорошие» фрагменты — мы сами
решаем за него, что считать фактом и теряем отрицательные примеры.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

SENTENCE_SPLIT = re.compile(r"(?<=[.!?…])\s+|\r?\n+")

# Точка после сокращения или инициалов — не конец предложения. Иначе
# «Однако 28.06.2012 г.» и «ст. 395 ГК РФ» рвутся на куски, и разметчик
# получает обрубки вместо фактов.
ABBREVIATIONS = frozenset(
    {
        "г", "гг", "ст", "стр", "с", "руб", "коп", "д", "п", "т", "е", "л",
        "им", "ул", "пр", "обл", "р", "гр", "кв", "см", "тыс", "млн", "млрд",
        "др", "проч", "рис", "табл", "прим", "ред", "ч",
    }
)
TAIL_ABBREV_RE = re.compile(r"([А-ЯЁA-Zа-яёa-z]{1,5})\.\s*$")

AMOUNT_RE = re.compile(
    r"\d{1,3}(?:[ \u00a0]\d{3})+(?:[.,]\d{2})?|\d+[.,]\d{2}\s*(?:руб|₽)"
)
DATE_RE = re.compile(r"\b\d{1,2}[.]\d{1,2}[.]\d{4}\b|\b(?:19|20)\d{2}-\d{1,2}-\d{1,2}\b")
NEGATION_RE = re.compile(r"\bне\s|\bнет\s|\bне был|\bне является|отсутств", re.IGNORECASE)
PROCEDURAL_RE = re.compile(
    r"\bсуд|\bзаседани|\bопределил|\bрешил|\bустановил|\bходатайств", re.IGNORECASE
)

TYPE_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("PAYMENT", re.compile(r"оплат|платеж|платёж|перечисл|взыска", re.IGNORECASE)),
    ("DELIVERY", re.compile(r"постав|передач|отгруз|товар", re.IGNORECASE)),
    ("CONTRACT", re.compile(r"договор|соглашен|контракт", re.IGNORECASE)),
    ("DAMAGE", re.compile(r"ущерб|убыт|неустойк|вред", re.IGNORECASE)),
    ("HEARING", re.compile(r"заседани|слушани", re.IGNORECASE)),
    ("COURT_ACT", re.compile(r"решени|определени|постановлени", re.IGNORECASE)),
)


SERVICE_STEMS = frozenset({"control", "manifest", "readme"})

#: Служебные пометки составителя в тексте: «Связь с делом: …» и подобные.
#: Это комментарий к документу, а не материал дела.
SERVICE_TEXT_PREFIXES = ("связь с делом:", "проверка типовых ошибок", "допустимые ответы:")


def is_service_text(value: str) -> bool:
    return value.strip().lower().startswith(SERVICE_TEXT_PREFIXES)


def is_heading(value: str) -> bool:
    """Заголовок раздела, а не факт: «ХОД СУДЕБНОГО ЗАСЕДАНИЯ».

    Для обучения извлечению заголовок — полезный отрицательный пример, а вот
    в парах «одно ли это событие» он только путает: заголовок ни с чем не
    сравнивается по смыслу, и разметчик отвечает наугад.

    Строка с датой или номером заголовком не считается: «<АДРЕС1> 10.02.2024»
    состоит из токена и даты, и все буквы в нём заглавные случайно.
    """
    stripped = re.sub(r"<[^>]*>", "", value).strip()
    if not stripped or len(stripped) > 90:
        return False
    if any(char.isdigit() for char in stripped):
        return False
    letters = [char for char in stripped if char.isalpha()]
    return len(letters) >= 6 and all(char.isupper() for char in letters)


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "cp1251"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError(f"не удалось прочитать {path} ни в utf-8, ни в cp1251")


def _ends_with_abbreviation(chunk: str) -> bool:
    match = TAIL_ABBREV_RE.search(chunk)
    if match is None:
        return False
    token = match.group(1).lower()
    return len(token) == 1 or token in ABBREVIATIONS


def split_sentences(text: str) -> list[tuple[int, int, str]]:
    """Вернуть (start, end, text) для каждого предложения исходника.

    Перевод строки считается границей всегда — это структура документа.
    Точка внутри строки границей не считается, если слева сокращение или
    инициалы: «г.», «ст.», «руб.», «И. И.».
    """
    spans: list[tuple[int, int, str]] = []
    start = 0
    for match in SENTENCE_SPLIT.finditer(text):
        if "\n" not in match.group(0) and _ends_with_abbreviation(text[start : match.start()]):
            continue
        spans.extend(_emit(text, start, match.start()))
        start = match.end()
    spans.extend(_emit(text, start, len(text)))
    return spans


def _emit(text: str, start: int, end: int) -> list[tuple[int, int, str]]:
    piece = text[start:end]
    stripped = piece.strip()
    if not stripped:
        return []
    left = start + (len(piece) - len(piece.lstrip()))
    right = left + len(stripped)
    if right - left < MIN_SENTENCE:
        return []
    return [(left, right, text[left:right])]


def guess_type(sentence: str) -> str:
    for name, pattern in TYPE_RULES:
        if pattern.search(sentence):
            return name
    return "OTHER"


def first_amount(sentence: str) -> float | None:
    match = AMOUNT_RE.search(sentence)
    if match is None:
        return None
    raw = match.group(0).replace(" ", "").replace("\u00a0", "").replace(",", ".")
    raw = re.sub(r"[^\d.]", "", raw)
    try:
        return float(raw)
    except ValueError:
        return None


MIN_SENTENCE = 12
MIN_SENTENCE_WITHOUT_AMOUNT = 20


def is_candidate(sentence: str) -> bool:
    if len(sentence) < MIN_SENTENCE or len(sentence) > 600:
        return False
    if is_service_text(sentence):
        return False
    # Строка с суммой — кандидат независимо от длины: в судебных документах
    # ключевые значения записаны коротко («Цена иска: 223 430,35 руб.»), и
    # общий порог длины выбрасывал именно их.
    if AMOUNT_RE.search(sentence):
        return True
    if len(sentence) < MIN_SENTENCE_WITHOUT_AMOUNT:
        return False
    return bool(
        DATE_RE.search(sentence) or NEGATION_RE.search(sentence) or PROCEDURAL_RE.search(sentence)
    )


def build_facts(
    documents: list[tuple[str, str, str]], max_facts: int
) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    seen: set[str] = set()
    for case_id, source_id, text in documents:
        for start, end, sentence in split_sentences(text):
            if not is_candidate(sentence):
                continue
            key = re.sub(r"\s+", " ", sentence.lower())
            if key in seen:
                continue
            seen.add(key)
            items.append(
                {
                    "item_id": f"f-{len(items) + 1:05d}",
                    "case_id": case_id,
                    "source_id": source_id,
                    "quote": sentence,
                    "start": start,
                    "end": end,
                }
            )
            if len(items) >= max_facts:
                return items
    return items


DATE_TOKEN_RE = re.compile(r"\b\d{1,2}[.]\d{1,2}[.]\d{4}\b|<ДАТА\d+>")
ACTOR_RE = re.compile(
    r"<ФИО\d+>|<ОРГАНИЗАЦИЯ\d+>|<АДРЕС\d+>|\bТСЖ\b|\bОрганизация\b", re.IGNORECASE
)
ACTION_RE = re.compile(
    r"(оплат|уплат|возврат|возвращ|передач|перечисл|заключ|подпис|взыск|"
    r"заседани|решен|направ|получ|претенз|договор|процент|долг)",
    re.IGNORECASE,
)
AMOUNT_TOKEN_RE = re.compile(r"\d{1,3}(?:[ \u00a0]\d{3})+(?:[.,]\d{2})?|\d+[.,]\d{2}")


def _signals(text: str) -> tuple[frozenset[str], frozenset[str], frozenset[str], str]:
    """Что в фрагменте можно сравнить с другим фрагментом.

    Дата, сумма и участники — то, по чему два упоминания оказываются одним
    событием. Действие («возврат», «заседание») отсекает пары, где совпал
    только тип, но речь о разном.
    """
    dates = frozenset(DATE_TOKEN_RE.findall(text))
    amounts = frozenset(
        match.replace(" ", "").replace("\u00a0", "").replace(",", ".")
        for match in AMOUNT_TOKEN_RE.findall(text)
    )
    actors = frozenset(match.lower() for match in ACTOR_RE.findall(text))
    action_match = ACTION_RE.search(text)
    action = action_match.group(1).lower() if action_match else ""
    return dates, amounts, actors, action


def pair_score(left: dict[str, object], right: dict[str, object]) -> int:
    """Насколько правдоподобно, что это одно событие."""
    ld, la, lp, lc = _signals(str(left["quote"]))
    rd, ra, rp, rc = _signals(str(right["quote"]))
    score = 0
    if ld & rd:
        score += 4
    if la & ra:
        score += 4
    if lp & rp:
        score += 2
    if lc and lc == rc:
        score += 2
    if left.get("source_id") != right.get("source_id"):
        score += 1
    return score


def build_pairs(
    facts: list[dict[str, object]], max_pairs: int
) -> list[dict[str, object]]:
    """Пары для вопроса «одно ли это событие».

    Случайные пары бесполезны: разметчик отвечает «разные» не глядя, и
    модель не учится ничему. Поэтому пары подбираются по сигналам — общая
    дата, сумма, участники, действие, — и делятся на три группы:

    * похожие (совпала дата или сумма) — кандидаты в «одно событие»;
    * трудные отрицания (то же действие, но другие дата/сумма) — их легко
      спутать, именно на них модель и ошибается;
    * лёгкие отрицания (разные действия) — чтобы набор не был однообразным.
    """
    usable = [
        item
        for item in facts
        if str(item.get("quote", "")).strip()
        and not is_service_text(str(item.get("quote", "")))
        and not is_heading(str(item.get("quote", "")))
    ]
    scored: list[tuple[int, int, dict[str, object], dict[str, object]]] = []
    for i, left in enumerate(usable):
        for right in usable[i + 1 :]:
            if left.get("source_id") == right.get("source_id"):
                # Внутри одного документа повтор почти всегда означает
                # «то же событие», и разметчик отвечает не думая.
                continue
            score = pair_score(left, right)
            scored.append((score, i, left, right))

    likely = sorted(
        (row for row in scored if row[0] >= 6), key=lambda row: (-row[0], row[1])
    )
    hard = sorted(
        (row for row in scored if 2 <= row[0] < 6), key=lambda row: (-row[0], row[1])
    )
    easy = sorted((row for row in scored if row[0] <= 1), key=lambda row: row[1])

    quota = {
        "likely": max(1, round(max_pairs * 0.5)),
        "hard": max(1, round(max_pairs * 0.35)),
        "easy": max(1, max_pairs - round(max_pairs * 0.5) - round(max_pairs * 0.35)),
    }
    used: dict[str, int] = {}
    chosen: list[tuple[dict[str, object], dict[str, object]]] = []
    for bucket, limit in ((likely, quota["likely"]), (hard, quota["hard"]), (easy, quota["easy"])):
        taken = 0
        for _, _, left, right in bucket:
            if taken >= limit:
                break
            lid, rid = str(left["item_id"]), str(right["item_id"])
            # Одна карточка не должна всплывать в десятке пар: разметчик
            # перестаёт читать и начинает «узнавать».
            if used.get(lid, 0) >= 2 or used.get(rid, 0) >= 2:
                continue
            used[lid] = used.get(lid, 0) + 1
            used[rid] = used.get(rid, 0) + 1
            chosen.append((left, right))
            taken += 1

    if len(chosen) < max_pairs:
        for _, _, left, right in scored:
            if len(chosen) >= max_pairs:
                break
            pair = (left, right)
            if pair in chosen:
                continue
            lid, rid = str(left["item_id"]), str(right["item_id"])
            if used.get(lid, 0) >= 3 or used.get(rid, 0) >= 3:
                continue
            used[lid] = used.get(lid, 0) + 1
            used[rid] = used.get(rid, 0) + 1
            chosen.append(pair)

    pairs: list[dict[str, object]] = []
    for left, right in chosen:
        pairs.append(
            {
                "pair_id": f"p-{len(pairs) + 1:05d}",
                "case_id": left["case_id"],
                "mention_a": _mention(left),
                "mention_b": _mention(right),
            }
        )
    return pairs


def _mention(item: dict[str, object]) -> dict[str, object]:
    quote = str(item["quote"])
    return {
        "id": item["item_id"],
        "quote": quote,
        "source_id": item.get("source_id", ""),
        "fact_type": guess_type(quote),
        "amount": first_amount(quote),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Подготовка входа для Gold-разметки")
    parser.add_argument("--source", required=True, help="Файл .txt/.md или каталог с ними")
    parser.add_argument("--out", required=True, help="Каталог для input-*.json")
    parser.add_argument("--case-prefix", default="case")
    parser.add_argument("--max-facts", type=int, default=200)
    parser.add_argument("--max-pairs", type=int, default=60)
    args = parser.parse_args(argv)

    source = Path(args.source)
    if source.is_dir():
        files = sorted(
            p
            for p in source.rglob("*")
            if p.suffix.lower() in {".txt", ".md"} and p.stem.lower() not in SERVICE_STEMS
        )
    elif source.exists():
        files = [source]
    else:
        print(f"источник не найден: {source}")
        return 2

    documents: list[tuple[str, str, str]] = []
    for path in files:
        # Одно дело — много документов: case_id общий, source_id — документ.
        documents.append((args.case_prefix, path.stem, read_text(path)))

    facts = build_facts(documents, args.max_facts)
    pairs = build_pairs(facts, args.max_pairs)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "input-facts.json").write_text(
        json.dumps({"task": "facts", "items": facts}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (out / "input-linking.json").write_text(
        json.dumps({"task": "linking", "pairs": pairs}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"файлов: {len(files)}, фактов-кандидатов: {len(facts)}, пар: {len(pairs)}")
    print(f"записано: {out / 'input-facts.json'}")
    print(f"записано: {out / 'input-linking.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
