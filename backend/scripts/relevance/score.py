"""Метрика релевантности выдержек и CLI-отчёт по эталону.

Модуль отделяет измерение от прогона модели: здесь только детерминированные
функции, которые по тексту выдержки решают, покрыт ли эталонный факт или
норма. Поэтому метрику можно проверить на синтетическом тексте, не поднимая
Ollama и не читая реальные дела.

Ключевое понятие — достижимость. Факт достижим, если он встречается хотя бы
в одной выдержке пула кандидатов. Recall считается только по достижимым
фактам: иначе нарезка, потерявшая факт, выглядела бы ошибкой модели, хотя
модель его даже не видела.

Метрика намеренно лексическая, а не семантическая: пять первых букв слова,
доля общих основ и точные числа. Это ограничение MVP и одновременно
защита от «умной» метрики, которую нельзя перепроверить глазами.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.criminal.candidate_pool import PoolDocument, build_candidate_pool  # noqa: E402
from app.criminal.excerpts import (  # noqa: E402
    DEFAULT_MAX_TOTAL_CHARS,
    DEFAULT_PER_DOCUMENT,
    DEFAULT_POOL_LIMIT,
    Excerpt,
    build_excerpts,
)
from app.criminal.vault import CaseVault  # noqa: E402
from app.law.norm_ref import covers, parse_norm_ref  # noqa: E402

_REPO_ROOT = _BACKEND_ROOT.parent
DEFAULT_DATA_DIR = _REPO_ROOT / "data" / "relevance"
DEFAULT_BENCHMARK = DEFAULT_DATA_DIR / "benchmark.json"

MODE_STRATIFIED = "strat"
MODE_PRODUCTION = "prod"
MODES = (MODE_STRATIFIED, MODE_PRODUCTION)

#: Тип документа, под которым единственный текст дела попадает в общий пул.
#: Текст бенчмарка — материалы дела, поэтому тип берётся из разрешённых,
#: а не обходится отдельным флагом «не фильтровать»: обход фильтра в eval
#: означал бы, что eval проверяет другую систему.
PRODUCTION_EVAL_DOCUMENT_TYPE = "CLAIM"

#: Сколько выдержек берётся из каждой части документа в режиме strat.
STRAT_PER_CHUNK = 6
STRAT_MAX_CHARS = 220
#: Параметры продакшн-нарезки: те же, что у агента подготовки проекта.
#: Параметры production-пула: алиасы на дефолты app.criminal.excerpts.
PROD_PER_DOCUMENT = DEFAULT_PER_DOCUMENT
PROD_TOTAL_CHARS = DEFAULT_MAX_TOTAL_CHARS
PROD_POOL_LIMIT = DEFAULT_POOL_LIMIT

DEFAULT_SELECT = 8
DEFAULT_SEEDS = 10

# Служебная лексика решений: она есть в любой выдержке и не различает факты.
STOP_WORDS = frozenset(
    {
        "суд", "суда", "судом", "суде", "решение", "решения", "решением",
        "истец", "истца", "истцу", "ответчик", "ответчика", "ответчику",
        "дело", "дела", "делу", "материалов", "материала", "материалы",
        "установил", "установлено", "согласно", "статье", "статьи", "статьей",
        "статья", "часть", "части", "частью", "пункт", "пункта", "пунктом",
        "который", "которая", "которое", "которые", "которых", "котором",
        "также", "быть", "был", "была", "было", "были", "этого", "этот",
        "эта", "эти", "том", "тем", "что", "как", "при", "для", "или", "его",
        "ее", "их", "она", "они", "оно", "не", "ни", "на", "по", "из", "от",
        "до", "за", "над", "под", "с", "со", "у", "о", "об", "в", "во", "к",
        "ко", "а", "но", "же", "ли", "бы", "рублей", "рубль", "рубля",
        "копеек", "копейки", "копейка", "года", "год", "году", "лет", "дней",
        "день", "исковые", "требования", "требование", "удовлетворить",
        "частично", "взыскать", "взыскании", "взыскания", "отказать",
        "отказа", "удовлетворении", "остальной",
    }
)

_NUMBER_RE = re.compile(r"\d[\d\s\u00a0]*(?:[.,]\d+)*")
_WORD_RE = re.compile(r"[а-яёa-z]{5,}")
_ARTICLE_RE = re.compile(r"ст\.\s*(\d+(?:\.\d+)?)")
#: Маркеры кодекса в описании нормы. Порядок важен: «ГПК» проверяется
#: раньше «ГК», иначе подстрока выбрала бы не тот кодекс.
_CODE_MARKERS = ("ГПК", "ГК", "ЖК", "УПК", "УК", "Закон", "ФЗ", "Приказ")


def _list_field(
    raw: Mapping[str, object], name: str, case_id: str
) -> tuple[str, ...]:
    value = raw.get(name, [])
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{case_id}: поле {name} должно быть списком строк")
    return tuple(item.strip() for item in value if item.strip())


@dataclass(frozen=True)
class ReferenceCase:
    """Одно эталонное дело: текст плюс то, что обязано в нём найтись."""

    case_id: str
    text: str
    key_facts: tuple[str, ...]
    norms: tuple[str, ...]
    title: str = ""
    amounts: tuple[str, ...] = ()
    dates: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, raw: Mapping[str, object]) -> ReferenceCase:
        """Разобрать запись benchmark.json с понятной ошибкой на кривых данных."""
        case_id = raw.get("case_id")
        if not isinstance(case_id, str) or not case_id.strip():
            raise ValueError("запись эталона без case_id")
        case_id = case_id.strip()
        text = raw.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"{case_id}: пустой текст дела")
        title = raw.get("title", "")
        if not isinstance(title, str):
            raise ValueError(f"{case_id}: поле title должно быть строкой")
        return cls(
            case_id=case_id,
            text=text,
            key_facts=_list_field(raw, "key_facts", case_id),
            norms=_list_field(raw, "norms", case_id),
            title=title,
            amounts=_list_field(raw, "amounts", case_id),
            dates=_list_field(raw, "dates", case_id),
        )

    def as_dict(self) -> dict[str, object]:
        """Форма для записи в benchmark.json; текст дела остаётся локальным."""
        return {
            "case_id": self.case_id,
            "title": self.title,
            "text": self.text,
            "key_facts": list(self.key_facts),
            "norms": list(self.norms),
            "amounts": list(self.amounts),
            "dates": list(self.dates),
        }


def load_benchmark(path: Path) -> list[ReferenceCase]:
    """Прочитать эталон и объяснить, что именно не так с файлом."""
    if not path.is_file():
        raise ValueError(
            f"эталон не найден: {path}. Соберите его командой "
            "python -m scripts.relevance.build_benchmark (см. README.md)"
        )
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"не удалось прочитать эталон {path}: {exc}") from exc
    if not isinstance(raw, list) or not raw:
        raise ValueError(
            f"эталон {path} должен быть непустым списком дел в формате benchmark.json"
        )
    cases: list[ReferenceCase] = []
    for position, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"эталон {path}: запись {position} — не объект")
        cases.append(ReferenceCase.from_dict(item))
    return cases


def flat(text: str) -> str:
    """Схлопнуть пробелы: сравнение идёт по нормализованному тексту."""
    return re.sub(r"\s+", " ", text).strip()


def numbers(text: str) -> set[str]:
    """Числа без пробелов-разделителей: «150 000» и «150000» совпадают."""
    result: set[str] = set()
    for item in _NUMBER_RE.findall(text):
        value = item.replace(" ", "").replace("\u00a0", "").rstrip(".,")
        if value:
            result.add(value)
    return result


def words(text: str) -> set[str]:
    """Значимые слова: короткие и служебные не различают факты."""
    found = _WORD_RE.findall(text.lower())
    return {word for word in found if word not in STOP_WORDS}


def stems(text: str) -> set[str]:
    """Грубая основа: пять первых букв, чтобы «взыскал» и «взыскано» сошлись."""
    return {word[:5] for word in words(text)}


def fact_covered(fact: str, quote: str) -> bool:
    """Покрыт ли факт выдержкой.

    Если в факте есть числа, они обязательны: сумма или срок — главное, что
    нельзя заменить пересказом. Половина чисел должна совпасть, иначе факт с
    суммой и датой не закрывался бы выдержкой, где есть только сумма.
    Для факта без чисел достаточно 40% общих основ: пересказ с перестановкой
    слов всё ещё описывает то же событие.
    """
    fact_numbers = numbers(fact)
    fact_stems = stems(fact)
    quote_numbers = numbers(quote)
    quote_stems = stems(quote)
    if fact_numbers:
        hit = len(fact_numbers & quote_numbers)
        need = max(1, math.ceil(len(fact_numbers) * 0.5))
        if hit < need:
            return False
        return not fact_stems or bool(fact_stems & quote_stems)
    if not fact_stems:
        return False
    return len(fact_stems & quote_stems) / len(fact_stems) >= 0.4


def parse_norm(norm: str) -> tuple[str, str] | None:
    """Статья и кодекс из описания нормы; None — норму нельзя проверить."""
    article = _ARTICLE_RE.search(norm)
    if article is None:
        return None
    code = next((marker for marker in _CODE_MARKERS if marker in norm), "")
    return article.group(1), code


def _mentions_code(quote: str, code: str) -> bool:
    """Кодекс упомянут отдельным словом, а не случайной подстрокой.

    Простое `code in quote` ловило бы «УК» внутри «УКАЗ», а «ГК» — внутри
    названия организации. Границы слова избавляют от таких совпадений.
    """
    if not code:
        return True
    if code in {"Закон", "Приказ"}:
        return code.lower() in quote.lower()
    pattern = rf"(?<![А-ЯЁA-Z]){re.escape(code.upper())}(?![А-ЯЁA-Z])"
    return re.search(pattern, quote.upper()) is not None


def norm_covered(norm: str, quote: str) -> bool:
    """Норма покрыта, если в выдержке совпали все известные компоненты.

    Проверка вынесена в ``app.law.norm_ref``: номер статьи без части, пункта
    и редакции — не та норма, и совпадение одного числа не должно закрывать
    ссылку с уточнением.
    """
    reference = parse_norm_ref(norm)
    if not reference.is_checkable():
        return False
    return covers(reference, quote)


def quote_relevant(case: ReferenceCase, quote: str) -> bool:
    """Выдержка полезна, если закрывает хотя бы один факт или норму."""
    if any(fact_covered(fact, quote) for fact in case.key_facts):
        return True
    return any(norm_covered(norm, quote) for norm in case.norms)


def reachable_facts(case: ReferenceCase, pool: Sequence[str]) -> list[str]:
    """Факты, которые в принципе есть в пуле кандидатов.

    Только по ним считается recall: потерянный при нарезке факт — дефект
    нарезки, а не ошибка выбора модели.
    """
    return [
        fact
        for fact in case.key_facts
        if any(fact_covered(fact, quote) for quote in pool)
    ]


def reachable_norms(case: ReferenceCase, pool: Sequence[str]) -> list[str]:
    """Нормы, которые можно проверить и которые есть хотя бы в одной выдержке пула."""
    return [
        norm
        for norm in case.norms
        if parse_norm(norm) is not None
        and any(norm_covered(norm, quote) for quote in pool)
    ]


@dataclass(frozen=True)
class CaseMetrics:
    """Метрики одного дела. Ключи совпадают с полями отчёта."""

    facts_total: int = 0
    facts_reachable: int = 0
    facts_covered: int = 0
    recall: float = 0.0
    norm_total: int = 0
    norm_hit: int = 0
    norm_recall: float = 0.0
    quotes: int = 0
    relevant: int = 0
    precision: float = 0.0
    candidate_recall: float = 0.0
    selector_recall: float = 0.0
    end_to_end_recall: float = 0.0
    norms_total: int = 0
    norm_candidate_recall: float = 0.0
    norm_selector_recall: float = 0.0
    norm_end_to_end_recall: float = 0.0

    def as_dict(self) -> dict[str, float | int]:
        return {
            "facts_total": self.facts_total,
            "facts_reachable": self.facts_reachable,
            "facts_covered": self.facts_covered,
            "recall": self.recall,
            "norm_total": self.norm_total,
            "norm_hit": self.norm_hit,
            "norm_recall": self.norm_recall,
            "quotes": self.quotes,
            "relevant": self.relevant,
            "precision": self.precision,
            "candidate_recall": self.candidate_recall,
            "selector_recall": self.selector_recall,
            "end_to_end_recall": self.end_to_end_recall,
            "norms_total": self.norms_total,
            "norm_candidate_recall": self.norm_candidate_recall,
            "norm_selector_recall": self.norm_selector_recall,
            "norm_end_to_end_recall": self.norm_end_to_end_recall,
        }


def grade(
    case: ReferenceCase,
    selected: Sequence[str],
    *,
    pool: Sequence[str],
) -> CaseMetrics:
    """Оценить выбранные выдержки относительно пула, который видела модель.

    `pool` обязателен: без него нельзя отличить «модель не выбрала факт» от
    «факта не было среди кандидатов». Нормы без номера статьи в знаменатель
    не попадают — их нечем проверить.
    """
    facts_total = len(case.key_facts)
    reachable = reachable_facts(case, pool)
    covered = [
        fact
        for fact in reachable
        if any(fact_covered(fact, quote) for quote in selected)
    ]
    checkable_norms = [norm for norm in case.norms if parse_norm(norm) is not None]
    reachable_norm_list = reachable_norms(case, pool)
    hit = [
        norm
        for norm in checkable_norms
        if any(norm_covered(norm, quote) for quote in selected)
    ]
    relevant = sum(1 for quote in selected if quote_relevant(case, quote))
    facts_reachable_count = len(reachable)
    facts_covered_count = len(covered)
    norms_total = len(checkable_norms)
    covered_norms = len(hit)
    reachable_norms_count = len(reachable_norm_list)
    return CaseMetrics(
        facts_total=facts_total,
        facts_reachable=facts_reachable_count,
        facts_covered=facts_covered_count,
        recall=(
            round(facts_covered_count / facts_reachable_count, 4)
            if facts_reachable_count
            else 0.0
        ),
        norm_total=norms_total,
        norm_hit=covered_norms,
        norm_recall=(
            round(covered_norms / norms_total, 4) if norms_total else 0.0
        ),
        quotes=len(selected),
        relevant=relevant,
        precision=round(relevant / len(selected), 4) if selected else 0.0,
        candidate_recall=(
            round(facts_reachable_count / facts_total, 4) if facts_total else 0.0
        ),
        selector_recall=(
            round(facts_covered_count / facts_reachable_count, 4)
            if facts_reachable_count
            else 0.0
        ),
        end_to_end_recall=(
            round(facts_covered_count / facts_total, 4) if facts_total else 0.0
        ),
        norms_total=norms_total,
        norm_candidate_recall=(
            round(reachable_norms_count / norms_total, 4) if norms_total else 0.0
        ),
        norm_selector_recall=(
            round(covered_norms / reachable_norms_count, 4)
            if reachable_norms_count
            else 0.0
        ),
        norm_end_to_end_recall=(
            round(covered_norms / norms_total, 4) if norms_total else 0.0
        ),
    )


@dataclass(frozen=True)
class Summary:
    """Средние метрики по набору дел."""

    cases: int = 0
    recall: float = 0.0
    norm_recall: float = 0.0
    precision: float = 0.0
    facts_covered: int = 0
    facts_reachable: int = 0
    candidate_recall: float = 0.0
    selector_recall: float = 0.0
    end_to_end_recall: float = 0.0
    norms_total: float = 0.0
    norm_candidate_recall: float = 0.0
    norm_selector_recall: float = 0.0
    norm_end_to_end_recall: float = 0.0

    def as_dict(self) -> dict[str, float | int]:
        return {
            "cases": self.cases,
            "recall": self.recall,
            "norm_recall": self.norm_recall,
            "precision": self.precision,
            "facts_covered": self.facts_covered,
            "facts_reachable": self.facts_reachable,
            "candidate_recall": self.candidate_recall,
            "selector_recall": self.selector_recall,
            "end_to_end_recall": self.end_to_end_recall,
            "norms_total": self.norms_total,
            "norm_candidate_recall": self.norm_candidate_recall,
            "norm_selector_recall": self.norm_selector_recall,
            "norm_end_to_end_recall": self.norm_end_to_end_recall,
        }


def _mean(values: Sequence[float]) -> float:
    return round(sum(values) / len(values), 4) if values else 0.0


def summarize(rows: Sequence[CaseMetrics]) -> Summary:
    """Средние по делам, а не по фактам: крупное дело не должно перевешивать."""
    return Summary(
        cases=len(rows),
        recall=_mean([row.recall for row in rows]),
        norm_recall=_mean([row.norm_recall for row in rows]),
        precision=_mean([row.precision for row in rows]),
        facts_covered=sum(row.facts_covered for row in rows),
        facts_reachable=sum(row.facts_reachable for row in rows),
        candidate_recall=_mean([row.candidate_recall for row in rows]),
        selector_recall=_mean([row.selector_recall for row in rows]),
        end_to_end_recall=_mean([row.end_to_end_recall for row in rows]),
        norms_total=_mean([float(row.norms_total) for row in rows]),
        norm_candidate_recall=_mean([row.norm_candidate_recall for row in rows]),
        norm_selector_recall=_mean([row.norm_selector_recall for row in rows]),
        norm_end_to_end_recall=_mean([row.norm_end_to_end_recall for row in rows]),
    )


def average_summaries(summaries: Sequence[Summary]) -> Summary:
    """Усреднить сводки нескольких прогонов (например, случайных базлайнов)."""
    if not summaries:
        return Summary()
    return Summary(
        cases=summaries[0].cases,
        recall=_mean([item.recall for item in summaries]),
        norm_recall=_mean([item.norm_recall for item in summaries]),
        precision=_mean([item.precision for item in summaries]),
        facts_covered=round(_mean([float(item.facts_covered) for item in summaries])),
        facts_reachable=round(_mean([float(item.facts_reachable) for item in summaries])),
        candidate_recall=_mean([item.candidate_recall for item in summaries]),
        selector_recall=_mean([item.selector_recall for item in summaries]),
        end_to_end_recall=_mean([item.end_to_end_recall for item in summaries]),
        norms_total=_mean([float(item.norms_total) for item in summaries]),
        norm_candidate_recall=_mean([item.norm_candidate_recall for item in summaries]),
        norm_selector_recall=_mean([item.norm_selector_recall for item in summaries]),
        norm_end_to_end_recall=_mean([item.norm_end_to_end_recall for item in summaries]),
    )


def first_baseline(pool: Sequence[str], count: int) -> list[str]:
    """Базлайн «первые N»: проверяет, не выигрывает ли модель у порядка нарезки."""
    if count <= 0:
        return []
    return list(pool[:count])


def random_baseline(pool: Sequence[str], count: int, *, seed: int) -> list[str]:
    """Базлайн «случайные N»: нижняя граница, ниже которой выбор бесполезен."""
    if count <= 0 or not pool:
        return []
    if count >= len(pool):
        return list(pool)
    # Псевдослучайность нужна для воспроизводимого базлайна, не для секретов.
    return random.Random(seed).sample(list(pool), count)  # noqa: S311


@dataclass(frozen=True)
class PreparedCase:
    """Дело, подготовленное к оценке: маскированный вход и его оригинал."""

    case: ReferenceCase
    vault: CaseVault
    excerpts: tuple[Excerpt, ...]
    pool: tuple[str, ...]
    leaks: tuple[str, ...]


def _stratified(
    text: str, *, chunks: int, per_chunk: int, max_chars: int
) -> list[Excerpt]:
    """Выдержки по всему документу, а не только из его начала.

    Решение на 60 тысяч знаков не влезает в контекст. Брать первые 8 тысяч —
    значит проверять модель на шапке и вводной части, где ключевых фактов нет.
    Поэтому документ делится на примерно равные части, и из каждой берётся
    несколько выдержек: пул покрывает дело целиком.
    """
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return []
    target = max(1, len(text) // max(1, chunks))
    groups: list[str] = []
    current: list[str] = []
    size = 0
    for line in lines:
        current.append(line)
        size += len(line) + 1
        if size >= target and len(groups) < chunks - 1:
            groups.append("\n".join(current))
            current = []
            size = 0
    if current:
        groups.append("\n".join(current))

    excerpts: list[Excerpt] = []
    for group in groups:
        found = build_excerpts(
            {"фрагмент": group},
            per_document=per_chunk,
            limit=per_chunk,
            max_total_chars=per_chunk * max_chars,
        )
        for item in found:
            excerpts.append(
                Excerpt(
                    number=len(excerpts) + 1,
                    document_id=item.document_id,
                    text=item.text,
                )
            )
    return excerpts


def prepare_case(
    case: ReferenceCase,
    *,
    mode: str = MODE_STRATIFIED,
    limit: int = 32,
    chunks: int | None = None,
    total_chars: int = PROD_TOTAL_CHARS,
    epoch: date | None = None,
) -> PreparedCase:
    """Замаскировать текст и нарезать пул выдержек для выбранного режима.

    В пул попадают только выдержки, которые удалось вернуть из vault без
    неизвестных токенов: иначе оценка считала бы текст, которого нет в деле.
    """
    if mode not in MODES:
        raise ValueError(f"неизвестный режим нарезки: {mode}; допустимы {MODES}")
    vault = CaseVault.build(case.case_id, [case.text], epoch=epoch)
    masked, report = vault.mask(case.text)
    if mode == MODE_STRATIFIED:
        chunk_count = chunks if chunks is not None else max(1, limit // STRAT_PER_CHUNK)
        raw = _stratified(
            masked,
            chunks=chunk_count,
            per_chunk=STRAT_PER_CHUNK,
            max_chars=STRAT_MAX_CHARS,
        )
    else:
        # Тот же модуль, что использует агент: иначе eval измеряет не тот
        # путь, которым идёт система.
        raw = build_candidate_pool(
            [
                PoolDocument(
                    document_id=case.case_id,
                    text=masked,
                    document_type=PRODUCTION_EVAL_DOCUMENT_TYPE,
                    label=case.case_id,
                )
            ],
            per_document=PROD_PER_DOCUMENT,
            limit=limit,
            max_total_chars=total_chars,
        )

    excerpts: list[Excerpt] = []
    pool: list[str] = []
    for item in raw:
        restored, problems = vault.unmask(item.text)
        if problems:
            continue
        excerpts.append(
            Excerpt(
                number=len(excerpts) + 1,
                document_id=case.case_id,
                text=item.text,
            )
        )
        pool.append(restored)
    return PreparedCase(
        case=case,
        vault=vault,
        excerpts=tuple(excerpts),
        pool=tuple(pool),
        leaks=tuple(report.leaks),
    )


def _mode_report(
    cases: Sequence[ReferenceCase],
    *,
    mode: str,
    select: int,
    seeds: int,
) -> dict[str, object]:
    prepared = [
        prepare_case(
            case,
            mode=mode,
            limit=PROD_POOL_LIMIT if mode == MODE_PRODUCTION else 32,
        )
        for case in cases
    ]
    first = summarize(
        [
            grade(item.case, first_baseline(item.pool, select), pool=item.pool)
            for item in prepared
        ]
    )
    random_runs = [
        summarize(
            [
                grade(
                    item.case,
                    random_baseline(item.pool, select, seed=seed),
                    pool=item.pool,
                )
                for item in prepared
            ]
        )
        for seed in range(seeds)
    ]
    return {
        "cases": len(prepared),
        "candidates": sum(len(item.pool) for item in prepared),
        "facts_total": sum(len(item.case.key_facts) for item in prepared),
        "facts_reachable": sum(
            len(reachable_facts(item.case, item.pool)) for item in prepared
        ),
        "first": first.as_dict(),
        "random": average_summaries(random_runs).as_dict(),
    }


def _print_mode(mode: str, report: Mapping[str, object], *, select: int) -> None:
    first = report["first"]
    random_row = report["random"]
    assert isinstance(first, Mapping) and isinstance(random_row, Mapping)
    print(
        f"режим {mode}: дел {report['cases']}, кандидатов {report['candidates']}, "
        f"достижимых фактов {report['facts_reachable']}/{report['facts_total']}"
    )
    print(
        f"  первые {select}: recall {float(first['recall']):.2%}, "
        f"нормы {float(first['norm_recall']):.2%}, "
        f"точность {float(first['precision']):.2%}"
    )
    print(
        f"  случайные {select}: recall {float(random_row['recall']):.2%}, "
        f"нормы {float(random_row['norm_recall']):.2%}, "
        f"точность {float(random_row['precision']):.2%}"
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Отчёт по релевантности выдержек: базлайны first/random."
    )
    parser.add_argument(
        "--benchmark",
        type=Path,
        default=DEFAULT_BENCHMARK,
        help="benchmark.json, собранный build_benchmark.py",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="куда записать JSON-отчёт; по умолчанию только печать",
    )
    parser.add_argument(
        "--mode",
        choices=("both", *MODES),
        default="both",
        help="режим нарезки: strat (по всему тексту) или prod (как в агенте)",
    )
    parser.add_argument(
        "--select",
        type=int,
        default=DEFAULT_SELECT,
        help="сколько выдержек считается выбранными в базлайнах",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="ограничить число дел; 0 — все",
    )
    parser.add_argument(
        "--seeds",
        type=int,
        default=DEFAULT_SEEDS,
        help="сколько случайных базлайнов усреднять",
    )
    args = parser.parse_args(argv)

    try:
        cases = load_benchmark(args.benchmark)
    except ValueError as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 2
    if args.limit > 0:
        cases = cases[: args.limit]
    if args.select <= 0:
        print("ошибка: --select должен быть положительным", file=sys.stderr)
        return 2
    if args.seeds <= 0:
        print("ошибка: --seeds должен быть положительным", file=sys.stderr)
        return 2

    wanted = MODES if args.mode == "both" else (args.mode,)
    reports = {
        mode: _mode_report(cases, mode=mode, select=args.select, seeds=args.seeds)
        for mode in wanted
    }
    for mode, report in reports.items():
        _print_mode(mode, report, select=args.select)

    if args.out is not None:
        payload = {"benchmark": str(args.benchmark), "modes": reports}
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print("отчёт:", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
