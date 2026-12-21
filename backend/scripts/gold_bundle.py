"""Сборка автономного HTML для разметки одного дела.

Зачем. Разметчику нужен файл, который открывается двойным щелчком: без
сервера, без портов, без «а у меня ссылка не открывается». Всё, что нужно
странице, — данные и тексты документов — лежит внутри одного HTML.

Что внутри: стили, скрипт страницы, кандидаты фактов, пары связей и
исходные документы. Наружу ничего не уходит: файл читается браузером с
диска.

Границы. Скрипт не размечает и не сокращает: он упаковывает то, что уже
подготовлено `gold_prepare.py`. Если исходников дела нет, файл не
собирается — без документов разметчик не сможет проверить цитату.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from scripts.serve_gold import DATA_DIR, PAGE_DIR, SOURCE_DIR, list_cases  # noqa: E402

OUT_DIR = DATA_DIR / "bundles"

SCRIPT_TAG = '<script src="app.js"></script>'
STYLE_TAG = '<link rel="stylesheet" href="styles.css">'


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "cp1251"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError(f"не удалось прочитать {path.name}")


def embed_json(payload: object) -> str:
    """JSON, безопасный внутри <script>.

    ``</script>`` в тексте документа закрыл бы блок раньше времени и сломал
    страницу, поэтому слэш экранируется: для JSON это тот же символ.
    """
    return json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")


def load_sources(case_id: str) -> dict[str, str]:
    directory = SOURCE_DIR / case_id
    if not directory.is_dir():
        raise FileNotFoundError(f"нет исходников дела: {directory}")
    sources: dict[str, str] = {}
    for path in sorted(directory.glob("*.txt")):
        sources[path.stem] = read_text(path)
    if not sources:
        raise FileNotFoundError(f"в {directory} нет документов .txt")
    return sources


def case_meta(case_id: str) -> dict[str, object]:
    for info in list_cases():
        if info["id"] == case_id:
            return {
                "id": case_id,
                "number": info["number"],
                "subject": info["subject"],
            }
    return {"id": case_id, "number": None, "subject": None}


def build_bundle(case_id: str, out_dir: Path | None = None) -> Path:
    case_dir = DATA_DIR / case_id
    facts_path = case_dir / "input-facts.json"
    if not facts_path.is_file():
        raise FileNotFoundError(f"нет входа для разметки: {facts_path}")

    facts = json.loads(facts_path.read_text(encoding="utf-8"))
    linking_path = case_dir / "input-linking.json"
    if linking_path.is_file():
        linking = json.loads(linking_path.read_text(encoding="utf-8"))
    else:
        linking = {"task": "linking", "pairs": []}

    bundle = {
        "case": case_meta(case_id),
        "facts": facts,
        "linking": linking,
        "sources": load_sources(case_id),
    }

    html = (PAGE_DIR / "index.html").read_text(encoding="utf-8")
    css = (PAGE_DIR / "styles.css").read_text(encoding="utf-8")
    js = (PAGE_DIR / "app.js").read_text(encoding="utf-8")
    if STYLE_TAG not in html or SCRIPT_TAG not in html:
        raise ValueError("index.html изменился: не найдены вставки стилей и скрипта")
    html = html.replace(STYLE_TAG, f"<style>\n{css}\n</style>")
    html = html.replace(
        SCRIPT_TAG,
        "<script>window.__GOLD_BUNDLE__ = " + embed_json(bundle) + ";</script>\n"
        "<script>\n" + js + "\n</script>",
    )

    target_dir = OUT_DIR if out_dir is None else out_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{case_id}.html"
    target.write_text(html, encoding="utf-8")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Собрать автономный HTML для разметки")
    parser.add_argument("--case", action="append", help="Идентификатор дела (можно несколько)")
    parser.add_argument("--all", action="store_true", help="Все дела с материалами")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    cases: list[str] = []
    if args.all:
        cases = [str(info["id"]) for info in list_cases() if info["has_source"]]
    elif args.case:
        cases = list(args.case)
    if not cases:
        parser.error("укажите --case <id> или --all")

    failures = 0
    for case_id in cases:
        try:
            target = build_bundle(case_id, args.out)
        except (FileNotFoundError, ValueError) as error:
            failures += 1
            print(f"{case_id}: пропущено — {error}")
            continue
        size = target.stat().st_size
        print(f"{case_id}: {target} ({size // 1024} КБ)")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
