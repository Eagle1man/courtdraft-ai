"""Регрессионный guard: логи не должны утекать текст документов/ПДн.

Проверяем статически (AST), чтобы тест был быстрым и не зависел от окружения.
Скоуп: ключевые модули ingestion/storage/api/services (+ extraction/rag как
соседние места обработки текста).

Правило: в вызовах logger.* нельзя передавать переменные/атрибуты, которые
несут сырой текст документа или payload (text/raw_text/content/body/...).
Исключения: безопасные технические поля вроде content_type/content_length.
"""

from __future__ import annotations

import ast
from pathlib import Path

BACKEND_APP = Path(__file__).resolve().parents[1] / "app"

# Модули, где риск утечки текста/ПДн наиболее реален.
SCOPED_MODULES = (
    "ingestion",
    "storage",
    "api",
    "services",
    "extraction",
    "rag",
)

# Имена, которые в нашем коде означают сырой текст/контент документа.
DANGEROUS_NAMES = {
    "text",
    "raw_text",
    "extracted_text",
    "document_text",
    "full_text",
    "page_text",
    "chunk_text",
    "ocr_text",
    "source_text",
    "payload",
    "body",
    "content",
}

# Атрибуты с "content/text" в имени, которые НЕ являются текстом документа.
SAFE_ATTRS = {
    "content_type",
    "page_content_type",
    "file_content_type",
    "content_length",
    "text_content_type",
}

# Безопасные имена-функции/контексты, где "content" означает не тело документа.
SAFE_CALL_NAMES = {"len", "type", "isinstance", "getattr", "hasattr"}

LOG_METHODS = {"debug", "info", "warning", "error", "exception", "critical", "log"}


def _iter_scoped_files() -> list[Path]:
    files: list[Path] = []
    for module in SCOPED_MODULES:
        root = BACKEND_APP / module
        if not root.exists():
            continue
        files.extend(sorted(root.rglob("*.py")))
    return files


def _is_logger_call(node: ast.Call) -> bool:
    func = node.func
    return (
        isinstance(func, ast.Attribute)
        and func.attr in LOG_METHODS
        and isinstance(func.value, ast.Name)
        and func.value.id == "logger"
    )


def _dangerous_name(name: str) -> bool:
    return name.lower() in DANGEROUS_NAMES


def _attr_name(node: ast.Attribute) -> str | None:
    # Ловим *.text / *.content / *.raw_text и т.п.
    attr = node.attr
    if attr in SAFE_ATTRS:
        return None
    if _dangerous_name(attr):
        # Спецслучай: obj.content_type уже отфильтрован; obj.content — опасно.
        # Но response.content/text иногда технические; ограничиваемся точными именами.
        return attr
    return None


def _format_location(path: Path, node: ast.AST) -> str:
    rel = path.relative_to(BACKEND_APP.parent)
    return f"{rel}:{getattr(node, 'lineno', 0)}"


def _is_safe_len_context(parent_map: dict[int, ast.AST], node: ast.Name) -> bool:
    parent = parent_map.get(id(node))
    if not isinstance(parent, ast.Call):
        return False
    func = parent.func
    return isinstance(func, ast.Name) and func.id in SAFE_CALL_NAMES


def _collect_findings(path: Path) -> list[str]:
    source = path.read_text(encoding="utf-8-sig")
    tree = ast.parse(source, filename=str(path))

    # Карта child -> parent для фильтрации безопасных контекстов (len(content)).
    parent_map: dict[int, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parent_map[id(child)] = parent

    findings: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not _is_logger_call(node):
            continue

        args_to_check = list(node.args[1:])
        if node.args and isinstance(node.args[0], ast.JoinedStr):
            args_to_check.append(node.args[0])

        for arg in args_to_check:
            for sub in ast.walk(arg):
                if isinstance(sub, ast.Name) and _dangerous_name(sub.id):
                    # Не флагируем базу атрибута (payload.rating) — это не сам payload.
                    parent = parent_map.get(id(sub))
                    if isinstance(parent, ast.Attribute) and parent.value is sub:
                        continue
                    if _is_safe_len_context(parent_map, sub):
                        continue
                    findings.append(
                        f"{_format_location(path, node)}: логируется переменная '{sub.id}'"
                    )
                elif isinstance(sub, ast.Attribute):
                    attr = _attr_name(sub)
                    if attr is not None:
                        findings.append(
                            f"{_format_location(path, node)}: логируется атрибут '.{attr}'"
                        )
                elif isinstance(sub, ast.FormattedValue):
                    for inner in ast.walk(sub.value):
                        if isinstance(inner, ast.Name) and _dangerous_name(inner.id):
                            parent = parent_map.get(id(inner))
                            if isinstance(parent, ast.Attribute) and parent.value is inner:
                                continue
                            if _is_safe_len_context(parent_map, inner):
                                continue
                            findings.append(
                                f"{_format_location(path, node)}: "
                                f"f-string интерполирует '{inner.id}'"
                            )
                        elif isinstance(inner, ast.Attribute):
                            attr = _attr_name(inner)
                            if attr is not None:
                                findings.append(
                                    f"{_format_location(path, node)}: "
                                    f"f-string интерполирует '.{attr}'"
                                )
        # dedupe per node
    return list(dict.fromkeys(findings))


def test_no_document_text_or_payload_logged_in_key_modules() -> None:
    files = _iter_scoped_files()
    assert files, "Не найдено файлов для проверки — сломан путь/скоуп теста"

    findings: list[str] = []
    for path in files:
        findings.extend(_collect_findings(path))

    assert not findings, (
        "Обнаружены рискованные логирования текста/контента документа:\n"
        + "\n".join(f"- {item}" for item in findings)
    )


def test_guard_scope_covers_required_modules() -> None:
    # Страховка от случайного сужения скоупа.
    required = {"ingestion", "storage", "api", "services"}
    assert required.issubset(set(SCOPED_MODULES))
    for module in required:
        assert (BACKEND_APP / module).exists(), f"Модуль {module} не найден"
