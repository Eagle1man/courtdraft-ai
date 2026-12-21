"""Локальный веб-портал юридической приёмки официального реестра редакций норм.

По умолчанию портал работает только на loopback-адресе (127.0.0.1 / localhost /
::1). Для просмотра с телефона в домашней сети или через Tailscale его можно
запустить с ``--host 0.0.0.0``: тогда вход закрыт кодом доступа (генерируется
автоматически, если не задан ``--access-code``), а данные по-прежнему читаются
только с этого компьютера. Облачные сервисы не используются. Портал показывает
данные реестра ``backend/data/law_editions/registry.json``, даёт заказчику
сверить выборку записей по официальному источнику, заполнить чек-лист и
подписать акт простой электронной подписью (ввод ФИО + явное подтверждение).

Подписанные акты сохраняются локально (JSON + Markdown) в
``artifacts/acceptance/`` (каталог вне git). Это не КЭП и не юридическое
заключение: акт фиксирует решение уполномоченного человека по приёмке
реестра. ФИО и замечания не выводятся в stdout/логи.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import sys
import tempfile
import threading
import time
from datetime import UTC, date, datetime
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address, ip_network
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, urlparse

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_ROOT.parent
ASSETS_DIR = Path(__file__).resolve().parent / "legal_acceptance_assets"
DEFAULT_REGISTRY_PATH = BACKEND_ROOT / "data" / "law_editions" / "registry.json"
DEFAULT_ACCEPTANCE_DIR = PROJECT_ROOT / "artifacts" / "acceptance"

PORTAL_VERSION = "1.1.3"
MAX_BODY_BYTES = 65536
MAX_TEXT_LEN = 4000
MAX_NAME_LEN = 200
ID_RE = re.compile(r"^act-\d{8}-\d{6}-[0-9a-f]{6}$")
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
NETWORK_BIND_HOSTS = frozenset(
    {"0.0.0.0", "::"}  # noqa: S104 - сеть только явно и всегда с кодом доступа
)
_TAILSCALE_NET = ip_network("100.64.0.0/10")
ACCESS_COOKIE_NAME = "portal_access"
ACCESS_COOKIE_MAX_AGE = 12 * 3600
ACCESS_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
ACCESS_CODE_LENGTH = 8
MIN_ACCESS_CODE_LENGTH = 6
MAX_UNLOCK_ATTEMPTS = 10
# Общий предохранитель выше лимита на клиента: чужой перебор не должен
# блокировать вход с доверенного устройства, но бесконечный поток попыток режется.
MAX_GLOBAL_UNLOCK_ATTEMPTS = 50
UNLOCK_WINDOW_SECONDS = 60

DECISION_LABELS: dict[str, str] = {
    "accepted": "Принять реестр (для пилотных дел)",
    "accepted_with_remarks": "Принять реестр с замечаниями",
    "rejected": "Отклонить приёмку реестра",
}

REQUIRES_REMARKS = frozenset({"accepted_with_remarks", "rejected"})
REQUIRES_ALL_CHECKS = frozenset({"accepted", "accepted_with_remarks"})

CHECKLIST: tuple[tuple[str, str, str], ...] = (
    (
        "registry_sha",
        "Реестр получен и идентифицирован",
        "Сверить SHA-256 и размер файла с пакетом приёмки (разделы 3 и 7).",
    ),
    (
        "schema_valid",
        "Реестр валиден по схеме и проверкам",
        "Выполнить python scripts\\law_editions_admin.py check (из backend); записи не повреждены.",
    ),
    (
        "gk_sample",
        "Выборка ГК: заём, проценты, неустойка",
        "Открыть source URL для ст. 807, 809, 810, 333, 395 ГК и сверить edition_label/периоды.",
    ),
    (
        "gpk_sample",
        "Выборка ГПК: иск, процессуальные сроки",
        "Открыть source URL для ст. 131, 132, 333, 395 ГПК и сверить edition_label/периоды.",
    ),
    (
        "nk_sample",
        "Выборка НК: государственная пошлина",
        "Открыть source URL для ст. 333.19 НК и сверить edition_label/период.",
    ),
    (
        "sk_sample",
        "Выборка СК: семья, алименты, раздел",
        "Открыть source URL для ст. 34, 38, 39, 80, 81, 119 СК и сверить edition_label/периоды.",
    ),
    (
        "periods_sufficient",
        "Периоды действия понятны и достаточны для пилота",
        "Нужные даты пилотных дел попадают в подтверждённые периоды; вне периодов — fail-closed.",
    ),
    (
        "limits_accepted",
        "Ограничения пакета приняты",
        "Реестр — подтверждение официальной сверки, не юридическое заключение; "
        "дата сведённой редакции не равна дате каждой поправки.",
    ),
    (
        "scope_fixed",
        "Объём пилотной приёмки зафиксирован",
        "Пилотные дела/нормы и синхронизированные даты приняты; "
        "иные коды и даты требуют отдельного sync.",
    ),
    (
        "conditions_fixed",
        "Замечания и условия применения зафиксированы",
        "Внесены в форму ниже; для «принять с замечаниями» или «отклонить» замечания обязательны.",
    ),
)
CHECKLIST_IDS = tuple(item[0] for item in CHECKLIST)

PILOT_NORMS: tuple[tuple[str, str], ...] = (
    ("ГК", "807"),
    ("ГК", "809"),
    ("ГК", "810"),
    ("ГК", "333"),
    ("ГК", "395"),
    ("ГПК", "131"),
    ("ГПК", "132"),
    ("ГПК", "333"),
    ("ГПК", "395"),
    ("НК", "333.19"),
    ("СК", "34"),
    ("СК", "38"),
    ("СК", "39"),
    ("СК", "80"),
    ("СК", "81"),
    ("СК", "119"),
)

DEFAULT_SCOPE = (
    "Пилотные дела по нормам ГК РФ, ГПК РФ, СК РФ и НК РФ (ст. 333.19); "
    "периоды реестра, синхронизированные на 2026-12-19."
)
DEFAULT_CONDITIONS = (
    "Приняты ограничения пакета приёмки: реестр — подтверждение официальной "
    "сверки, а не юридическое заключение по делу; дата сведённой редакции не "
    "тождественна дате вступления в силу каждой поправки; спорные даты и "
    "редакции требуют проверки специалистом."
)

CSP_HEADER = (
    "default-src 'self'; script-src 'self'; style-src 'self'; "
    "img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)


class PortalError(Exception):
    """Ожидаемая ошибка портала с безопасным сообщением пользователю."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _clean_single_line(
    value: Any, *, field: str, min_len: int = 1, max_len: int = MAX_NAME_LEN
) -> str:
    if not isinstance(value, str):
        raise PortalError(400, f"Поле «{field}» должно быть строкой.")
    text = " ".join(value.split())
    if len(text) < min_len:
        raise PortalError(400, f"Заполните поле «{field}».")
    if len(text) > max_len:
        raise PortalError(400, f"Поле «{field}» слишком длинное (максимум {max_len} символов).")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise PortalError(400, f"Поле «{field}» содержит недопустимые управляющие символы.")
    return text


