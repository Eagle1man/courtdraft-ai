"""Тест-страж против молчаливой порчи кириллицы в документации.

История дефекта: конвейер записи документов заменил кириллицу на '?'
в docs/evaluation/V15_OOM_RISK_ANALYSIS.md, V15_V6_PREREGISTRATION.md
и V15_V7_EXPERIMENT_SPEC.md, и это обнаружилось только при чтении.
Два документа в docs/audit/ были повреждены так же до 2026-12-08, затем
восстановлены (коммит 1ca4a4b) и сняты с карантина после проверки метрик.

Что считается порчей:
- в файле нет ни одного кириллического символа, но '?' больше сотни -
  значит, весь русский текст потерян разом;
- в прозе идёт серия из 5+ '?' подряд - значит, часть текста съедена;
- в прозе есть U+FFFD (replacement character) - значит, байты не декодировались.

Серии '?' и U+FFFD внутри цитат, код-спанов и блоков кода порчей не считаются:
там аудит обычно приводит пример испорченного фрагмента, и такой пример -
доказательство дефекта, а не повреждение самого документа.
"""

from __future__ import annotations

import re
from pathlib import Path

# Карантин намеренно пуст: ранее повреждённые audit-документы восстановлены
# (коммит 1ca4a4b) и проверяются на общих основаниях. Новый повреждённый файл
# должен падать, а не добавляться сюда.
QUARANTINE: dict[str, str] = {}

# backend/tests/test_docs_encoding.py -> tests -> backend -> корень репозитория.
ROOT = Path(__file__).resolve().parents[2]

# Сгенерированные производные дампы: это механическая копия уже отслеживаемых
# исходников (в шапке файла это заявлено явно), а не первичный документ.
# Сканирование дублирует проверку исходников, но при размере ~16 МБ читает
# лишние десятки мегабайт в память и на 8 ГБ машине давало MemoryError при
# параллельном запуске тестов. Исключаем только этот известный дамп;
# другие крупные/подозрительные .md в docs/ не добавляем без ручной проверки.
GENERATED_DERIVATIVES: set[str] = {
    "docs/FULL_SOURCE_CODE.md",
}

# Файлы крупнее порога читаем построчно, чтобы один большой документ не
# выделял целую строку/копию в память. Порог не меняет правила детекции.
LARGE_FILE_BYTES = 2 * 1024 * 1024

REPLACEMENT_CHAR = "\ufffd"

_QUESTION_RUN = re.compile(r"\?{5,}")
_FENCE = re.compile(r"^\s*(?:```|~~~)")
_INLINE_CODE = re.compile(r"`[^`\n]*`")
_QUOTED = re.compile(r"«[^»\n]*»")


def _is_cyrillic(char: str) -> bool:
    code = ord(char)
    return 0x0400 <= code <= 0x04FF or 0x0500 <= code <= 0x052F


def _blank(chunk: str) -> str:
    """Заменяет всё, кроме переводов строк, пробелами: длина и позиции сохраняются."""
    return "".join("\n" if char == "\n" else " " for char in chunk)


def _mask_non_prose(text: str) -> str:
    """Маскирует цитаты, код-спаны и блоки кода, оставляя только прозу.

    Позиции при этом не сдвигаются, поэтому найдённое в прозе можно
    честно пересчитать в строку и столбец исходного файла.
    """
    masked: list[str] = []
    in_fence = False
    for line in text.splitlines(keepends=True):
        if _FENCE.match(line):
            in_fence = not in_fence
            masked.append(_blank(line))
            continue
        if in_fence or line.lstrip().startswith(">"):
            masked.append(_blank(line))
            continue
        line = _INLINE_CODE.sub(lambda match: _blank(match.group(0)), line)
        line = _QUOTED.sub(lambda match: _blank(match.group(0)), line)
        masked.append(line)
    return "".join(masked)


def _position(text: str, offset: int) -> tuple[int, int]:
    line = text.count("\n", 0, offset) + 1
    column = offset - text.rfind("\n", 0, offset)
    return line, column


def _iter_text_lines(path: Path) -> list[str] | None:
    """Читает markdown как список строк без загрузки лишних копий.

    Возвращает None, если файл не декодируется как UTF-8: вызывающий код
    фиксирует это как повреждение, а не как падение теста.
    """
    try:
        with path.open("r", encoding="utf-8") as handle:
            return list(handle)
    except UnicodeDecodeError:
        return None


