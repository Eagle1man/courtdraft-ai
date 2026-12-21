"""Локальный сервер для страницы Gold-разметки.

Зачем отдельный скрипт, а не `python -m http.server`: странице нужны два
корня — сама страница и материалы дела. Отдавать весь репозиторий нельзя:
в нём есть `.env` и рабочие данные. Здесь наружу выставлены ровно два
каталога, и только на loopback.

Дополнительно сервер принимает экспорт разметки и кладёт его в
`data/gold/exports`: юристу не нужно искать файл в «Загрузках», а проект
сразу видит результат.
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import UTC, datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

REPO = Path(__file__).resolve().parents[2]
PAGE_DIR = REPO / "docs" / "gold-site"
DATA_DIR = REPO / "data" / "gold"
EXPORT_DIR = DATA_DIR / "exports"
DATA_PREFIX = "/data/gold/"
SAVE_PATH = "/api/save-export"
CASES_PATH = "/api/cases"
DOCS_PATH = "/api/case-docs"
FILENAME_RE = re.compile(r"^gold-(facts|linking)(-[A-Za-z0-9-]{1,80})?-\d{8}-\d{4}\.json$")
MAX_BODY = 20 * 1024 * 1024
SOURCE_DIR = DATA_DIR / "source"
#: По умолчанию уже размеченные дела не показываем: юрист иначе проходит
#: то же дело второй раз. `--show-done` возвращает их для проверки.
SHOW_DONE = False

#: Внешний префикс пути при публикации через Tailscale/Funnel (`/gold`).
#: Пусто — сервер работает от корня (локально).
URL_PREFIX = ""

#: Номер дела и предмет иска ищем в самих кандидатах: отдельного
#: описания у дела нет, а юристу нужно узнать дело в списке, не открывая
#: каждый каталог. Оба шаблона читают только то, что страница и так
#: показывает.
CASE_NO_RE = re.compile(r"дел[оау]\s*№\s*([^\s,;()]{2,30})", re.IGNORECASE)
SUBJECT_RE = re.compile(r"о\s+взыскании\s+([^.;,]{5,90})", re.IGNORECASE)


def _count_lines(path: Path) -> int:
    if not path.is_file():
        return 0
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())


def _quotes(facts_path: Path) -> list[str] | None:
    """Цитаты кандидатов или None, если файл не читается.

    None отличается от пустого списка: испорченный вход не повод показывать
    дело с «0 фактов» — юрист решит, что материал пустой.
    """
    try:
        payload = json.loads(facts_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    items = payload.get("items")
    if not isinstance(items, list):
        return None
    return [
        " ".join(str(item.get("quote", "")).split())
        for item in items
        if isinstance(item, dict)
    ]


def list_cases(
    root: Path | None = None,
    source_root: Path | None = None,
    *,
    show_done: bool | None = None,
) -> list[dict[str, object]]:
    """Дела, по которым есть вход для разметки, с человекочитаемым ярлыком."""
    base = DATA_DIR if root is None else root
    sources = SOURCE_DIR if source_root is None else source_root
    visible_done = SHOW_DONE if show_done is None else show_done
    cases: list[dict[str, object]] = []
    if not base.is_dir():
        return cases
    for case_dir in sorted(p for p in base.iterdir() if p.is_dir()):
        facts_path = case_dir / "input-facts.json"
        if not facts_path.is_file():
            continue
        gold_rows = _count_lines(case_dir / "gold.jsonl")
        # Дело с пометкой `links_pending` показываем, даже если факты уже
        # размечены: остались только связи, и заново факты никто не размечает.
        links_pending = (case_dir / "links_pending").exists()
        # Маркер `done` ставится делу, которое размечали в прошлом круге:
        # gold.jsonl мог не сохраниться, но повторять работу нельзя.
        if (
            gold_rows or (case_dir / "done").exists()
        ) and not visible_done and not links_pending:
            continue
        quotes = _quotes(facts_path)
        if quotes is None:
            continue
        joined = " ".join(quotes)
        number = CASE_NO_RE.search(joined)
        subject = SUBJECT_RE.search(joined)
        pairs = 0
        try:
            linking_path = case_dir / "input-linking.json"
            pairs_payload = json.loads(linking_path.read_text(encoding="utf-8"))
            raw_pairs = pairs_payload.get("pairs")
            pairs = len(raw_pairs) if isinstance(raw_pairs, list) else 0
        except (OSError, json.JSONDecodeError):
            pairs = 0
        cases.append(
            {
                "id": case_dir.name,
                "number": number.group(1) if number else None,
                "subject": subject.group(1).strip() if subject else None,
                "facts": len(quotes),
                "pairs": pairs,
                "gold": _count_lines(case_dir / "gold.jsonl"),
                # Без исходников размечать нечего: вход остался от старого
                # прогона, сверить цитату с документом нельзя.
                "has_source": (sources / case_dir.name).is_dir(),
            }
        )
    return cases


def list_case_documents(
    case_id: str,
    *,
    source_root: Path | None = None,
) -> list[dict[str, object]]:
    """Документы дела для просмотра при разметке.

    Юрист должен иметь возможность открыть документ, на который ссылается
    пояснение дефекта (например, акт из другого документа). Иначе спорный
    пункт остаётся «уточнить», хотя материалы в деле есть.
    """
    sources = SOURCE_DIR if source_root is None else source_root
    safe = Path(case_id).name
    #: `.` и `..` дают name, равное исходной строке, поэтому одной проверки
    #: на name мало: каталог обязан быть прямым потомком корня источников.
    if not safe or safe != case_id or safe in {".", ".."}:
        return []
    case_dir = sources / safe
    if not case_dir.is_dir():
        return []
    root = sources.resolve()
    if case_dir.resolve().parent != root:
        return []
    documents: list[dict[str, object]] = []
    for path in sorted(case_dir.glob("*.txt")):
        if not path.is_file():
            continue
        documents.append({"id": path.stem, "size": path.stat().st_size})
    return documents


class GoldHandler(SimpleHTTPRequestHandler):
    """Отдаёт страницу, каталог data/gold и принимает экспорт разметки."""

    def __init__(self, *args: object, directory: str | None = None, **kwargs: object) -> None:
        super().__init__(*args, directory=str(PAGE_DIR), **kwargs)  # type: ignore[arg-type]

    def _apply_prefix(self) -> bool:
        """Снять внешний префикс пути (например, /gold) до маршрутизации.

        Tailscale serve (Funnel) пробрасывает путь как есть, поэтому при
        публикации по адресу `/gold/` сервер должен сам отбросить префикс.
        Без завершающего слэша делаем редирект: иначе относительные ссылки
        страницы разрешаются от корня и ресурсы не находятся.
        """
        if not URL_PREFIX:
            return True
        raw = self.path
        path, sep, query = raw.partition("?")
        suffix = f"?{query}" if sep else ""
        if path == URL_PREFIX:
            self.send_response(301)
            self.send_header("Location", URL_PREFIX + "/" + suffix)
            self.end_headers()
            return False
        if path.startswith(URL_PREFIX + "/"):
            self.path = path[len(URL_PREFIX):] + suffix
            return True
        # Прокси может сам срезать префикс: тогда путь приходит уже без него.
        # Это нормальный режим, а не ошибка — отдаём как есть.
        return True

    def translate_path(self, path: str) -> str:
        clean = path.split("?", 1)[0].split("#", 1)[0]
        if clean.startswith(DATA_PREFIX):
            # Имена документов русские и приходят percent-encoded: без
            # unquote путь «01-иск.txt» не находится. Родительский класс
            # декодирует сам, здесь перевод пути свой.
            try:
                relative = unquote(clean[len(DATA_PREFIX):], encoding="utf-8", errors="strict")
            except UnicodeDecodeError:
                return str(DATA_DIR / "__missing__")
            candidate = (DATA_DIR / relative).resolve()
            if DATA_DIR.resolve() in candidate.parents and candidate.is_file():
                return str(candidate)
            return str(DATA_DIR / "__missing__")
        return super().translate_path(path)

    def do_GET(self) -> None:  # noqa: N802 - имя задано базовым классом
        if not self._apply_prefix():
            return
        path, _, query = self.path.partition("?")
        if path == CASES_PATH:
            self._json({"cases": list_cases()}, 200)
            return
        if path == DOCS_PATH:
            params = dict(part.split("=", 1) for part in query.split("&") if "=" in part)
            case_id = unquote(params.get("case", ""), encoding="utf-8", errors="strict")
            self._json({"case": case_id, "documents": list_case_documents(case_id)}, 200)
            return
        super().do_GET()

    def do_POST(self) -> None:  # noqa: N802 - имя задано базовым классом
        if not self._apply_prefix():
            return
        if self.path.split("?", 1)[0] != SAVE_PATH:
            self._json({"error": "not found"}, 404)
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            self._json({"error": "bad content length"}, 400)
            return
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._json({"error": "invalid json"}, 400)
            return

        filename = str(body.get("filename", ""))
        payload = body.get("payload")
        if not FILENAME_RE.match(filename):
            self._json({"error": "invalid filename"}, 400)
            return
        if not isinstance(payload, dict) or payload.get("schema") != "gold-v1":
            self._json({"error": "invalid payload"}, 400)
            return

        EXPORT_DIR.mkdir(parents=True, exist_ok=True)
        target = EXPORT_DIR / filename
        # Не перезаписываем молча: два экспорта за одну минуту — это две
        # разметки, и потеря одной из них недопустима.
        if target.exists():
            stamp = datetime.now(UTC).strftime("%H%M%S")
            target = EXPORT_DIR / filename.replace(".json", f"-{stamp}.json")
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        self._json({"path": str(target.relative_to(REPO)).replace("\\", "/")}, 200)

    def end_headers(self) -> None:
        # Страница — локальный инструмент: кэш только мешает. После правки
        # скрипта телефон иначе остаётся на старой версии и «ничего не
        # открывается».
        self.send_header("Cache-Control", "no-store, max-age=0")
        super().end_headers()

    def _json(self, payload: dict[str, object], status: int) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:
        # Без имён файлов и путей: в лог не должны попадать материалы дела.
        print(f"[gold-site] {format % args}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Локальный сервер Gold-разметки")
    parser.add_argument("--port", type=int, default=8765)
    # По умолчанию только свой компьютер. `--host 0.0.0.0` открывает страницу
    # другим устройствам в домашней сети: с телефона 127.0.0.1 — это сам
    # телефон, а не этот компьютер.
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument(
        "--prefix",
        default="",
        help="Внешний префикс пути, например /gold (при публикации через Funnel)",
    )
    parser.add_argument(
        "--show-done",
        action="store_true",
        help="Показывать дела, у которых уже есть gold.jsonl",
    )
    args = parser.parse_args()
    global SHOW_DONE, URL_PREFIX
    SHOW_DONE = args.show_done
    prefix = args.prefix.strip()
    if prefix and not prefix.startswith("/"):
        prefix = "/" + prefix
    URL_PREFIX = prefix.rstrip("/")
    if not PAGE_DIR.exists():
        raise SystemExit(f"нет каталога страницы: {PAGE_DIR}")
    server = ThreadingHTTPServer((args.host, args.port), GoldHandler)
    print(f"http://127.0.0.1:{args.port}{URL_PREFIX or ''}/", flush=True)
    if args.host == "0.0.0.0":  # noqa: S104 - адрес выбирает человек ключом --host
        print(f"для телефона в той же сети: http://<адрес-компьютера>:{args.port}/", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