def _clean_multiline(value: Any, *, field: str, max_len: int = MAX_TEXT_LEN) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise PortalError(400, f"Поле «{field}» должно быть строкой.")
    text = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) > max_len:
        raise PortalError(400, f"Поле «{field}» слишком длинное (максимум {max_len} символов).")
    if any((ord(ch) < 9 or 13 < ord(ch) < 32) or ord(ch) == 127 for ch in text):
        raise PortalError(400, f"Поле «{field}» содержит недопустимые управляющие символы.")
    return text


def _article_sort_key(article: str) -> tuple[int, float, str]:
    raw = str(article).strip()
    try:
        return (0, float(raw), raw)
    except ValueError:
        return (1, 0.0, raw)


def _md_cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", "<br>")


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        tmp_path.replace(path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _generate_access_code() -> str:
    return "".join(secrets.choice(ACCESS_CODE_ALPHABET) for _ in range(ACCESS_CODE_LENGTH))


def _normalize_access_code(value: str | None) -> str:
    return "".join((value or "").split()).upper()


class AcceptanceState:
    """Состояние портала: реестр, каталог актов, токен от CSRF, код доступа."""

    registry_path: Path
    acceptance_dir: Path
    assets_dir: Path
    token: str
    access_code: str | None
    network_access: bool
    session_token: str

    def __init__(
        self,
        registry_path: Path | str,
        acceptance_dir: Path | str,
        assets_dir: Path | str = ASSETS_DIR,
        token: str = "",
        access_code: str | None = None,
        network_access: bool = False,
    ) -> None:
        self.registry_path = Path(registry_path)
        self.acceptance_dir = Path(acceptance_dir)
        self.assets_dir = Path(assets_dir)
        self.token = token or secrets.token_urlsafe(32)
        normalized_code = _normalize_access_code(access_code)
        if normalized_code and len(normalized_code) < MIN_ACCESS_CODE_LENGTH:
            raise ValueError(
                f"код доступа слишком короткий (минимум {MIN_ACCESS_CODE_LENGTH} символов)"
            )
        self.access_code = normalized_code or None
        self.network_access = network_access
        self.session_token = secrets.token_urlsafe(32)
        self._auth_lock = threading.Lock()
        self._failed_unlocks: list[float] = []
        self._failed_by_client: dict[str, list[float]] = {}
        raw = self.registry_path.read_bytes()
        self._registry_bytes = raw
        self._registry_sha256 = hashlib.sha256(raw).hexdigest()
        try:
            registry = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"реестр не является корректным JSON: {exc}") from exc
        if not isinstance(registry, dict) or registry.get("schema_version") != 1:
            raise ValueError("реестр: неподдерживаемая schema_version")
        entries = registry.get("entries")
        if not isinstance(entries, list):
            raise ValueError("реестр: entries должен быть списком")
        for index, entry in enumerate(entries):
            if not isinstance(entry, dict):
                raise ValueError(f"реестр: запись {index} не объект")
            for key in (
                "code",
                "article",
                "edition_label",
                "effective_from",
                "source",
                "confirmed",
            ):
                if key not in entry:
                    raise ValueError(f"реестр: в записи {index} нет поля {key}")
            source = entry.get("source")
            if not isinstance(source, dict) or not str(source.get("url_or_id", "")).strip():
                raise ValueError(f"реестр: в записи {index} нет source.url_or_id")
        self._registry = registry
        self._entries = entries
        self._summary_cache = self._build_summary(entries)
        self._pilot_cache = self._build_pilot_norms(entries)

    # ── Доступ (код + cookie) ────────────────────────────────────────────
    @property
    def access_required(self) -> bool:
        return self.access_code is not None

    def check_session(self, cookie_value: str | None) -> bool:
        if self.access_code is None:
            return True
        if not cookie_value:
            return False
        return hmac.compare_digest(cookie_value, self.session_token)

    def try_unlock(self, candidate: Any, *, client_key: str = "") -> tuple[bool, int]:
        """Проверить код доступа. Возвращает (успех, retry_after_секунд)."""
        if self.access_code is None:
            return True, 0
        now = time.monotonic()
        with self._auth_lock:
            self._failed_unlocks = [
                stamp for stamp in self._failed_unlocks if now - stamp < UNLOCK_WINDOW_SECONDS
            ]
            # Лимит отдельно по клиенту, чтобы чужой перебор не блокировал
            # вход с доверенного телефона (и наоборот).
            client_failed = self._failed_by_client.get(client_key, []) if client_key else []
            client_failed = [
                stamp for stamp in client_failed if now - stamp < UNLOCK_WINDOW_SECONDS
            ]
            if client_key:
                if client_failed:
                    self._failed_by_client[client_key] = client_failed
                else:
                    self._failed_by_client.pop(client_key, None)
            global_limit = MAX_GLOBAL_UNLOCK_ATTEMPTS if client_key else MAX_UNLOCK_ATTEMPTS
            for stamps, limit in (
                (self._failed_unlocks, global_limit),
                (client_failed, MAX_UNLOCK_ATTEMPTS),
            ):
                if len(stamps) >= limit:
                    window_start = stamps[-limit]
                    retry_after = int(UNLOCK_WINDOW_SECONDS - (now - window_start))
                    return False, max(1, retry_after)
            value = _normalize_access_code(candidate if isinstance(candidate, str) else "")
            if hmac.compare_digest(value, self.access_code):
                self._failed_unlocks.clear()
                if client_key:
                    self._failed_by_client.pop(client_key, None)
                return True, 0
            self._failed_unlocks.append(now)
            if client_key:
                self._failed_by_client.setdefault(client_key, []).append(now)
            return False, 0

    # ── Реестр ──────────────────────────────────────────────────────────
    @property
    def registry_sha256(self) -> str:
        return self._registry_sha256

    @property
    def entries(self) -> list[dict[str, Any]]:
        return self._entries

    def _build_summary(self, entries: list[dict[str, Any]]) -> dict[str, Any]:
        by_code: dict[str, int] = {}
        unique_norms: set[tuple[str, str]] = set()
        confirmed = 0
        confirmed_at: list[str] = []
        effective_dates: set[str] = set()
        sources: set[str] = set()
        for entry in entries:
            code = str(entry.get("code", "")).strip()
            article = str(entry.get("article", "")).strip()
            by_code[code] = by_code.get(code, 0) + 1
            unique_norms.add((code, article))
            if entry.get("confirmed") is True:
                confirmed += 1
            stamp = entry.get("confirmed_at")
            if isinstance(stamp, str) and stamp:
                confirmed_at.append(stamp)
            start = entry.get("effective_from")
            if isinstance(start, str) and start:
                effective_dates.add(start)
            source = entry.get("source")
            if isinstance(source, dict) and source.get("name"):
                sources.add(str(source["name"]))
        return {
            "schema_version": 1,
            "entries": len(entries),
            "confirmed": confirmed,
            "unconfirmed": len(entries) - confirmed,
            "unique_norms": len(unique_norms),
            "by_code": dict(sorted(by_code.items())),
            "effective_dates": sorted(effective_dates),
            "confirmed_at_min": min(confirmed_at) if confirmed_at else None,
            "confirmed_at_max": max(confirmed_at) if confirmed_at else None,
            "source_names": sorted(sources),
            "size_bytes": len(self._registry_bytes),
            "sha256": self._registry_sha256,
            "registry_file": "backend/data/law_editions/registry.json",
        }

    def _build_pilot_norms(self, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        grouped: dict[tuple[str, str], list[dict[str, Any]]] = {key: [] for key in PILOT_NORMS}
        for entry in entries:
            key = (str(entry.get("code", "")), str(entry.get("article", "")))
            if key in grouped:
                grouped[key].append(self._public_entry(entry))
        result: list[dict[str, Any]] = []
        for code, article in PILOT_NORMS:
            records = sorted(
                grouped[(code, article)],
                key=lambda item: (str(item["effective_from"]), str(item["effective_to"] or "")),
            )
            result.append(
                {
                    "code": code,
                    "article": article,
                    "entries": records,
                }
            )
        return result

    @staticmethod
    def _public_entry(entry: dict[str, Any]) -> dict[str, Any]:
        raw_source = entry.get("source")
        source: dict[str, Any] = (
            cast(dict[str, Any], raw_source) if isinstance(raw_source, dict) else {}
        )
        return {
            "code": str(entry.get("code", "")),
            "article": str(entry.get("article", "")),
            "edition_label": str(entry.get("edition_label", "")),
            "effective_from": str(entry.get("effective_from", "")),
            "effective_to": entry.get("effective_to"),
            "source_name": str(source.get("name", "")),
            "source_url": str(source.get("url_or_id", "")),
            "confirmed": entry.get("confirmed") is True,
            "confirmed_at": entry.get("confirmed_at"),
        }

    def summary(self) -> dict[str, Any]:
        """Публичная сводка для страницы (без ПДн и без текстов дел)."""
        summary = dict(self._summary_cache)
        summary["registry_sha256"] = self.registry_sha256
        summary["checklist"] = [
            {"id": item_id, "title": title, "how": how} for item_id, title, how in CHECKLIST
        ]
        summary["pilot_norms"] = self._pilot_cache
        summary["decisions"] = [
            {"id": key, "label": value} for key, value in DECISION_LABELS.items()
        ]
        summary["defaults"] = {
            "scope": DEFAULT_SCOPE,
            "conditions": DEFAULT_CONDITIONS,
            "role": "",
        }
        summary["today"] = date.today().isoformat()
        summary["portal_version"] = PORTAL_VERSION
        summary["acceptance_dir"] = self._display_path(self.acceptance_dir)
        summary["latest"] = self.latest()
        return summary

    def search(
        self,
        *,
        code: str = "",
        article: str = "",
        page: int = 1,
        page_size: int = 25,
    ) -> dict[str, Any]:
        code = code.strip()
        article = article.strip().casefold()
        page = max(1, page)
        page_size = max(1, min(100, page_size))
        matches = [
            entry
            for entry in self.entries
            if (not code or str(entry.get("code", "")) == code)
            and (not article or article in str(entry.get("article", "")).casefold())
        ]
        matches.sort(
            key=lambda entry: (
                str(entry.get("code", "")),
                _article_sort_key(str(entry.get("article", ""))),
                str(entry.get("effective_from", "")),
            )
        )
        total = len(matches)
        total_pages = max(1, (total + page_size - 1) // page_size)
        if page > total_pages:
            page = total_pages
        start = (page - 1) * page_size
        items = [self._public_entry(entry) for entry in matches[start : start + page_size]]
        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "items": items,
            "codes": sorted({str(entry.get("code", "")) for entry in self.entries}),
        }

    # ── Акты приёмки ────────────────────────────────────────────────────
    @staticmethod
    def _display_path(path: Path) -> str:
        try:
            return path.resolve().relative_to(PROJECT_ROOT.resolve()).as_posix()
        except ValueError:
            return str(path)

    def _record_paths(self, act_id: str) -> tuple[Path, Path]:
        return (
            self.acceptance_dir / f"{act_id}.json",
            self.acceptance_dir / f"{act_id}.md",
        )

    def get_acceptance(self, act_id: str) -> dict[str, Any] | None:
        if not ID_RE.fullmatch(act_id):
            return None
        json_path, _ = self._record_paths(act_id)
        if not json_path.is_file():
            return None
        try:
            record = json.loads(json_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return record if isinstance(record, dict) else None

    def latest(self) -> dict[str, Any] | None:
        if not self.acceptance_dir.is_dir():
            return None
        candidates = sorted(
            path for path in self.acceptance_dir.glob("act-*.json") if ID_RE.fullmatch(path.stem)
        )
        found: list[tuple[str, int, dict[str, Any]]] = []
        for path in candidates:
            record = self.get_acceptance(path.stem)
            if record is None:
                continue
            try:
                mtime_ns = path.stat().st_mtime_ns
            except OSError:
                mtime_ns = 0
            found.append((str(record.get("signed_at") or ""), mtime_ns, record))
        if not found:
            return None
        # Сортировка по времени подписания, затем по mtime файла: два акта в
        # одну секунду не должны выбираться случайно по hex-суффиксу имени.
        return max(found, key=lambda item: (item[0], item[1]))[2]

    def markdown(self, act_id: str) -> str | None:
        if not ID_RE.fullmatch(act_id):
            return None
        _, md_path = self._record_paths(act_id)
        if md_path.is_file():
            try:
                return md_path.read_text(encoding="utf-8")
            except OSError:
                pass
        # Сбой между записью JSON и MD оставил акт без Markdown: достраиваем
        # его из сохранённого JSON, чтобы акт оставался скачиваемым.
        record = self.get_acceptance(act_id)
        if record is None:
            return None
        try:
            return self._render_markdown(record)
        except (KeyError, TypeError, ValueError):
            return None

    def submit(self, payload: Any) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise PortalError(400, "Ожидается JSON-объект.")
        client_sha = payload.get("registry_sha256")
        if not isinstance(client_sha, str) or not hmac.compare_digest(
            client_sha.strip().lower(), self.registry_sha256.lower()
        ):
            raise PortalError(
                409,
                "Реестр изменился после открытия страницы. "
                "Обновите страницу и проверьте данные повторно.",
            )
        decision = payload.get("decision")
        if not isinstance(decision, str) or decision not in DECISION_LABELS:
            raise PortalError(400, "Выберите одно из предложенных решений.")
        full_name = _clean_single_line(payload.get("full_name"), field="ФИО", min_len=2)
        role = _clean_single_line(payload.get("role"), field="Должность / роль", min_len=2)
        raw_date = payload.get("decision_date")
        if not isinstance(raw_date, str) or not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}", raw_date.strip()
        ):
            raise PortalError(400, "Укажите дату решения в формате ГГГГ-ММ-ДД.")
        try:
            decision_date = date.fromisoformat(raw_date.strip())
        except ValueError as exc:
            raise PortalError(400, "Укажите корректную дату решения.") from exc
        if decision_date > date.today():
            raise PortalError(400, "Дата решения не может быть в будущем.")
        scope = _clean_multiline(payload.get("scope"), field="Объём приёмки") or DEFAULT_SCOPE
        conditions = (
            _clean_multiline(payload.get("conditions"), field="Ограничения / условия")
            or DEFAULT_CONDITIONS
        )
        remarks = _clean_multiline(payload.get("remarks"), field="Замечания")
        if decision in REQUIRES_REMARKS and not remarks:
            label = DECISION_LABELS[decision]
            raise PortalError(
                400, f"Для решения «{label}» обязательно опишите замечания или причину."
            )
        raw_checklist = payload.get("checklist")
        if not isinstance(raw_checklist, dict):
            raise PortalError(400, "Заполните чек-лист приёмки.")
        checklist_checked: dict[str, bool] = {}
        for item_id, _, _ in CHECKLIST:
            value = raw_checklist.get(item_id)
            if not isinstance(value, bool):
                raise PortalError(
                    400, "Чек-лист заполнен не полностью: отметьте каждый пункт явно."
                )
            checklist_checked[item_id] = value
        if decision in REQUIRES_ALL_CHECKS and not all(checklist_checked.values()):
            raise PortalError(
                400,
                "Для принятия отметьте все пункты чек-листа (можно кнопкой «Отметить все пункты»).",
            )
        if payload.get("confirm") is not True:
            raise PortalError(
                400, "Нужно подтвердить ознакомление и решение (отметить итоговый флажок)."
            )
        signature_kind = payload.get("signature_kind", "simple_local_typed")
        if signature_kind != "simple_local_typed":
            raise PortalError(400, "Поддерживается только простая электронная подпись.")

        signed_at = datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
        self.acceptance_dir.mkdir(parents=True, exist_ok=True)
        while True:
            stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
            act_id = f"act-{stamp}-{secrets.token_hex(3)}"
            json_path, md_path = self._record_paths(act_id)
            if not json_path.exists() and not md_path.exists():
                break
        record: dict[str, Any] = {
            "schema_version": 1,
            "id": act_id,
            "signed_at": signed_at,
            "decision": decision,
            "decision_label": DECISION_LABELS[decision],
            "full_name": full_name,
            "role": role,
            "decision_date": decision_date.isoformat(),
            "scope": scope,
            "conditions": conditions,
            "remarks": remarks,
            "checklist": [
                {
                    "id": item_id,
                    "title": title,
                    "how": how,
                    "checked": checklist_checked[item_id],
                }
                for item_id, title, how in CHECKLIST
            ],
            "confirmation": (
                "Подтверждаю, что ознакомился(лась) с пакетом приёмки, лично проверил(а) "
                "выборку записей по официальным источникам и принимаю указанное решение. "
                "Подпись простая электронная (ввод ФИО + явное подтверждение), не КЭП."
            ),
            "signature": {
                "kind": "simple_local_typed",
                "is_qualified_electronic_signature": False,
                "signed_by": full_name,
                "signed_at": signed_at,
            },
            "registry": {
                "file": "backend/data/law_editions/registry.json",
                "sha256": self.registry_sha256,
                "size_bytes": self._summary_cache["size_bytes"],
                "entries": self._summary_cache["entries"],
                "confirmed": self._summary_cache["confirmed"],
                "unique_norms": self._summary_cache["unique_norms"],
                "by_code": self._summary_cache["by_code"],
                "effective_dates": self._summary_cache["effective_dates"],
            },
            "portal": {
                "version": PORTAL_VERSION,
                "local_only": not self.network_access,
                "access_code_required": self.access_required,
                "bind": "network" if self.network_access else "loopback",
            },
        }
        markdown = self._render_markdown(record)
        _atomic_write_text(json_path, json.dumps(record, ensure_ascii=False, indent=2) + "\n")
        _atomic_write_text(md_path, markdown)
        return {
            "ok": True,
            "id": act_id,
            "decision": decision,
            "decision_label": DECISION_LABELS[decision],
            "signed_at": signed_at,
            "record": record,
            "files": {
                "json": self._display_path(json_path),
                "markdown": self._display_path(md_path),
            },
            "markdown_sha256": hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
        }

    def _render_markdown(self, record: dict[str, Any]) -> str:
        registry = record["registry"]
        lines: list[str] = [
            "# Акт юридической приёмки официального реестра редакций норм",
            "",
            f"- **ID акта:** `{record['id']}`",
            f"- **Дата подписания (UTC):** {record['signed_at']}",
            f"- **Дата решения:** {record['decision_date']}",
            f"- **Решение:** {record['decision_label']}",
            f"- **ФИО:** {_md_cell(record['full_name'])}",
            f"- **Должность / роль:** {_md_cell(record['role'])}",
            "",
            "## Объём приёмки",
            "",
            _md_cell(record["scope"]),
            "",
            "## Ограничения и условия применения",
            "",
            _md_cell(record["conditions"]),
            "",
        ]
        if record["remarks"]:
            lines.extend(["## Замечания", "", _md_cell(record["remarks"]), ""])
        lines.extend(
            [
                "## Чек-лист приёмки",
                "",
                "| № | Проверка | Отметка |",
                "|---:|---|---|",
            ]
        )
        for number, item in enumerate(record["checklist"], start=1):
            mark = "да" if item["checked"] else "нет"
            lines.append(f"| {number} | {_md_cell(item['title'])} | {mark} |")
        lines.extend(
            [
                "",
                "## Контрольные данные реестра",
                "",
                f"- Файл: `{registry['file']}`",
                f"- SHA-256: `{registry['sha256']}`",
                f"- Размер: {registry['size_bytes']} байт",
                (
                    f"- Записей: {registry['entries']} (подтверждено: "
                    f"{registry['confirmed']}, уникальных норм: {registry['unique_norms']})"
                ),
                f"- Распределение по кодам: {json.dumps(registry['by_code'], ensure_ascii=False)}",
                f"- Даты начала периодов: {', '.join(registry['effective_dates'])}",
                "",
                "## Подпись",
                "",
                f"**{_md_cell(record['full_name'])}** — {_md_cell(record['role'])}",
                "",
                f"Дата решения: {record['decision_date']}",
                "",
                "Подпись: простая электронная подпись в локальном портале (ввод ФИО и явное "
                "подтверждение). Не является квалифицированной электронной подписью (КЭП).",
                "",
                "Акт подтверждает решение уполномоченного лица по приёмке реестра и не является "
                "юридическим заключением по конкретному делу.",
                "",
            ]
        )
        return "\n".join(lines)


