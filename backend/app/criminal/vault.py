"""Обратимая псевдонимизация материалов уголовного дела.

Сопоставление токенов хранится только в зашифрованном локальном vault.
Ключ выводится из секрета установки и случайной соли самого vault; сырой
ключ никогда не записывается в файл или БД. Соль не является секретом.

Календарные даты заменяются смещениями от случайной эпохи дела. Локальные
процедуры продолжают работать с исходными датами, а внешний payload не
позволяет восстановить календарь без vault.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import tempfile
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from cryptography.fernet import Fernet

#: Токены вида [ЛИЦО-1], [ДЕЛО-2], [АДРЕС-3], [ДАТА:D+47].
TOKEN_RE = re.compile(
    r"\[(ЛИЦО|ДЕЛО|ОРГ|АДРЕС|ТЕЛ|ДОК|ИДЕНТ)-(\d{1,3})\]|\[ДАТА:D([+-]\d{1,5})\]"
)
TOKEN_CANDIDATE_RE = re.compile(r"\[[^\]]*\]", re.DOTALL)
_TOKEN_KINDS = frozenset({"ЛИЦО", "ДЕЛО", "ОРГ", "АДРЕС", "ТЕЛ", "ДОК", "ИДЕНТ"})
_VAULT_MAGIC = b"CDV1"
_SALT_BYTES = 16
_MIN_SECRET_CHARS = 32
_MAX_VAULT_BYTES = 64 * 1024 * 1024

#: Слова-роли не могут начинать ФИО: «Допрошен Иванов Иван Иванович».
_ROLE_WORDS = (
    "Допрошен|Допрошена|Обвиняется|Обвиняемый|Обвиняемая|"
    "Задержан|Задержана|Привлеч[её]н|Привлеч[её]на|"
    "Осужд[её]н|Осужд[её]на|Подозреваемый|Подозреваемая|"
    "Свидетель|Потерп[её]вший|Потерп[её]вшая|Защитник|Прокурор|Судья"
)
_NAME_WORD = r"[А-ЯЁ][а-яё-]{1,24}"
#: Слова структуры документа. pymorphy помечает «Лист» как фамилию (Surn),
#: и без исключения «Лист дела» превращался в [ЛИЦО-N] в каждом документе.
#: Это важнее редкой фамилии «Лист»: полное ФИО всё равно маскируется.
_DOC_WORDS = frozenset({
    "лист", "том", "опись", "приложение", "подпись", "страница",
})
# Полное ФИО ищем только внутри одной строки: перенос строки между
# «Тест Тестович» и «Права, предусмотренные…» раньше склеивал три слова
# в ложное ФИО и регистрировал «Права»/«Тест» как ЛИЦО.
_FIO = re.compile(
    rf"\b(?!(?:{_ROLE_WORDS})\b)"
    rf"({_NAME_WORD})[ \t]+({_NAME_WORD})[ \t]+({_NAME_WORD})\b",
    re.IGNORECASE,
)
_FIO_SHORT = re.compile(
    rf"\b{_NAME_WORD}[ \t]+[А-ЯЁ]\.[ \t]*[А-ЯЁ]\.",
    re.IGNORECASE,
)
# Имя + отчество без фамилии после роли: «Допрошен: Свидетель 0001
# Пробный Пробович». Это всё ещё человек, но маскируется только пара
# целиком, чтобы обычные слова «Тест»/«Пробный» не становились ЛИЦОМ.
_CONTEXT_NAME = re.compile(
    rf"(?=(?:\b(?:{_ROLE_WORDS})\b[ \t:]+(?:\d{{3,4}}[ \t]+)?"
    rf"({_NAME_WORD}[ \t]+{_NAME_WORD})\b))",
    re.IGNORECASE,
)
# Отчество с падежным окончанием: Иванович, Ивановича, Викторовна, Викторовны.
_PATRONYMIC_TAIL = re.compile(
    r"(?:ович|евич|ич|овн|евн|ичн|иничн)"
    r"(?:а|я|у|ю|е|ы|и|ом|ем|ой|ей|ою|ею)?$",
    re.IGNORECASE,
)
_SURNAME = re.compile(
    r"\b[А-ЯЁ][а-яё]{1,24}(?:ов|ев|ёв|ин|ын|ский|цкий|ова|ева|ёва|ина|ына|ович|евич|ич)\b",
    re.IGNORECASE,
)
_ORG = re.compile(r"(?:ООО|ОАО|ЗАО|ПАО|АО|ИП|ФГУП|ГУП|МУП|ГБУ|ФКУ)\s*[«\"][^»\"]{1,80}[»\"]")
_ADDR = re.compile(
    r"\b\d{6}\s*,?\s*(?:г\.\s*[А-ЯЁа-яё-]+\s*,?\s*)?"
    r"(?:ул\.|улица|пер\.|просп\.|пр-т)\s*[А-ЯЁа-яё\d-]+"
    r"(?:\s+[А-ЯЁа-яё\d-]+){0,2}\s*,?\s*(?:(?:д\.|дом)\s*\d+)?"
    r"|(?:ул\.|улица|пер\.|просп\.|пр-т)\s*[А-ЯЁа-яё\d-]+"
    r"(?:\s+[А-ЯЁа-яё\d-]+){0,2}\s*,?\s*(?:(?:д\.|дом)\s*\d+)?"
    # Отдельный город: латиница нужна для обезличенных шаблонов вида «г. N-ск».
    r"|(?:г\.|город)[ \t]*[А-ЯЁA-Z][а-яёa-z-]+",
    re.IGNORECASE,
)
_PHONE = re.compile(r"\+?7[\s(-]?\d{3}[)\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}\b")
_IDENT = re.compile(
    r"\b\d{3}[- ]?\d{3}[- ]?\d{3}[- ]?\d{2}\b"
    r"|\b\d{4}\s?\d{6}\b|\b\d{10}\b|\b\d{12}\b"
)
# Номер дела — не персональные данные, но и не свободный реквизит для
# внешней модели. Выделяем его отдельной категорией ДЕЛО, чтобы он не
# выглядел остаточными PII в каждом документе (см. extend).
_CASE_NUMBER = re.compile(
    r"(?i)(?:(?:уголовн[а-яё]+[ \t]+)?дел[оа]|№[ \t]*дела)[ \t]*№?[ \t]*"
    r"([А-ЯЁA-Z0-9][А-ЯЁA-Z0-9-]*/\d{4}(?:/[А-ЯЁA-Z0-9-]+)?)"
)
# Тот же номер без подписи: «1-247/2026».
_CASE_NUMBER_PLAIN = re.compile(r"\b\d{1,3}-\d{1,4}/\d{4}\b")
# Требуем цифру в номере: иначе «N-ск» из шаблона места превращался в ДОК.
_DOCNO = re.compile(r"(?:№[ \t]*|\bN[ \t]*)(?=[^\s]*\d)[\dА-Яа-яA-Za-z\-/]{2,24}")
_DATE_DOT = re.compile(r"\b(\d{1,2})[.](\d{1,2})[.](\d{4})\b")
_DATE_ISO = re.compile(r"\b((?:19|20)\d{2})-(\d{1,2})-(\d{1,2})\b")
_MONTHS = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)
_DATE_WORD = re.compile(
    r"\b(\d{1,2})\s+(" + "|".join(_MONTHS) + r")\s+(\d{4})(?:\s*(?:года|г\.))?",
    re.IGNORECASE,
)


@lru_cache(maxsize=4096)
def _surname_tag(word: str) -> bool | None:
    """Отличить фамилию от нарицательного слова по словарю pymorphy.

    Окончания -ов/-ев/-ин сами по себе ловят «слов», «документов»,
    «владельцев». Поэтому решает морфологический тег ``Surn``. ``None``
    означает, что словарь недоступен: вызывающий код откатывается к
    прежнему шаблону и не маскирует больше, чем раньше.
    """
    try:
        from app.drafting.morphology import _analyzer

        analyzer = _analyzer()
    except Exception:  # noqa: BLE001 - морфология необязательна для запуска
        return None
    try:
        parses = analyzer.parse(word)
    except Exception:  # noqa: BLE001 - повреждённый словарь не должен ронять vault
        return None
    return any("Surn" in parse.tag for parse in parses)


def _looks_like_surname(word: str) -> bool:
    tagged = _surname_tag(word)
    if tagged is not None:
        return tagged
    return _SURNAME.fullmatch(word) is not None


def _is_full_name(match: re.Match[str]) -> bool:
    surname, patronymic = match.group(1), match.group(3)
    if _PATRONYMIC_TAIL.search(patronymic) is None:
        return False
    # Для полностью строчной записи одного окончания мало: «слов иван
    # иванович» не должен превратиться в ЛИЦО. Заглавное имя принимаем
    # без словаря, чтобы не потерять редкую настоящую фамилию.
    if surname[:1].islower():
        return _looks_like_surname(surname)
    return True


def _is_context_name(match: re.Match[str]) -> bool:
    parts = match.group(1).split()
    return len(parts) == 2 and _PATRONYMIC_TAIL.search(parts[-1]) is not None


class VaultUnavailableError(RuntimeError):
    """Vault нельзя безопасно прочитать или сохранить."""


# Имя из исходной поставки сохранено для совместимости импортов.
VaultUnavailable = VaultUnavailableError


@dataclass
class Entry:
    token: str
    kind: str
    value: str
    variants: tuple[str, ...] = ()


@dataclass
class MaskReport:
    replaced: int = 0
    kinds: dict[str, int] = field(default_factory=dict)
    # Только категории: сырые найденные PII не попадают в отчёты и логи.
    leaks: list[str] = field(default_factory=list)


def _require_cipher() -> type[Fernet]:
    try:
        from cryptography.fernet import Fernet
    except ImportError as exc:
        raise VaultUnavailableError(
            "Шифрование vault недоступно. Установите cryptography; "
            "работа с уголовным контуром заблокирована."
        ) from exc
    return Fernet


def new_key() -> bytes:
    """Случайный ключ для низкоуровневого save/load.

    Маршрут приложения использует open_or_create() и не сохраняет этот ключ.
    Функция нужна для проверки криптографического контейнера и миграций.
    """
    return _require_cipher().generate_key()


def new_salt() -> bytes:
    return secrets.token_bytes(_SALT_BYTES)


def derive_key(secret: str, salt: bytes) -> bytes:
    """Вывести per-case ключ; соль хранится в открытом заголовке vault."""
    if len(secret) < _MIN_SECRET_CHARS:
        raise VaultUnavailableError(
            "CRIMINAL_VAULT_SECRET не задан или слишком короток. "
            "Задайте секрет установки длиной не менее 32 символов."
        )
    if len(salt) != _SALT_BYTES:
        raise VaultUnavailableError("Некорректная соль vault.")
    try:
        raw = hashlib.scrypt(
            secret.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32,
        )
    except (ValueError, MemoryError) as exc:
        raise VaultUnavailableError("Не удалось вывести ключ vault.") from exc
    return base64.urlsafe_b64encode(raw)


def _validate_case_id(case_id: str) -> None:
    if not case_id or len(case_id) > 128 or not re.fullmatch(r"[A-Za-z0-9_-]+", case_id):
        raise VaultUnavailableError("Некорректный идентификатор дела для vault.")


def _write_temporary(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent,
    )
    temporary_path = Path(temporary)
    with os.fdopen(descriptor, "wb") as stream:
        os.chmod(temporary_path, 0o600)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    return temporary_path


def _atomic_write(path: Path, data: bytes) -> None:
    """Заменить контейнер только после полной записи временного файла."""
    if path.suffix.lower() == ".key":
        raise VaultUnavailableError("Открытый key-файл запрещён.")
    temporary_path = _write_temporary(path, data)
    try:
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _atomic_create(path: Path, data: bytes) -> bool:
    """Создать файл без перезаписи победившего параллельного запроса."""
    if path.suffix.lower() == ".key":
        raise VaultUnavailableError("Открытый key-файл запрещён.")
    temporary_path = _write_temporary(path, data)
    try:
        os.link(temporary_path, path)
    except FileExistsError:
        return False
    finally:
        temporary_path.unlink(missing_ok=True)
    return True


def _name_variants(name: str) -> tuple[str, ...]:
    """Падежные формы подтверждённого ФИО и его устойчивых частей."""
    parts = name.split()
    variants = {part for part in (parts[0], parts[-1]) if len(part) >= 3}
    if len(parts) >= 3:
        variants.add(parts[1])
    try:
        from app.drafting.morphology import name_variants

        variants.update(name_variants(name))
        for part in tuple(variants):
            variants.update(name_variants(part))
    except (ImportError, ValueError):
        return tuple(sorted(variants - {name}, key=lambda value: (-len(value), value)))
    return tuple(sorted(variants - {name}, key=lambda value: (-len(value), value)))


@dataclass
class CaseVault:
    case_id: str
    epoch: date
    entries: list[Entry] = field(default_factory=list)
    # Только даты, действительно встреченные в материалах этого дела.
    # Смещение, выдуманное моделью, не должно превращаться в календарную дату.
    date_offsets: set[int] = field(default_factory=set)

    @classmethod
    def build(cls, case_id: str, texts: list[str], *, epoch: date | None = None) -> CaseVault:
        """Собрать словарь сущностей; эпоха случайна и не выводится из case_id."""
        _validate_case_id(case_id)
        base = epoch or (date(1995, 1, 1) + timedelta(days=secrets.randbelow(7305)))
        vault = cls(case_id=case_id, epoch=base)
        vault.extend(texts)
        return vault

    def extend(self, texts: list[str]) -> None:
        """Добавить новые документы, не меняя уже выданные токены.

        Номер уголовного дела не является персональными данными, но и не
        должен уходить внешней модели как свободный реквизит. Он получает
        отдельную категорию ``ДЕЛО``: иначе каждый документ с шапкой
        «Уголовное дело № …» блокировался бы как остаточные PII, хотя
        настоящих PII в нём уже нет.
        """
        seen = {entry.value for entry in self.entries}
        counters: dict[str, int] = {}
        for entry in self.entries:
            prefix = f"[{entry.kind}-"
            counters[entry.kind] = max(
                counters.get(entry.kind, 0), int(entry.token[len(prefix):-1]),
            )

        def add(kind: str, value: str, variants: tuple[str, ...] = ()) -> None:
            clean = " ".join(value.split()).strip(" ,.;:")
            if kind == "ЛИЦО":
                # «Лист дела», «Том 2» — структура документа, не человек.
                # Из падежных форм полного ФИО тоже убираем такие слова.
                if clean.casefold() in _DOC_WORDS:
                    return
                variants = tuple(
                    item for item in variants if item.casefold() not in _DOC_WORDS
                )
            if len(clean) < 3 or clean in seen:
                return
            counters[kind] = counters.get(kind, 0) + 1
            token = f"[{kind}-{counters[kind]}]"
            seen.add(clean)
            self.entries.append(Entry(token, kind, clean, variants))

        blob = "\n".join(texts)
        for match in _DATE_DOT.finditer(blob):
            day, month, year = map(int, match.groups())
            try:
                self.date_offsets.add((date(year, month, day) - self.epoch).days)
            except ValueError:
                continue
        for match in _DATE_ISO.finditer(blob):
            year, month, day = map(int, match.groups())
            try:
                self.date_offsets.add((date(year, month, day) - self.epoch).days)
            except ValueError:
                continue
        for match in _DATE_WORD.finditer(blob):
            day_raw, month_name, year_raw = match.groups()
            month = next(
                (index + 1 for index, name in enumerate(_MONTHS)
                 if month_name.lower().startswith(name[:4])),
                0,
            )
            try:
                value = date(int(year_raw), month, int(day_raw))
                self.date_offsets.add((value - self.epoch).days)
            except ValueError:
                continue
        case_spans: list[tuple[int, int]] = []
        for match in _CASE_NUMBER.finditer(blob):
            add("ДЕЛО", match.group(1))
            case_spans.append(match.span())
        for match in _CASE_NUMBER_PLAIN.finditer(blob):
            if any(match.start() < end and match.end() > start for start, end in case_spans):
                continue
            add("ДЕЛО", match.group(0))
            case_spans.append(match.span())
        for match in _ORG.finditer(blob):
            add("ОРГ", match.group(0))
        full_names = [match for match in _FIO.finditer(blob) if _is_full_name(match)]
        short_names = list(_FIO_SHORT.finditer(blob))
        context_names = [match for match in _CONTEXT_NAME.finditer(blob) if _is_context_name(match)]
        name_spans = [
            (match.start(), match.end()) for match in (*full_names, *short_names)
        ]
        # У контекстного совпадения сам match нулевой (lookahead); реальный
        # диапазон даёт группа с именем и отчеством.
        name_spans.extend(match.span(1) for match in context_names)
        for match in full_names:
            name = match.group(0)
            add("ЛИЦО", name, _name_variants(name))
        for match in short_names:
            add("ЛИЦО", match.group(0))
        for match in context_names:
            # Без падежных вариантов: иначе «Тест»/«Пробный» снова станут
            # самостоятельными ЛИЦАМИ во всех документах дела.
            add("ЛИЦО", match.group(1))
        for match in _SURNAME.finditer(blob):
            if any(match.start() < end and match.end() > start for start, end in name_spans):
                continue
            # Окончания -ов/-ев/-ин мало: без словарного тега Surn в ЛИЦО
            # попадали «слов», «документов», «владельцев», «Рассмотрев».
            if not _looks_like_surname(match.group(0)):
                continue
            add("ЛИЦО", match.group(0), _name_variants(match.group(0)))
        for pattern, kind in ((_ADDR, "АДРЕС"), (_PHONE, "ТЕЛ"), (_IDENT, "ИДЕНТ")):
            for match in pattern.finditer(blob):
                add(kind, match.group(0))
        for match in _DOCNO.finditer(blob):
            # Номер дела уже получил категорию ДЕЛО; не дублировать его как ДОК.
            if any(match.start() < end and match.end() > start for start, end in case_spans):
                continue
            add("ДОК", match.group(0))

    def mask(self, text: str) -> tuple[str, MaskReport]:
        report = MaskReport()
        out = text or ""

        def date_token(value: date) -> str:
            offset = (value - self.epoch).days
            self.date_offsets.add(offset)
            return f"[ДАТА:D{offset:+d}]"

        def replace_date(match: re.Match[str], groups: tuple[int, int, int]) -> str | None:
            year, month, day = groups
            try:
                value = date(year, month, day)
            except ValueError:
                return None
            report.replaced += 1
            report.kinds["ДАТА"] = report.kinds.get("ДАТА", 0) + 1
            return date_token(value)

        def sub_dot(match: re.Match[str]) -> str:
            day, month, year = map(int, match.groups())
            return replace_date(match, (year, month, day)) or match.group(0)

        def sub_iso(match: re.Match[str]) -> str:
            year, month, day = map(int, match.groups())
            return replace_date(match, (year, month, day)) or match.group(0)

        def sub_word(match: re.Match[str]) -> str:
            day, month_name, year = match.groups()
            month = next(
                (index + 1 for index, name in enumerate(_MONTHS)
                 if month_name.lower().startswith(name[:4])),
                0,
            )
            return replace_date(match, (int(year), month, int(day))) or match.group(0)

        # Даты заменяются раньше цифровых идентификаторов.
        out = _DATE_DOT.sub(sub_dot, out)
        out = _DATE_ISO.sub(sub_iso, out)
        out = _DATE_WORD.sub(sub_word, out)

        ordered = sorted(self.entries, key=lambda entry: -len(entry.value))
        for entry in ordered:
            for form in (entry.value, *entry.variants):
                if not form:
                    continue
                pattern = re.compile(rf"(?<!\w){re.escape(form)}(?!\w)", re.IGNORECASE)
                out, count = pattern.subn(entry.token, out)
                if count:
                    report.replaced += count
                    report.kinds[entry.kind] = report.kinds.get(entry.kind, 0) + count

        from app.criminal.policy import residual_pii
        from app.masking import MaskingError, assert_external_safe

        report.leaks = residual_pii(out)
        known_tokens = {entry.token for entry in self.entries}
        known_tokens.update(f"[ДАТА:D{offset:+d}]" for offset in self.date_offsets)
        if any(token not in known_tokens for token in TOKEN_CANDIDATE_RE.findall(out)):
            report.leaks.append("unknown_token")
        known_names = [
            form
            for entry in self.entries if entry.kind == "ЛИЦО"
            for form in (entry.value, *entry.variants)
        ]
        try:
            assert_external_safe(out, known_names=known_names)
        except MaskingError:
            # Категории guard не возвращают сырые значения; локальный отчёт
            # отмечает только факт остаточных PII.
            report.leaks.append("external_guard")
        report.leaks = list(dict.fromkeys(report.leaks))
        return out, report

    def unmask(self, text: str) -> tuple[str, list[str]]:
        """Вернуть только известные токены этого дела; чужие и новые — блок."""
        known = {entry.token: entry.value for entry in self.entries}
        problems: list[str] = []

        def replace(match: re.Match[str]) -> str:
            token = match.group(0)
            if token in known:
                return known[token]
            if token.startswith("[ДАТА:D"):
                try:
                    offset = int(token[7:-1])
                    if offset not in self.date_offsets:
                        problems.append(f"неизвестный токен {token}")
                        return token
                    value = self.epoch + timedelta(days=offset)
                except (ValueError, OverflowError):
                    problems.append("некорректное смещение даты")
                    return token
                return value.strftime("%d.%m.%Y")
            problems.append(f"неизвестный токен {token}")
            return token

        return TOKEN_CANDIDATE_RE.sub(replace, text or ""), problems

    def _payload(self) -> dict[str, object]:
        return {
            "case_id": self.case_id,
            "epoch": self.epoch.isoformat(),
            "date_offsets": sorted(self.date_offsets),
            "entries": [
                {
                    "token": entry.token,
                    "kind": entry.kind,
                    "value": entry.value,
                    "variants": list(entry.variants),
                }
                for entry in self.entries
            ],
        }

    @staticmethod
    def _encrypt(vault: CaseVault, key: bytes) -> bytes:
        fernet = _require_cipher()(key)
        payload = json.dumps(vault._payload(), ensure_ascii=False).encode("utf-8")
        return fernet.encrypt(payload)

    @staticmethod
    def _decrypt(data: bytes, key: bytes) -> dict[str, object]:
        fernet = _require_cipher()(key)
        try:
            decoded = json.loads(fernet.decrypt(data).decode("utf-8"))
        except Exception as exc:
            raise VaultUnavailableError("Vault повреждён или ключ не подходит.") from exc
        if not isinstance(decoded, dict):
            raise VaultUnavailableError("Некорректная структура vault.")
        return decoded

    def save(self, path: Path, key: bytes) -> None:
        """Атомарно сохранить шифрованный контейнер без открытого key-файла."""
        _atomic_write(path, self._encrypt(self, key))

    @classmethod
    def load(cls, path: Path, key: bytes, *, expected_case_id: str | None = None) -> CaseVault:
        if expected_case_id is not None:
            _validate_case_id(expected_case_id)
        if not path.is_file() or path.stat().st_size > _MAX_VAULT_BYTES:
            raise VaultUnavailableError("Vault отсутствует или превышает допустимый размер.")
        data = cls._decrypt(path.read_bytes(), key)
        return cls._from_payload(data, expected_case_id=expected_case_id)

    @classmethod
    def _from_payload(
        cls, data: dict[str, object], *, expected_case_id: str | None = None,
    ) -> CaseVault:
        case_id = data.get("case_id")
        epoch_raw = data.get("epoch")
        entries_raw = data.get("entries")
        offsets_raw = data.get("date_offsets", [])
        if (
            not isinstance(case_id, str)
            or not isinstance(epoch_raw, str)
            or not isinstance(entries_raw, list)
            or not isinstance(offsets_raw, list)
            or not all(
                isinstance(offset, int) and not isinstance(offset, bool)
                for offset in offsets_raw
            )
        ):
            raise VaultUnavailableError("Некорректная структура vault.")
        _validate_case_id(case_id)
        if expected_case_id is not None and case_id != expected_case_id:
            raise VaultUnavailableError("Vault принадлежит другому делу.")
        try:
            epoch = date.fromisoformat(epoch_raw)
        except ValueError as exc:
            raise VaultUnavailableError("Некорректная эпоха vault.") from exc
        entries: list[Entry] = []
        seen_tokens: set[str] = set()
        for raw in entries_raw:
            if not isinstance(raw, dict):
                raise VaultUnavailableError("Некорректная запись vault.")
            token = raw.get("token")
            kind = raw.get("kind")
            value = raw.get("value")
            variants_raw = raw.get("variants", [])
            if (
                not isinstance(token, str)
                or not isinstance(kind, str)
                or kind not in _TOKEN_KINDS
                or re.fullmatch(rf"\[{kind}-\d{{1,3}}\]", token) is None
                or not isinstance(value, str)
                or not value
                or token in seen_tokens
                or not isinstance(variants_raw, list)
                or not all(isinstance(item, str) for item in variants_raw)
            ):
                raise VaultUnavailableError("Некорректная запись vault.")
            seen_tokens.add(token)
            entries.append(Entry(
                token, kind, value, tuple(str(item) for item in variants_raw),
            ))
        return cls(
            case_id=case_id,
            epoch=epoch,
            entries=entries,
            date_offsets={int(offset) for offset in offsets_raw},
        )

    def _sealed_bytes(self, secret: str) -> bytes:
        salt = new_salt()
        encrypted = self._encrypt(self, derive_key(secret, salt))
        return _VAULT_MAGIC + salt + encrypted

    def save_with_secret(self, path: Path, secret: str) -> None:
        """Записать vault: случайная соль в заголовке, ключ только в памяти."""
        _atomic_write(path, self._sealed_bytes(secret))

    @classmethod
    def load_with_secret(
        cls, path: Path, secret: str, *, expected_case_id: str,
    ) -> CaseVault:
        _validate_case_id(expected_case_id)
        if not path.is_file() or path.stat().st_size > _MAX_VAULT_BYTES:
            raise VaultUnavailableError("Vault отсутствует или превышает допустимый размер.")
        raw = path.read_bytes()
        header_size = len(_VAULT_MAGIC) + _SALT_BYTES
        if len(raw) <= header_size or not raw.startswith(_VAULT_MAGIC):
            raise VaultUnavailableError("Неподдерживаемый формат vault.")
        salt = raw[len(_VAULT_MAGIC):header_size]
        data = cls._decrypt(raw[header_size:], derive_key(secret, salt))
        return cls._from_payload(data, expected_case_id=expected_case_id)

    @classmethod
    def open_or_create(
        cls, path: Path, *, case_id: str, texts: list[str], secret: str,
    ) -> CaseVault:
        """Открыть существующий vault либо создать новый; открытых ключей нет."""
        _validate_case_id(case_id)
        if len(secret) < _MIN_SECRET_CHARS:
            raise VaultUnavailableError(
                "CRIMINAL_VAULT_SECRET не задан или слишком короток. "
                "Задайте секрет установки длиной не менее 32 символов."
            )
        _require_cipher()
        if path.exists():
            return cls.load_with_secret(path, secret, expected_case_id=case_id)
        vault = cls.build(case_id, texts)
        if _atomic_create(path, vault._sealed_bytes(secret)):
            return vault
        # Параллельный запрос создал vault первым: используем его токены,
        # а не свой несохранённый набор.
        return cls.load_with_secret(path, secret, expected_case_id=case_id)