def _scan_doc_lines(lines: list[str]) -> list[str]:
    """Проверяет строки документа и возвращает причины порчи.

    Логика детекции совпадает с прежней полнотекстовой: глобальные счётчики
    считаются по всему тексту, а серии '?' и U+FFFD ищутся только в прозе
    (цитаты, код-спаны и fenced-блоки маскируются).
    """
    cyrillic = 0
    questions = 0
    in_fence = False
    first_run: tuple[int, int, int] | None = None
    first_replacement: tuple[int, int] | None = None
    replacements = 0

    for line_no, line in enumerate(lines, start=1):
        cyrillic += sum(1 for char in line if _is_cyrillic(char))
        questions += line.count("?")

        if _FENCE.match(line):
            in_fence = not in_fence
            prose_line = _blank(line)
        elif in_fence or line.lstrip().startswith(">"):
            prose_line = _blank(line)
        else:
            prose_line = _INLINE_CODE.sub(lambda match: _blank(match.group(0)), line)
            prose_line = _QUOTED.sub(lambda match: _blank(match.group(0)), prose_line)

        if first_run is None:
            run = _QUESTION_RUN.search(prose_line)
            if run is not None:
                first_run = (len(run.group(0)), line_no, run.start() + 1)

        if REPLACEMENT_CHAR in prose_line:
            replacements += prose_line.count(REPLACEMENT_CHAR)
            if first_replacement is None:
                column = prose_line.index(REPLACEMENT_CHAR) + 1
                first_replacement = (line_no, column)

    reasons: list[str] = []
    if cyrillic == 0 and questions > 100:
        reasons.append(
            f"кириллица потеряна: {cyrillic} кириллических символов при {questions} '?'"
        )
    if first_run is not None:
        length, line_no, column = first_run
        reasons.append(f"серия из {length} '?' подряд (строка {line_no}, столбец {column})")
    if replacements:
        assert first_replacement is not None
        line_no, column = first_replacement
        reasons.append(
            f"символ U+FFFD x{replacements} (первый: строка {line_no}, столбец {column})"
        )
    return reasons


def find_corrupted_docs(root: Path) -> list[tuple[str, str]]:
    """Обходит root/docs/**/*.md и возвращает [(путь, причина)] для повреждённых."""
    problems: list[tuple[str, str]] = []
    docs_dir = root / "docs"
    if not docs_dir.is_dir():
        return problems
    for path in sorted(docs_dir.rglob("*.md")):
        rel = path.relative_to(root).as_posix()
        # Производные дампы пропускаем до чтения: это не первичные документы,
        # а копия исходников, и их чтение создаёт лишнюю нагрузку на память.
        if rel in GENERATED_DERIVATIVES:
            continue

        # Для больших файлов не держим в памяти вторую "маскированную" копию:
        # читаем строки и считаем признаки потоково. Малые файлы идут тем же путём,
        # чтобы поведение было одинаковым.
        if path.stat().st_size > LARGE_FILE_BYTES:
            lines = _iter_text_lines(path)
        else:
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError as exc:
                problems.append((rel, f"не читается как UTF-8: {exc}"))
                continue
            lines = text.splitlines(keepends=True)

        if lines is None:
            # Потоковое чтение наткнулось на ошибку декодирования: читаем причину
            # через тот же codec, чтобы сохранить понятное сообщение.
            try:
                path.read_text(encoding="utf-8")
            except UnicodeDecodeError as exc:
                problems.append((rel, f"не читается как UTF-8: {exc}"))
            continue

        reasons = _scan_doc_lines(lines)
        if reasons:
            problems.append((rel, "; ".join(reasons)))
    return problems


def _write_doc(tmp_path: Path, relative: str, content: str) -> Path:
    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def test_docs_have_no_silent_cyrillic_corruption() -> None:
    flagged = find_corrupted_docs(ROOT)
    unexpected = [item for item in flagged if item[0] not in QUARANTINE]
    assert unexpected == [], (
        "В документации повреждена кириллица (не карантин):\n"
        + "\n".join(f"  {path}: {reason}" for path, reason in unexpected)
    )


