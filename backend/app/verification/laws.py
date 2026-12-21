"""База законодательства и расчёт государственной пошлины.

Проверка ссылок на нормы должна идти по базе законодательства, а не по
материалам дела. Суд ссылается на ст. 309 ГК РФ — этой статьи в иске
нет, и требовать её подтверждения материалами нельзя: так каждая
ссылка на норму помечалась неподтверждённой, включая верные.

Разница между двумя проверками:

* норма существует в кодексе и действует на дату дела — проверка по
  базе законодательства;
* утверждение подтверждено документом дела — проверка по материалам.

Первая ловит выдуманные и недействующие нормы, вторая — выдуманные
факты. Смешивать их нельзя: это разные вопросы.

База собирается из двух источников:

* ``data/laws/*.json`` — ручной набор норм, которые продукт применяет сам
  и которые чаще всего называет модель. Эти записи считаются проверенными;
* корпус ``laws.jsonl`` (путь настраивается) — полная локальная выгрузка
  кодексов. Записи корпуса дополняют ручной набор и не перекрывают его.
  Их редакция официальным постатейным источником не подтверждена, поэтому
  норма находится (ложного LAW_NOT_FOUND больше нет), но остаётся
  ``edition_verified=False`` — «редакция требует проверки».

Новая норма добавляется записью в файл, код менять не нужно.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

#: Коды, которые продукт применяет сам и которые модель называет чаще
#: всего. Список закрытый намеренно: норма вне списка не проверяется,
#: а не признаётся несуществующей.
KNOWN_CODES = ("ГПК", "ГК", "НК", "КоАП", "АПК", "УК", "УПК", "ТК", "СК", "КАС")

#: Имя файла базы — латиницей, код кодекса — кириллицей. Без этой
#: таблицы gpk.json загружался бы как код «GPK» и не находился при
#: проверке ссылки на «ГПК».
FILE_CODES: dict[str, str] = {
    "GPK": "ГПК",
    "GKK": "ГК",
    "NK": "НК",
    "KOAP": "КоАП",
    "APK": "АПК",
    "UK": "УК",
    "UPK": "УПК",
    "TK": "ТК",
    "SK": "СК",
    "KAS": "КАС",
}

#: Статьи, которые система цитирует сама по закону. Их подтверждение
#: материалами не требуется: в иске судью ст. 198 ГПК не пишут.
SYSTEM_ARTICLES: dict[str, set[str]] = {
    "ГПК": {"198", "199", "233", "321", "98", "103", "91", "196", "33", "23"},
    "ГК": {"309", "310", "330", "333", "393", "395"},
    "НК": {"333.19", "333.40"},
}


#: Признаки неподтверждённой редакции в строке `edition` корпуса.
#: Корпус official-unverified хранит в этом поле пометку «требует
#: проверки редакции специалистом»; считать такую запись проверенной
#: нельзя, иначе неподтверждённая редакция выглядела бы официальной.
_UNVERIFIED_EDITION_MARKERS = (
    "требует проверки",
    "не подтвержден",
    "неподтвержден",
    "unverified",
)


def _edition_is_verified(edition: str) -> bool:
    """Считается ли редакция подтверждённой по строке `edition`.

    Пустая строка — не подтверждение: неизвестно, что за редакция.
    """
    text = edition.strip().lower()
    if not text:
        return False
    return not any(marker in text for marker in _UNVERIFIED_EDITION_MARKERS)


def _registry_code(raw: str) -> str:
    """Код реестра к короткому коду базы: «ГПК РФ» → «ГПК»."""
    text = " ".join((raw or "").strip().upper().split())
    if text.endswith(" РФ"):
        text = text[:-3].strip()
    return text


@dataclass(frozen=True)
class Norm:
    """Одна статья кодекса."""

    code: str
    article: str
    title: str = ""
    valid_from: date | None = None
    valid_to: date | None = None
    #: Текст редакции из источника (для корпуса — пометка о непроверенности).
    edition: str = ""
    #: True только если редакция подтверждена источником. Для записей
    #: data/laws сохраняется прежнее поведение (проверено); для корпуса
    #: официальный постатейный источник не подтверждён — False.
    edition_verified: bool = True
    #: Подтверждённые реестром периоды действия (несколько редакций).
    edition_ranges: tuple[tuple[date | None, date | None], ...] = ()

    def is_in_force(self, on: date | None) -> bool:
        """Действует ли статья на указанную дату.

        Дата не передана — проверяем по сегодняшнему дню. Отсутствие
        даты в записи означает, что норма действует всегда: для
        процессуальных статей это верно, для материальных — нет, но
        угадывать дату вступления в силу мы не можем.
        """
        moment = on or date.today()
        if self.edition_ranges:
            return any(
                (start is None or moment >= start) and (end is None or moment <= end)
                for start, end in self.edition_ranges
            )
        if self.valid_from and moment < self.valid_from:
            return False
        return not (self.valid_to and moment > self.valid_to)


@dataclass
class LawRegistry:
    """Нормы по кодексам, загруженные из data/laws."""

    norms: dict[str, dict[str, Norm]] = field(default_factory=dict)
    source: str = ""

    def add(self, norm: Norm) -> None:
        self.norms.setdefault(norm.code, {})[norm.article] = norm

    def contains(self, code: str, article: str) -> bool:
        """Есть ли такая статья в кодексе."""
        return article in self.norms.get(code, {})

    def in_force(self, code: str, article: str, on: date | None = None) -> bool:
        """Существует ли статья и действует ли она на дату."""
        norm = self.norms.get(code, {}).get(article)
        if norm is None:
            return False
        return norm.is_in_force(on)

    def missing(self, code: str, article: str, on: date | None = None) -> str:
        """Почему норма не подтверждена — для текста замечания.

        `on` — дата события/акта, на которую проверяется редакция. Если дата не
        передана, используется текущая дата (обратная совместимость); для
        fail-closed проверки вызывающий код должен передать явный as_of.
        """
        if not self.contains(code, article):
            return f"ст. {article} {code} отсутствует в базе законодательства"
        norm = self.norms[code][article]
        moment = on or date.today()
        if not norm.is_in_force(moment):
            when = moment.isoformat() if on is not None else "текущую дату"
            if norm.edition_ranges:
                periods = ", ".join(
                    f"{start.isoformat() if start else '...'}—{end.isoformat() if end else '...'}"
                    for start, end in norm.edition_ranges
                )
                return (
                    f"ст. {article} {code} не действует на {when} "
                    f"(подтверждённые периоды: {periods})"
                )
            return (
                f"ст. {article} {code} не действует на {when} "
                f"(действует с {norm.valid_from}, по {norm.valid_to})"
            )
        return ""

    @classmethod
    def load(
        cls,
        directory: Path | str,
        *,
        corpus_path: Path | str | None = None,
        editions_registry_path: Path | str | None = None,
    ) -> LawRegistry:
        """Загрузить нормы из JSON-файлов каталога и, если задан, из корпуса.

        Файл называется по кодексу: gpk.json, gkk.json. Внутри — список
        статей с номером, названием и границами действия. Эти записи
        считаются проверенными.

        `corpus_path` — JSONL-корпус норм (`laws.jsonl`). Корпус дополняет
        ручной набор и не перекрывает его: при совпадении статьи остаётся
        проверенная запись из data/laws. Записи корпуса получают
        `edition_verified=False`, пока редакция не подтверждена официальным
        постатейным источником. Отсутствие файла корпуса — не ошибка:
        реестр грузится из data/laws как раньше.
        """
        directory = Path(directory)
        registry = cls(source=str(directory))
        if directory.exists():
            for path in sorted(directory.glob("*.json")):
                code = FILE_CODES.get(path.stem.upper(), path.stem.upper())
                if code not in KNOWN_CODES:
                    continue
                data = json.loads(path.read_text(encoding="utf-8"))
                for item in data.get("articles", []):
                    registry.add(
                        Norm(
                            code=code,
                            article=str(item["article"]),
                            title=str(item.get("title", "")),
                            valid_from=_parse_date(item.get("valid_from")),
                            valid_to=_parse_date(item.get("valid_to")),
                        )
                    )
        if corpus_path is not None:
            registry._load_corpus(Path(corpus_path))
        if editions_registry_path is not None:
            registry._apply_editions_registry(Path(editions_registry_path))
        return registry

    def _apply_editions_registry(self, path: Path) -> None:
        """Наложить подтверждённые реестром редакции на записи о нормах.

        Запись реестра подтверждает существование статьи и период действия
        конкретной редакции. Несколько подтверждённых записей для одной
        статьи дают несколько периодов: проверка на дату выберет нужный, а
        дата вне периодов останется неподтверждённой.
        """
        if not path.is_file():
            return
        from app.services.norm_editions import load_registry

        try:
            external = load_registry(path)
        except (OSError, ValueError):
            # Битый реестр не должен расширять доверие: не применяем его.
            return
        grouped: dict[tuple[str, str], list[tuple[date, date | None, str]]] = {}
        for entry in external.entries:
            if not entry.confirmed:
                continue
            code = _registry_code(entry.code)
            if code not in KNOWN_CODES:
                continue
            article = entry.article.strip()
            if not article:
                continue
            grouped.setdefault((code, article), []).append(
                (entry.effective_from, entry.effective_to, entry.edition_label)
            )
        for (code, article), rows in grouped.items():
            rows.sort(key=lambda item: item[0])
            ranges = tuple((start, end) for start, end, _ in rows)
            label = rows[-1][2]
            existing = self.norms.get(code, {}).get(article)
            if existing is None:
                self.add(
                    Norm(
                        code=code,
                        article=article,
                        edition=label,
                        edition_verified=True,
                        edition_ranges=ranges,
                    )
                )
                continue
            self.norms.setdefault(code, {})[article] = Norm(
                code=existing.code,
                article=existing.article,
                title=existing.title,
                valid_from=None,
                valid_to=None,
                edition=label or existing.edition,
                edition_verified=True,
                edition_ranges=ranges,
            )

    def _load_corpus(self, path: Path) -> None:
        """Дополнить реестр записями корпуса с честным статусом редакции.

        Битые строки пропускаются, а не роняют загрузку: корпус большой и
        собирается отдельным инструментом, и одна испорченная запись не
        должна лишать приложение всей законодательной базы. Тексты норм
        здесь не логируются и не хранятся — только номера статей.
        """
        if not path.is_file():
            return
        with path.open(encoding="utf-8-sig") as stream:
            for line in stream:
                raw = line.strip()
                if not raw:
                    continue
                try:
                    item = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(item, dict):
                    continue
                code = str(item.get("code", "")).strip()
                article = str(item.get("article", "")).strip()
                if code not in KNOWN_CODES or not article:
                    continue
                # data/laws — проверенный набор: корпус его не перезаписывает.
                # В корпусе одна статья может встретиться дважды: старая
                # выгрузка с пометкой «требует проверки» и официальная
                # редакция без пометки. Неподтверждённую запись заменяем
                # подтверждённой, но уже подтверждённую (в т.ч. data/laws)
                # не перезаписываем.
                edition = str(item.get("edition", ""))
                verified = _edition_is_verified(edition)
                existing = self.norms.get(code, {}).get(article)
                if existing is not None and (existing.edition_verified or not verified):
                    continue
                # Даты корпуса не переносим в границы действия: в выгрузке
                # effective_from — дата снимка (2026-03-01 у всего ГК/ГПК),
                # а не дата вступления нормы в силу. Принять её за начало
                # действия значило бы объявить действующие статьи
                # недействующими до 2026 года. Редакция всё равно
                # неподтверждена, поэтому проверку по дате здесь не ведём.
                self.add(
                    Norm(
                        code=code,
                        article=article,
                        title=str(item.get("title", "")),
                        edition=edition,
                        edition_verified=verified,
                    )
                )


def _parse_date(raw: Any) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(str(raw)[:10])
    except ValueError:
        return None


#: Тариф госпошлины по имущественным искам, подлежащим оценке —
#: НК РФ, ст. 333.19, п. 1, пп. 1. Диапазоны по цене иска сменяются
#: законом, поэтому редакции с датами действия: расчет от цены иска
#: ведется той редакцией, которая действовала на дату обращения в суд.
#: Новая редакция (259-ФЗ от 08.08.2024) проверена по consultant.ru и
#: zakonrf.info 2026-10-19; прежняя (198-ФЗ) — по странице изменений
#: того же источника; самая старая сетка — таблица ст. 333.19 редакции
#: 2001 года (до 374-ФЗ). Пример рецензента: цена иска 150 000 → 5 500 руб.
#: Граница новой редакции взята по п. 28 ст. 19 ФЗ-259: он применяется к
#: искам, направленным в суд после 08.09.2024, — иск от 08.09.2024 считается
#: прежней сеткой, с 09.09.2024 — новой.
@dataclass(frozen=True)
class _Band:
    """Диапазон цены иска с формулой пошлины внутри него."""

    top: float | None  # верхняя граница, None — до максимума
    base: float  # фиксированная часть
    rate: float  # ставка на превышение предыдущей границы
    floor: float = 0.0  # минимум внутри диапазона
    cap: float | None = None  # максимум сверху


#: Иски с 09.09.2024 — новая сетка (п. 28 ст. 19 ФЗ-259, см. комментарий выше).
_NEW_FEE_EDITION = date(2024, 9, 9)
#: До 29.01.2010 действовала сетка редакции 2001 года (374-ФЗ вступил в силу 29.01.2010).
_PRE2010_EDITION_END = date(2010, 1, 29)
_NEW_TARIFF: tuple[_Band, ...] = (
    _Band(100_000, 4_000, 0.0),
    _Band(300_000, 4_000, 0.03),
    _Band(500_000, 10_000, 0.025),
    _Band(1_000_000, 15_000, 0.02),
    _Band(3_000_000, 25_000, 0.01),
    _Band(8_000_000, 45_000, 0.007),
    _Band(24_000_000, 80_000, 0.0035),
    _Band(50_000_000, 136_000, 0.003),
    _Band(100_000_000, 214_000, 0.002),
    _Band(None, 314_000, 0.0015, cap=900_000),
)
_OLD_TARIFF: tuple[_Band, ...] = (
    _Band(20_000, 0.0, 0.04, floor=400.0),
    _Band(100_000, 800, 0.03),
    _Band(200_000, 3_200, 0.02),
    _Band(1_000_000, 5_200, 0.01),
    _Band(None, 13_200, 0.005, cap=60_000),
)
#: Редакция 2001 года: 4% (не менее 200), далее 400 + 3%, 1 600 + 2%,
#: 2 600 + 1%, 6 600 + 0,5% с потолком 20 000 руб.
_PRE2010_TARIFF: tuple[_Band, ...] = (
    _Band(10_000, 0.0, 0.04, floor=200.0),
    _Band(50_000, 400, 0.03),
    _Band(100_000, 1_600, 0.02),
    _Band(500_000, 2_600, 0.01),
    _Band(None, 6_600, 0.005, cap=20_000),
)

#: Судебный приказ — половина от пошлины имущественного иска
#: (ст. 333.19, п. 1, пп. 2). Формула одна, редакции меняют только
#: ставку, поэтому долю можно держать константой.
ORDER_FEE_RATE = 0.5

#: Иск имущественный, не подлежащий оценке / неимущественный,
#: для физических лиц (ст. 333.19, п. 1, пп. 3).
NON_PROPERTY_FEE_PHYSICAL = 3_000


def _fee_by_bands(bands: tuple[_Band, ...], price: float) -> float:
    """Пошлина по тарифной сетке одной редакции."""
    if price <= 0:
        return 0.0
    previous = 0.0
    for band in bands:
        if band.top is None or price <= band.top:
            fee = band.base + band.rate * (price - previous)
            if band.cap is not None:
                fee = min(fee, band.cap)
            return max(fee, band.floor)
        previous = band.top
    return 0.0


def state_fee(price: float, on: date | None = None) -> float:
    """Госпошлина по цене иска, НК РФ ст. 333.19.

    Дата обращения в суд выбирает редакцию: иски, направленные после
    08.09.2024, считаются по новой тарифной сетке; с 29.01.2010 по
    08.09.2024 — по прежней; раньше — по сетке 2001 года. Дата не
    передана — расчёт по действующей редакции, и это надо помнить:
    для архивных дел число будет не тем, каким платили истцы в тот год.
    """
    moment = on or date.today()
    if moment < _PRE2010_EDITION_END:
        return _fee_by_bands(_PRE2010_TARIFF, price)
    if moment < _NEW_FEE_EDITION:
        return _fee_by_bands(_OLD_TARIFF, price)
    return _fee_by_bands(_NEW_TARIFF, price)


def state_fee_order(price: float, on: date | None = None) -> float:
    """Пошлина по судебному приказу — половина от исковой."""
    return state_fee(price, on) * ORDER_FEE_RATE


def fee_matches(
    price: float, paid: float, on: date | None = None, tolerance: float = 1.0
) -> bool:
    """Сходится ли уплаченная пошлина с расчётной.

    Допуск в рубль: в делах пошлину иногда указывают с округлением,
    и требовать точного совпадения — ложные срабатывания.
    """
    return abs(state_fee(price, on) - paid) <= tolerance


def extract_fee(text: str) -> float | None:
    """Сумма пошлины из текста, если она названа.

    Между словом «пошлина» и числом бывает пунктуация и уточнение:
    «Госпошлина: 6 850 руб.», «Государственная пошлина (расчёт): 11 500
    руб.», «пошлину в размере 5 100 руб.». Старый шаблон требовал
    пробел сразу после слова, поэтому с двоеточием сумма не находилась,
    и проверка пошлины не запускалась вовсе.
    """
    match = re.search(
        r"(?<!без\s)(?:государственн\w*\s+)?пошлин\w*"
        r"[^\n]{0,60}?(\d[\d\s]*(?:[.,]\d{1,2})?)\s*(?:руб|₽)",
        text,
        re.IGNORECASE,
    )
    if not match:
        return None
    digits = re.sub(r"[^\d,]", "", match.group(1))
    whole, _, frac = digits.partition(",")
    try:
        return float(whole or 0) + float((frac or "0").ljust(2, "0")[:2]) / 100
    except ValueError:
        return None


def extract_claim_price(text: str) -> float | None:
    """Цена иска из текста проекта («Цена иска: 365 000 руб.»)."""
    match = re.search(
        r"цена\s+иска[^\n]{0,40}?(\d[\d\s]*(?:[.,]\d{1,2})?)\s*(?:руб|₽)",
        text,
        re.IGNORECASE,
    )
    if not match:
        return None
    digits = re.sub(r"[^\d,]", "", match.group(1))
    whole, _, frac = digits.partition(",")
    try:
        return float(whole or 0) + float((frac or "0").ljust(2, "0")[:2]) / 100
    except ValueError:
        return None