# ── HTTP-сервер ─────────────────────────────────────────────────────────


class PortalHTTPServer(ThreadingHTTPServer):
    """HTTP-сервер портала с состоянием и без выхода в сеть."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], state: AcceptanceState) -> None:
        self.state = state
        super().__init__(server_address, PortalHandler)

    @property
    def url(self) -> str:
        raw_host, port = self.server_address[:2]
        host = raw_host.decode("ascii") if isinstance(raw_host, bytes) else str(raw_host)
        return f"http://{host}:{port}/"


def _json_bytes(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


class PortalHandler(BaseHTTPRequestHandler):
    """Обработчик статики и API портала."""

    server_version = f"CourtDraftAcceptance/{PORTAL_VERSION}"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    def version_string(self) -> str:
        # Не раскрываем версию Python в Server (BaseHTTPRequestHandler по умолчанию
        # добавляет sys_version) и не даём лишнюю метаинформацию.
        return self.server_version

    def send_error(
        self,
        code: int,
        message: str | None = None,
        explain: str | None = None,
    ) -> None:
        # Стандартный send_error отдаёт HTML и может обойти наши заголовки; отдаём
        # тот же JSON-формат с полным набором защитных заголовков.
        del message, explain
        short = HTTPStatus(code).phrase
        self._error_json(int(code), short)

    @property
    def state(self) -> AcceptanceState:
        return cast(PortalHTTPServer, self.server).state

    def log_message(self, format: str, *args: Any) -> None:
        # Намеренно не логируем запросы: в теле/полях могут быть ФИО и замечания.
        return None

    def _send(
        self,
        status: int,
        body: bytes,
        content_type: str,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP_HEADER)
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(
        self, status: int, payload: Any, *, extra_headers: dict[str, str] | None = None
    ) -> None:
        self._send(
            status,
            _json_bytes(payload),
            "application/json; charset=utf-8",
            extra_headers=extra_headers,
        )

    def _error_json(self, status: int, message: str) -> None:
        self._send_json(status, {"error": message})

    def _cookie_value(self, name: str) -> str | None:
        raw = self.headers.get("Cookie", "")
        if not raw:
            return None
        jar = SimpleCookie()
        try:
            jar.load(raw)
        except CookieError:
            return None
        morsel = jar.get(name)
        return morsel.value if morsel is not None else None

    def _authorized(self) -> bool:
        return self.state.check_session(self._cookie_value(ACCESS_COOKIE_NAME))

    def _discard_request_body(self) -> None:
        """Дочитать небольшое тело перед ранним отказом.

        Если ответить и закрыть соединение, не вычитав тело запроса, Windows
        присылает клиенту RST вместо ответа (WinError 10053 в тестах/браузере).
        """
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.close_connection = True
            return
        if 0 < length <= MAX_BODY_BYTES:
            try:
                self.rfile.read(length)
            except OSError:
                self.close_connection = True
        elif length > MAX_BODY_BYTES:
            self.close_connection = True

    def _require_api_auth(self) -> bool:
        if self._authorized():
            return True
        self._send_json(
            HTTPStatus.UNAUTHORIZED,
            {
                "error": "Требуется код доступа. Откройте страницу портала и введите код.",
                "auth_required": True,
            },
        )
        return False

    def _serve_html(self, name: str, not_found_message: str) -> None:
        path = self.state.assets_dir / name
        try:
            html_text = path.read_text(encoding="utf-8")
        except OSError:
            self._error_json(HTTPStatus.INTERNAL_SERVER_ERROR, not_found_message)
            return
        html_text = html_text.replace("__ACCEPTANCE_TOKEN__", self.state.token)
        self._send(HTTPStatus.OK, html_text.encode("utf-8"), "text/html; charset=utf-8")

    def _serve_asset(self, name: str, content_type: str) -> None:
        path = self.state.assets_dir / name
        try:
            body = path.read_bytes()
        except OSError:
            self._error_json(HTTPStatus.NOT_FOUND, "Файл не найден.")
            return
        self._send(HTTPStatus.OK, body, content_type)

    def do_GET(self) -> None:  # noqa: N802 - имя метода задано BaseHTTPRequestHandler
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/app.js":
            self._serve_asset("app.js", "text/javascript; charset=utf-8")
            return
        if path == "/gate.js":
            self._serve_asset("gate.js", "text/javascript; charset=utf-8")
            return
        if path == "/styles.css":
            self._serve_asset("styles.css", "text/css; charset=utf-8")
            return
        if path in ("/", "/index.html"):
            if self.state.access_required and not self._authorized():
                self._serve_html("gate.html", "Не найден интерфейс входа портала.")
                return
            self._serve_html("index.html", "Не найден интерфейс портала.")
            return
        if path.startswith("/api/") and not self._require_api_auth():
            return
        if path == "/api/summary":
            self._send_json(HTTPStatus.OK, self.state.summary())
            return
        if path == "/api/registry":
            query = parse_qs(parsed.query)
            try:
                code = query.get("code", [""])[0]
                article = query.get("article", [""])[0]
                page = int(query.get("page", ["1"])[0])
                page_size = int(query.get("page_size", ["25"])[0])
                payload = self.state.search(
                    code=code, article=article, page=page, page_size=page_size
                )
            except (ValueError, TypeError):
                self._error_json(HTTPStatus.BAD_REQUEST, "Некорректные параметры поиска.")
                return
            self._send_json(HTTPStatus.OK, payload)
            return
        if path == "/api/acceptance/latest":
            self._send_json(HTTPStatus.OK, {"record": self.state.latest()})
            return
        match = re.fullmatch(r"/api/acceptance/(act-\d{8}-\d{6}-[0-9a-f]{6})", path)
        if match:
            record = self.state.get_acceptance(match.group(1))
            if record is None:
                self._error_json(HTTPStatus.NOT_FOUND, "Акт не найден.")
            else:
                self._send_json(HTTPStatus.OK, record)
            return
        match = re.fullmatch(r"/api/acceptance/(act-\d{8}-\d{6}-[0-9a-f]{6})/md", path)
        if match:
            markdown = self.state.markdown(match.group(1))
            if markdown is None:
                self._error_json(HTTPStatus.NOT_FOUND, "Акт не найден.")
                return
            self._send(
                HTTPStatus.OK,
                markdown.encode("utf-8"),
                "text/markdown; charset=utf-8",
                extra_headers={
                    "Content-Disposition": (
                        f'attachment; filename="acceptance-{match.group(1)}.md"'
                    )
                },
            )
            return
        self._error_json(HTTPStatus.NOT_FOUND, "Ресурс не найден.")

    def _handle_unlock(self) -> None:
        token = self.headers.get("X-Acceptance-Token", "")
        if not hmac.compare_digest(token, self.state.token):
            self._discard_request_body()
            self._error_json(
                HTTPStatus.FORBIDDEN, "Недействительный токен портала. Обновите страницу."
            )
            return
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            self._discard_request_body()
            self._error_json(
                HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Ожидается Content-Type: application/json."
            )
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.close_connection = True
            self._error_json(HTTPStatus.BAD_REQUEST, "Некорректный Content-Length.")
            return
        if length <= 0:
            self._error_json(HTTPStatus.BAD_REQUEST, "Некорректный Content-Length.")
            return
        if length > 4096:
            if length <= MAX_BODY_BYTES:
                self.rfile.read(length)
            else:
                self.close_connection = True
            self._error_json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Слишком большое или пустое тело запроса."
            )
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._error_json(HTTPStatus.BAD_REQUEST, "Тело запроса не является корректным JSON.")
            return
        if not isinstance(payload, dict):
            self._error_json(HTTPStatus.BAD_REQUEST, "Ожидается JSON-объект.")
            return
        ok, retry_after = self.state.try_unlock(
            payload.get("code"), client_key=str(self.client_address[0])
        )
        if not ok:
            if retry_after:
                self._send_json(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    {
                        "error": (
                            "Слишком много неверных попыток входа. "
                            f"Повторите через {retry_after} с."
                        ),
                        "retry_after": retry_after,
                    },
                    extra_headers={"Retry-After": str(retry_after)},
                )
            else:
                self._error_json(HTTPStatus.UNAUTHORIZED, "Неверный код доступа.")
            return
        # Secure намеренно не ставим: портал в локальной сети работает по HTTP,
        # браузер отбросил бы cookie с Secure и вход с телефона не сохранился бы.
        cookie = (
            f"{ACCESS_COOKIE_NAME}={self.state.session_token}; HttpOnly; "
            f"SameSite=Strict; Path=/; Max-Age={ACCESS_COOKIE_MAX_AGE}"
        )
        self._send_json(HTTPStatus.OK, {"ok": True}, extra_headers={"Set-Cookie": cookie})

    def do_POST(self) -> None:  # noqa: N802 - имя метода задано BaseHTTPRequestHandler
        parsed = urlparse(self.path)
        if parsed.path == "/api/unlock":
            self._handle_unlock()
            return
        if parsed.path.startswith("/api/"):
            if not self._authorized():
                self._discard_request_body()
            if not self._require_api_auth():
                return
        if parsed.path != "/api/acceptance":
            self._discard_request_body()
            self._error_json(HTTPStatus.NOT_FOUND, "Ресурс не найден.")
            return
        token = self.headers.get("X-Acceptance-Token", "")
        if not hmac.compare_digest(token, self.state.token):
            self._discard_request_body()
            self._error_json(
                HTTPStatus.FORBIDDEN, "Недействительный токен портала. Обновите страницу."
            )
            return
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            self._discard_request_body()
            self._error_json(
                HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Ожидается Content-Type: application/json."
            )
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.close_connection = True
            self._error_json(HTTPStatus.BAD_REQUEST, "Некорректный Content-Length.")
            return
        if length <= 0:
            self._error_json(HTTPStatus.BAD_REQUEST, "Некорректный Content-Length.")
            return
        if length > MAX_BODY_BYTES:
            if length <= 1024 * 1024:
                # Дочитываем небольшое тело, чтобы клиент получил ответ
                # 413, а не обрыв соединения с "пустым ответом".
                self.rfile.read(length)
            else:
                self.close_connection = True
            self._error_json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                "Слишком большое или пустое тело запроса.",
            )
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._error_json(HTTPStatus.BAD_REQUEST, "Тело запроса не является корректным JSON.")
            return
        try:
            result = self.state.submit(payload)
        except PortalError as exc:
            self._error_json(exc.status_code, exc.message)
            return
        except Exception:
            self._error_json(HTTPStatus.INTERNAL_SERVER_ERROR, "Не удалось сохранить акт приёмки.")
            return
        self._send_json(HTTPStatus.CREATED, result)


def _validate_network_host(host: str) -> None:
    if host in LOOPBACK_HOSTS or host in NETWORK_BIND_HOSTS:
        return
    # Явный IP допустим только из локальных/Tailscale диапазонов: публичный
    # адрес означал бы публикацию портала в интернет по HTTP без TLS.
    try:
        addr = ip_address(host)
    except ValueError as exc:
        raise ValueError(f"Некорректный адрес привязки портала: {host!r}.") from exc
    tailscale = addr.version == 4 and addr in _TAILSCALE_NET
    if not (addr.is_private or addr.is_link_local or tailscale):
        raise ValueError(
            f"Адрес {host!r} не является локальным/частным. "
            "Для доступа с телефона используйте --host 0.0.0.0 (вход по коду доступа)."
        )


def _local_ipv4_addresses() -> list[str]:
    """Локальные IPv4-адреса для подсказки телефона (без обращения к интернету)."""
    found: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addr = str(info[4][0])
            if addr and not addr.startswith("127.") and not addr.startswith("169.254."):
                found.add(addr)
    except OSError:
        pass
    # UDP-connect пакетов не отправляет: ОС лишь выбирает исходящий интерфейс.
    for probe in ("192.168.0.1", "10.255.255.255"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.connect((probe, 1))
                addr = str(sock.getsockname()[0])
        except OSError:
            continue
        if addr and not addr.startswith("127.") and not addr.startswith("169.254."):
            found.add(addr)

    def _key(value: str) -> tuple[int, tuple[int, ...]]:
        # Сначала адреса домашней сети, затем CGNAT/Tailscale (100.64.0.0/10).
        tailscale = 1 if value.startswith("100.") else 0
        return tailscale, tuple(int(part) for part in value.split("."))

    return sorted(found, key=_key)


def create_server(
    *,
    registry_path: Path | str = DEFAULT_REGISTRY_PATH,
    acceptance_dir: Path | str = DEFAULT_ACCEPTANCE_DIR,
    assets_dir: Path | str = ASSETS_DIR,
    host: str = "127.0.0.1",
    port: int = 8770,
    token: str | None = None,
    access_code: str | None = None,
    allow_network: bool = False,
) -> PortalHTTPServer:
    """Создать сервер портала.

    По умолчанию — только loopback. Сеть (`0.0.0.0`) разрешается явно
    (`allow_network=True`, CLI `--host 0.0.0.0`) и всегда закрыта кодом доступа:
    если код не передан, он генерируется заново при запуске.
    """
    loopback = host in LOOPBACK_HOSTS
    if not loopback:
        if not allow_network:
            raise ValueError(
                "Портал юридической приёмки работает только на loopback-адресах "
                f"({', '.join(sorted(LOOPBACK_HOSTS))}); получено {host!r}. "
                "Для доступа с телефона запустите с --host 0.0.0.0 (вход по коду)."
            )
        _validate_network_host(host)
    code = _normalize_access_code(access_code)
    if code and len(code) < MIN_ACCESS_CODE_LENGTH:
        raise ValueError(
            f"код доступа слишком короткий (минимум {MIN_ACCESS_CODE_LENGTH} символов)"
        )
    if not loopback and not code:
        code = _generate_access_code()
    state = AcceptanceState(
        registry_path=Path(registry_path),
        acceptance_dir=Path(acceptance_dir),
        assets_dir=Path(assets_dir),
        token=token or "",
        access_code=code or None,
        network_access=not loopback,
    )
    return PortalHTTPServer((host, int(port)), state)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help=(
            "Адрес привязки: 127.0.0.1 / localhost / ::1 — только этот компьютер; "
            "0.0.0.0 — локальная сеть и Tailscale (вход по коду доступа)."
        ),
    )
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY_PATH)
    parser.add_argument("--acceptance-dir", type=Path, default=DEFAULT_ACCEPTANCE_DIR)
    parser.add_argument(
        "--access-code",
        default=None,
        help=(
            "Код доступа для входа с телефона (минимум 6 символов). "
            "Для --host 0.0.0.0 без кода генерируется случайный код."
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    host = str(args.host).strip()
    try:
        server = create_server(
            registry_path=args.registry,
            acceptance_dir=args.acceptance_dir,
            host=host,
            port=args.port,
            access_code=args.access_code,
            allow_network=host not in LOOPBACK_HOSTS,
        )
    except Exception as exc:  # noqa: BLE001 - сообщение пользователю без трассировки
        print(f"ОШИБКА запуска портала: {exc}", file=sys.stderr, flush=True)
        return 2
    raw_host, port = server.server_address[:2]
    bound_host = raw_host.decode("ascii") if isinstance(raw_host, bytes) else str(raw_host)
    summary = server.state.summary()
    if host in LOOPBACK_HOSTS:
        print(f"Портал юридической приёмки реестра: http://{bound_host}:{port}/", flush=True)
    else:
        print(f"Портал на этом компьютере: http://127.0.0.1:{port}/", flush=True)
        addresses = _local_ipv4_addresses()
        for address in addresses:
            print(f"С телефона / другого устройства: http://{address}:{port}/", flush=True)
        if not addresses:
            print(
                f"С телефона: http://<IP-этого-компьютера>:{port}/ (адрес показан в ipconfig)",
                flush=True,
            )
    print(
        f"Реестр: {args.registry} — {summary['entries']} записей, "
        f"SHA-256 {summary['sha256'][:16]}…",
        flush=True,
    )
    print(f"Акты сохраняются: {args.acceptance_dir}", flush=True)
    if server.state.access_code:
        print(f"КОД ДОСТУПА: {server.state.access_code}", flush=True)
        print(
            "Введите код на телефоне один раз — вход сохранится в браузере на 12 часов. "
            "Не передавайте код посторонним.",
            flush=True,
        )
        if host not in LOOPBACK_HOSTS:
            print(
                "Портал в локальной сети работает по HTTP: используйте доверенную "
                "домашнюю сеть или Tailscale. Ctrl+C — остановить.",
                flush=True,
            )
    else:
        print("Доступ только локальный (loopback), без кода. Ctrl+C — остановить.", flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\nОстановка портала…", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
