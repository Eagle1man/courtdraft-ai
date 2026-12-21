"""Read-only эмулятор webterminal по документам дела.

Поддерживаемые команды:
  browse <doc_id>
  browse <doc_id> | rg -n -F "<text>"
  head [-n N] <doc_id>
  tail [-n N] <doc_id>
  sed -n 'A,Bp' <doc_id>
  wc [-l|-c] <doc_id>

Сеть и запись запрещены. Документы берутся из pilot/cases/<case_id>.json.
"""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any


MAX_BROWSE_CHARS = 4000
MAX_RG_MATCHES = 40
DEFAULT_HEAD_TAIL = 10

_FORBIDDEN_PATTERNS = [
    r"\bcurl\b",
    r"\bwget\b",
    r"\bssh\b",
    r"\bscp\b",
    r"\bnc\b",
    r"\bnetcat\b",
    r"\bpowershell\b",
    r"\binvoke-webrequest\b",
    r"\bpython\b.*-c",
    r"\bpython\b.*http",
    r">>",
    r"[^|]>\s*",
    r"\btee\b",
    r"\bmkdir\b",
    r"\brm\b",
    r"\bdel\b",
    r"\bmove\b",
    r"\bcopy\b",
    r"\bout-file\b",
    r"\bset-content\b",
    r"\bnew-item\b",
]


class WebTerminalError(ValueError):
    pass


@dataclass
class CaseDocument:
    doc_id: str
    text: str
    filename: str = ""
    doc_type: str = ""