def test_clean_cyrillic_doc_is_not_flagged(tmp_path: Path) -> None:
    _write_doc(tmp_path, "docs/clean.md", "# Документ\n\nНормальный русский текст. Один вопрос?\n")
    assert find_corrupted_docs(tmp_path) == []


def test_fully_lost_cyrillic_is_flagged(tmp_path: Path) -> None:
    _write_doc(tmp_path, "docs/lost.md", "?" * 200 + "\n")
    problems = find_corrupted_docs(tmp_path)
    assert [path for path, _ in problems] == ["docs/lost.md"]
    assert "0 кириллических" in problems[0][1]
    assert "200" in problems[0][1]


def test_long_question_mark_run_is_flagged(tmp_path: Path) -> None:
    _write_doc(tmp_path, "docs/run.md", "До потери??????????после потери\n")
    problems = find_corrupted_docs(tmp_path)
    assert [path for path, _ in problems] == ["docs/run.md"]
    assert "10 '?'" in problems[0][1]
    assert "строка 1" in problems[0][1]


def test_replacement_character_is_flagged(tmp_path: Path) -> None:
    _write_doc(tmp_path, "docs/replacement.md", "Текст с \ufffd повреждением\n")
    problems = find_corrupted_docs(tmp_path)
    assert [path for path, _ in problems] == ["docs/replacement.md"]
    assert "U+FFFD" in problems[0][1]


def test_quarantine_filters_only_explicitly_listed_path(tmp_path: Path) -> None:
    """Сканер возвращает все повреждения; карантин фильтрует только перечисленное.

    Карантин в репозитории сейчас пуст, поэтому тест моделирует его локально
    и проверяет, что фильтр не скрывает неизвестные повреждения.
    """
    quarantined = "docs/audit/KNOWN_DAMAGE.md"
    _write_doc(tmp_path, quarantined, "?" * 200)
    _write_doc(tmp_path, "docs/audit/NEW_DAMAGE.md", "?" * 200)
    flagged = find_corrupted_docs(tmp_path)
    # Сканер не знает о карантине: он честно возвращает оба файла.
    assert {path for path, _ in flagged} == {quarantined, "docs/audit/NEW_DAMAGE.md"}
    # Фильтрует вызывающий код, и только явно перечисленный путь.
    local_quarantine = {quarantined: "пример: известное повреждение"}
    unexpected = [item for item in flagged if item[0] not in local_quarantine]
    assert [path for path, _ in unexpected] == ["docs/audit/NEW_DAMAGE.md"]


def test_non_markdown_files_are_not_scanned(tmp_path: Path) -> None:
    _write_doc(tmp_path, "docs/notes.txt", "?" * 200)
    _write_doc(tmp_path, "docs/data.json", "?" * 200)
    assert find_corrupted_docs(tmp_path) == []


def test_non_utf8_file_is_flagged_not_crashed(tmp_path: Path) -> None:
    path = tmp_path / "docs" / "broken.md"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\xff\xfe\x00?\x00?" * 50)
    problems = find_corrupted_docs(tmp_path)
    assert [p for p, _ in problems] == ["docs/broken.md"]
    assert "UTF-8" in problems[0][1]


def test_generated_derivative_dump_is_skipped(tmp_path: Path) -> None:
    """Сгенерированный дамп исключается до чтения: даже повреждённый не флажится.

    Это фиксирует причину исключения: FULL_SOURCE_CODE.md — производная копия
    исходников, а не первичный документ, и его чтение давало MemoryError.
    """
    # Содержимое заведомо "потерянная кириллица" - без исключения детектор бы сработал.
    _write_doc(tmp_path, "docs/FULL_SOURCE_CODE.md", "?" * 200)
    assert find_corrupted_docs(tmp_path) == []


def test_corruption_detected_in_temp_copy(tmp_path: Path) -> None:
    """Порча ловится на каталоге-копии: замена кириллицы на '?' даёт срабатывание."""
    original = "# Заголовок\n\nЭто нормальный русский текст с пояснением.\n"
    corrupted = original.replace("Заголовок", "?????????").replace(
        "Это нормальный русский текст с пояснением.", "?" * 45
    )
    _write_doc(tmp_path, "docs/copied.md", corrupted)
    problems = find_corrupted_docs(tmp_path)
    assert [path for path, _ in problems] == ["docs/copied.md"]
    assert any("серия" in reason or "кириллица потеряна" in reason for _, reason in problems)