def load_case(case_path: str | Path) -> dict[str, CaseDocument]:
    path = Path(case_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    docs_raw = data.get("docs") or data.get("documents") or []
    docs: dict[str, CaseDocument] = {}
    for item in docs_raw:
        if not isinstance(item, dict):
            continue
        doc_id = str(item.get("doc_id") or item.get("id") or item.get("filename") or "").strip()
        if not doc_id:
            continue
        text = str(item.get("text") or item.get("content") or "")
        docs[doc_id] = CaseDocument(
            doc_id=doc_id,
            text=text,
            filename=str(item.get("filename") or ""),
            doc_type=str(item.get("doc_type") or item.get("role") or ""),
        )
    return docs


class WebTerminal:
    def __init__(self, case_path: str | Path | None = None, docs: dict[str, CaseDocument] | None = None):
        if docs is not None:
            self.docs = docs
        elif case_path is not None:
            self.docs = load_case(case_path)
        else:
            self.docs = {}

    @classmethod
    def from_case_id(cls, case_id: str, cases_dir: str | Path = "pilot/cases") -> "WebTerminal":
        case_path = Path(cases_dir) / f"{case_id}.json"
        if not case_path.exists():
            raise WebTerminalError(f"case_not_found: {case_id}")
        return cls(case_path=case_path)

    def _get_doc(self, doc_id: str) -> CaseDocument:
        doc = self.docs.get(doc_id)
        if doc is None:
            # Небольшая терпимость к лишним кавычкам/пробелам.
            norm = doc_id.strip().strip("'\"")
            doc = self.docs.get(norm)
        if doc is None:
            raise WebTerminalError(f"doc_not_found: {doc_id}")
        return doc

    def _check_forbidden(self, command: str) -> None:
        low = command.lower()
        for pat in _FORBIDDEN_PATTERNS:
            if re.search(pat, low):
                raise WebTerminalError(f"forbidden_command: {pat}")
        # Явный запрет сетевых схем.
        if re.search(r"https?://", low):
            raise WebTerminalError("forbidden_network")

    def execute(self, command: str) -> str:
        command = (command or "").strip()
        if not command:
            raise WebTerminalError("empty_command")
        self._check_forbidden(command)

        if "|" in command:
            return self._execute_pipe(command)
        return self._execute_simple(command)

    def _execute_pipe(self, command: str) -> str:
        parts = [p.strip() for p in command.split("|")]
        if len(parts) != 2:
            raise WebTerminalError("unsupported_pipe")
        left, right = parts
        left_tokens = self._split(left)
        if not left_tokens or left_tokens[0] != "browse":
            raise WebTerminalError("pipe_left_must_be_browse")
        if len(left_tokens) != 2:
            raise WebTerminalError("browse_syntax")
        doc = self._get_doc(left_tokens[1])
        return self._run_rg(doc, right)

    def _split(self, command: str) -> list[str]:
        try:
            return shlex.split(command, posix=True)
        except ValueError:
            # Fallback для незакрытых кавычек.
            return command.split()

    def _execute_simple(self, command: str) -> str:
        tokens = self._split(command)
        if not tokens:
            raise WebTerminalError("empty_command")
        cmd = tokens[0]
        if cmd == "browse":
            if len(tokens) != 2:
                raise WebTerminalError("browse_syntax")
            return self._browse(tokens[1])
        if cmd == "head":
            return self._head_tail(tokens, mode="head")
        if cmd == "tail":
            return self._head_tail(tokens, mode="tail")
        if cmd == "sed":
            return self._sed(tokens)
        if cmd == "wc":
            return self._wc(tokens)
        raise WebTerminalError(f"unknown_command: {cmd}")

    def _browse(self, doc_id: str) -> str:
        doc = self._get_doc(doc_id)
        text = doc.text
        if len(text) > MAX_BROWSE_CHARS:
            return text[:MAX_BROWSE_CHARS] + f"\n...[truncated {len(text) - MAX_BROWSE_CHARS} chars]"
        return text

    def _run_rg(self, doc: CaseDocument, right: str) -> str:
        tokens = self._split(right)
        if not tokens or tokens[0] != "rg":
            raise WebTerminalError("unsupported_pipe_command")
        # Ожидаем: rg -n -F "text" или rg -n -F text
        flags = set()
        pattern: str | None = None
        i = 1
        while i < len(tokens):
            tok = tokens[i]
            if tok.startswith("-"):
                # Поддержка слитых флагов -nF не обязательна, но -n -F - обычный случай.
                for ch in tok[1:]:
                    flags.add(ch)
                i += 1
                continue
            pattern = tok
            i += 1
            break
        if pattern is None:
            raise WebTerminalError("rg_missing_pattern")
        if "F" not in flags:
            # Для безопасности/детерминизма в этом эмуляторе требуем фиксированную строку.
            raise WebTerminalError("rg_requires_fixed_string")
        lines = doc.text.splitlines()
        matches: list[str] = []
        for idx, line in enumerate(lines, start=1):
            if pattern in line:
                prefix = f"{idx}:" if "n" in flags else ""
                matches.append(f"{prefix}{line}")
                if len(matches) >= MAX_RG_MATCHES:
                    break
        if not matches:
            return "(no matches)"
        return "\n".join(matches)

    def _head_tail(self, tokens: list[str], mode: str) -> str:
        n = DEFAULT_HEAD_TAIL
        args = tokens[1:]
        if args and args[0] == "-n":
            if len(args) < 3:
                raise WebTerminalError(f"{mode}_syntax")
            n = self._parse_int(args[1], f"{mode}_n")
            doc_id = args[2]
        elif args and args[0].startswith("-n"):
            if len(args) < 2:
                raise WebTerminalError(f"{mode}_syntax")
            n = self._parse_int(args[0][2:], f"{mode}_n")
            doc_id = args[1]
        elif len(args) == 1:
            doc_id = args[0]
        elif len(args) == 2 and args[0].isdigit():
            # Упрощённая форма: head 20 doc_id
            n = self._parse_int(args[0], f"{mode}_n")
            doc_id = args[1]
        else:
            raise WebTerminalError(f"{mode}_syntax")
        doc = self._get_doc(doc_id)
        lines = doc.text.splitlines()
        selected = lines[:n] if mode == "head" else lines[-n:]
        return "\n".join(selected)

    def _sed(self, tokens: list[str]) -> str:
        # sed -n 'A,Bp' <doc_id>
        if len(tokens) != 4 or tokens[1] != "-n":
            raise WebTerminalError("sed_syntax")
        expr = tokens[2].strip("'\"")
        m = re.fullmatch(r"(\d+),(\d+)p", expr)
        if not m:
            raise WebTerminalError("sed_syntax")
        start = self._parse_int(m.group(1), "sed_start")
        end = self._parse_int(m.group(2), "sed_end")
        if start < 1 or end < start:
            raise WebTerminalError("sed_range")
        doc = self._get_doc(tokens[3])
        lines = doc.text.splitlines()
        # sed 1-based, inclusive
        selected = lines[start - 1 : end]
        return "\n".join(selected)

    def _wc(self, tokens: list[str]) -> str:
        # wc [-l|-c] <doc_id>
        if len(tokens) == 2:
            flag = None
            doc_id = tokens[1]
        elif len(tokens) == 3 and tokens[1] in ("-l", "-c"):
            flag = tokens[1]
            doc_id = tokens[2]
        else:
            raise WebTerminalError("wc_syntax")
        doc = self._get_doc(doc_id)
        line_count = len(doc.text.splitlines())
        char_count = len(doc.text)
        if flag == "-l":
            return str(line_count)
        if flag == "-c":
            return str(char_count)
        return f"{line_count} {char_count} {doc.doc_id}"

    @staticmethod
    def _parse_int(value: str, name: str) -> int:
        try:
            n = int(value)
        except ValueError as exc:
            raise WebTerminalError(f"bad_int:{name}") from exc
        if n < 0:
            raise WebTerminalError(f"bad_int:{name}")
        return n
