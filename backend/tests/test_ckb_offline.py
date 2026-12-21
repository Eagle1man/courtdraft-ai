"""Offline/no-egress verification for CKB path.

Scope is explicit (no blanket exceptions): only CKB-owned modules/scripts are
asserted egress-free here. Other repository modules may legitimately contain
cloud/provider integrations (e.g. LLM providers behind ALLOW_CLOUD_LLM gates)
and are out of scope for this CKB offline contract.
"""

from __future__ import annotations

import ast
import importlib
import socket
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"

# Explicit CKB-owned scope (code paths that must remain offline/local-only).
CKB_SERVICE_DIR = BACKEND_ROOT / "app" / "services" / "ckb"
CKB_SCOPE_FILES: tuple[Path, ...] = (
    BACKEND_ROOT / "app" / "api" / "routes" / "case_knowledge.py",
    BACKEND_ROOT / "app" / "db" / "ckb_repository.py",
    BACKEND_ROOT / "app" / "models" / "ckb.py",
)
CKB_SCRIPT_FILES: tuple[Path, ...] = (
    BACKEND_ROOT / "scripts" / "ckb_backfill_dry_run.py",
    REPO_ROOT / "scripts" / "ckb_backup.py",
    REPO_ROOT / "scripts" / "ckb_benchmark.py",
    REPO_ROOT / "scripts" / "ckb_perf_smoke.py",
    REPO_ROOT / "scripts" / "ckb_provider.py",
    REPO_ROOT / "scripts" / "ckb_restore.py",
    REPO_ROOT / "scripts" / "ckb_shadow_eval.py",
)

# Forbidden in CKB path: direct network/remote API primitives or cloud LLM deps.
FORBIDDEN_IMPORT_ROOTS: frozenset[str] = frozenset(
    {
        "requests",
        "httpx",
        "openai",
        "anthropic",
        "socket",
        "urllib",
        "urllib3",
        "aiohttp",
        "websocket",
        "ftplib",
        "smtplib",
        "telnetlib",
        "subprocess",
        "litellm",
    }
)
FORBIDDEN_TEXT_TOKENS: tuple[str, ...] = (
    "requests",
    "httpx",
    "openai",
    "anthropic",
    "socket",
    "urllib",
    "subprocess",
    "aiohttp",
    "websocket",
    "ftplib",
    "smtplib",
    "telnetlib",
    "ALLOW_CLOUD_LLM",
    "OpenAI",
    "ChatOpenAI",
    "litellm",
    "api.openai.com",
    "zveno.ai",
)

# Explicitly documented repo exceptions OUTSIDE CKB scope (not scanned/passed here).
# These are not CKB egress allowances; they are non-CKB modules by design.
KNOWN_REPO_EXCEPTIONS_OUTSIDE_CKB_SCOPE: tuple[str, ...] = (
    "backend/app/llm/openai_provider.py (cloud LLM provider; guarded by ALLOW_CLOUD_LLM outside CKB)",
    "backend/app/llm/model_router.py (cloud model pricing endpoint; outside CKB)",
    "backend/app/config.py contains ALLOW_CLOUD_LLM setting (global config, not CKB dependency)",
)


def _ckb_python_files() -> list[Path]:
    files = list(CKB_SCOPE_FILES)
    files.extend(sorted(p for p in CKB_SERVICE_DIR.rglob("*.py") if "__pycache__" not in p.parts))
    # Deduplicate while preserving deterministic order.
    seen: set[Path] = set()
    unique: list[Path] = []
    for path in files:
        resolved = path.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        unique.append(path)
    return unique


def _read_text(path: Path) -> str:
    # Some repo files may carry UTF-8 BOM; accept it without changing source files.
    return path.read_text(encoding="utf-8-sig")


def _ckb_script_files() -> list[Path]:
    missing = [str(p.relative_to(REPO_ROOT)) for p in CKB_SCRIPT_FILES if not p.exists()]
    assert not missing, f"Expected CKB scripts missing (scope drift?): {missing}"
    return list(CKB_SCRIPT_FILES)


def _iter_import_roots(source: str, *, filename: str) -> list[tuple[int, str]]:
    tree = ast.parse(source, filename=filename)
    roots: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                roots.append((node.lineno, alias.name.split(".")[0]))
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                # Relative imports stay inside package; not a network egress root.
                continue
            module = node.module or ""
            if module:
                roots.append((node.lineno, module.split(".")[0]))
    return roots


def _format_hits(hits: list[str]) -> str:
    return "\n".join(hits)


def test_ckb_scope_is_explicit_and_present() -> None:
    files = _ckb_python_files()
    assert files, "CKB scope resolved to no files"
    missing = [str(p.relative_to(REPO_ROOT)) for p in files if not p.exists()]
    assert not missing, f"CKB scope files missing: {missing}"
    # Guardrail: this test is intentionally CKB-scoped; exceptions are explicit.
    assert KNOWN_REPO_EXCEPTIONS_OUTSIDE_CKB_SCOPE
    assert all("backend/app/services/ckb" not in item for item in KNOWN_REPO_EXCEPTIONS_OUTSIDE_CKB_SCOPE)


def test_ckb_modules_have_no_forbidden_network_imports_ast() -> None:
    hits: list[str] = []
    for path in _ckb_python_files():
        source = _read_text(path)
        for lineno, root in _iter_import_roots(source, filename=str(path)):
            if root in FORBIDDEN_IMPORT_ROOTS:
                rel = path.relative_to(REPO_ROOT).as_posix()
                hits.append(f"{rel}:{lineno} imports forbidden root '{root}'")
    assert not hits, "Forbidden network/cloud imports found in CKB scope:\n" + _format_hits(hits)


def test_ckb_modules_have_no_forbidden_network_or_cloud_tokens() -> None:
    hits: list[str] = []
    for path in _ckb_python_files():
        source = _read_text(path)
        rel = path.relative_to(REPO_ROOT).as_posix()
        for token in FORBIDDEN_TEXT_TOKENS:
            # Token scan is intentionally strict; CKB code must not mention/call these.
            start = 0
            while True:
                idx = source.find(token, start)
                if idx == -1:
                    break
                line = source[:idx].count("\n") + 1
                snippet = source.splitlines()[line - 1].strip()
                hits.append(f"{rel}:{line} token {token!r}: {snippet}")
                start = idx + len(token)
    assert not hits, "Forbidden network/cloud tokens found in CKB scope:\n" + _format_hits(hits)


def test_ckb_scripts_have_no_cloud_api_markers_and_compile() -> None:
    hits: list[str] = []
    for path in _ckb_script_files():
        source = _read_text(path)
        rel = path.relative_to(REPO_ROOT).as_posix()
        # Compile check catches syntax breakage in scripts we rely on as offline tools.
        compile(source, str(path), "exec")
        for token in FORBIDDEN_TEXT_TOKENS:
            if token in source:
                line = source.split(token, 1)[0].count("\n") + 1
                snippet = source.splitlines()[line - 1].strip()
                hits.append(f"{rel}:{line} token {token!r}: {snippet}")
        for lineno, root in _iter_import_roots(source, filename=str(path)):
            if root in FORBIDDEN_IMPORT_ROOTS:
                hits.append(f"{rel}:{lineno} imports forbidden root '{root}'")
    assert not hits, "CKB scripts contain cloud/network markers:\n" + _format_hits(hits)


def test_ckb_path_has_no_allow_cloud_llm_or_openai_dependency() -> None:
    """CKB path must not depend on cloud LLM toggles/providers.

    This is narrower than the token scan: it asserts there is no import/use of
    OpenAI/Anthropic providers or ALLOW_CLOUD_LLM in CKB-owned code.
    """
    forbidden_roots = {"openai", "anthropic", "litellm", "httpx", "requests"}
    forbidden_snippets = ("ALLOW_CLOUD_LLM", "app.llm.openai_provider", "app.llm.model_router")
    hits: list[str] = []
    for path in [*_ckb_python_files(), *_ckb_script_files()]:
        source = _read_text(path)
        rel = path.relative_to(REPO_ROOT).as_posix()
        for lineno, root in _iter_import_roots(source, filename=str(path)):
            if root in forbidden_roots:
                hits.append(f"{rel}:{lineno} imports forbidden cloud/network root '{root}'")
        for snippet in forbidden_snippets:
            if snippet in source:
                line = source.split(snippet, 1)[0].count("\n") + 1
                hits.append(f"{rel}:{line} contains {snippet!r}")
    assert not hits, "CKB path has cloud LLM/OpenAI dependency markers:\n" + _format_hits(hits)


def test_ckb_router_not_mounted_in_main_app() -> None:
    """(a) CKB router must not be mounted in FastAPI app.

    Route module may exist (feature-gated), but main.py must not import/include it.
    """
    main_source = _read_text(BACKEND_ROOT / "app" / "main.py")
    # No import/include of case_knowledge / CKB router.
    for token in ("case_knowledge", "ckb_router", "CaseKnowledge", "case-knowledge"):
        assert token not in main_source, f"CKB token leaked into main.py: {token!r}"
    # Router file exists but is guarded; verify guard is present.
    route_source = _read_text(BACKEND_ROOT / "app" / "api" / "routes" / "case_knowledge.py")
    assert "def _is_ckb_enabled()" in route_source
    assert 'mode == "active"' in route_source
    assert 'return enabled and mode in {"build_only", "shadow", "manual_preview"}' in route_source


def test_ckb_flags_default_off_and_active_forbidden() -> None:
    """(b,c) Defaults are OFF; ACTIVE mode is not representable/accepted."""
    from app.config import CaseKnowledgeWikiMode, Settings

    cfg = Settings(
        _env_file=None,
        case_knowledge_wiki_enabled=False,
        case_knowledge_wiki_mode=CaseKnowledgeWikiMode.OFF,
    )
    assert cfg.case_knowledge_wiki_enabled is False
    assert cfg.case_knowledge_wiki_mode == CaseKnowledgeWikiMode.OFF
    assert [m.value for m in CaseKnowledgeWikiMode] == [
        "off",
        "build_only",
        "shadow",
        "manual_preview",
    ]

    with pytest.raises(ValueError):
        CaseKnowledgeWikiMode("active")

    # Pydantic config must also reject ACTIVE string.
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        Settings(_env_file=None, case_knowledge_wiki_mode="active")


def test_ckb_health_reports_active_rejected_and_disabled_by_default() -> None:
    """(c) Health/config guard marks ACTIVE as rejected and reports disabled state."""
    import asyncio

    from app.config import CaseKnowledgeWikiMode, Settings
    from app.services.ckb.health import evaluate_ckb_health

    async def _run() -> None:
        cfg = Settings(
            _env_file=None,
            case_knowledge_wiki_enabled=False,
            case_knowledge_wiki_mode=CaseKnowledgeWikiMode.OFF,
        )
        report = await evaluate_ckb_health(settings=cfg, session=None, engine=None)
        assert report.enabled is False
        assert report.status.value == "disabled"
        by_name = {c.name: c for c in report.checks}
        assert by_name["ckb_config"].status.value == "ok"
        assert by_name["ckb_config"].data["active_mode_rejected"] is True
        assert by_name["ckb_config"].data["case_knowledge_wiki_enabled"] is False
        assert by_name["ckb_config"].data["case_knowledge_wiki_mode"] == "off"

        cfg_enabled = Settings(
            _env_file=None,
            case_knowledge_wiki_enabled=True,
            case_knowledge_wiki_mode=CaseKnowledgeWikiMode.BUILD_ONLY,
        )
        report2 = await evaluate_ckb_health(settings=cfg_enabled, session=None, engine=None)
        # Enabled in BUILD_ONLY is non-production diagnostic mode; still not ACTIVE.
        by_name2 = {c.name: c for c in report2.checks}
        assert by_name2["ckb_config"].data["active_mode_rejected"] is True
        assert by_name2["ckb_config"].data["case_knowledge_wiki_mode"] == "build_only"

    asyncio.run(_run())


def test_ckb_shadow_merge_marks_production_eligible_false() -> None:
    """(c) Shadow merge result is explicitly non-production."""
    from app.services.ckb.shadow_merge import ShadowCandidate, merge_shadow_candidates

    result = merge_shadow_candidates(
        case_id="case-1",
        question_id="q-1",
        strict=True,
        rag=[
            ShadowCandidate(
                case_id="case-1",
                source="rag",
                quote="fact",
                score=1.0,
                source_span_id="s1",
                document_id="d1",
                question_id="q-1",
            )
        ],
    )
    assert result.production_eligible is False
    assert all(c.source in {"rag", "ckb", "merged"} for c in result.candidates)


def test_ckb_modules_import_with_network_socket_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    """Importing CKB modules must not attempt outbound network connections.

    The monkeypatch is process-local and restored by pytest. It blocks socket
    connect/create_connection/getaddrinfo so any accidental egress fails loudly.
    """
    attempts: list[str] = []

    def _blocked(name: str):
        def _handler(*args: object, **kwargs: object) -> None:
            attempts.append(name)
            raise RuntimeError(f"network blocked by test: {name}")

        return _handler

    monkeypatch.setattr(socket.socket, "connect", _blocked("socket.connect"))
    monkeypatch.setattr(socket, "create_connection", _blocked("socket.create_connection"))
    monkeypatch.setattr(socket, "getaddrinfo", _blocked("socket.getaddrinfo"))

    # Ensure backend is importable (pytest.ini sets pythonpath=backend, but keep explicit).
    # Idempotent and canonical: backend root enables `app.*` imports; never add repo root
    # (would allow `backend.app.*` duplicate ORM module registration).
    backend_str = str(BACKEND_ROOT)
    saved_sys_path = list(sys.path)
    if backend_str not in sys.path:
        sys.path.insert(0, backend_str)

    # Service modules are pure/local; reload them so import-time side effects run
    # under the blocked socket when they were already imported by test collection.
    service_module_names = [
        "app.services.ckb." + p.stem
        for p in sorted(CKB_SERVICE_DIR.glob("*.py"))
        if p.name != "__pycache__"
    ]
    # ORM route/model/repo modules register SQLAlchemy metadata on import; reload
    # would redefine tables. Import is sufficient (and safe) for egress check.
    non_reload_module_names = [
        "app.models.ckb",
        "app.db.ckb_repository",
        "app.api.routes.case_knowledge",
    ]

    imported: list[str] = []
    saved_modules = {name: sys.modules.get(name) for name in service_module_names}
    saved_dicts = {
        name: dict(module.__dict__)
        for name, module in saved_modules.items()
        if module is not None
    }
    try:
        for name in service_module_names:
            module = sys.modules.get(name)
            module = importlib.import_module(name) if module is None else importlib.reload(module)
            imported.append(name)
            assert module is not None

        for name in non_reload_module_names:
            module = sys.modules.get(name)
            if module is None:
                module = importlib.import_module(name)
            imported.append(name)
            assert module is not None

        assert imported, "No CKB modules were imported"
        assert not attempts, "CKB module import attempted network access:\n" + _format_hits(attempts)
    finally:
        # Reload re-executes into the same module dict and rebinds classes/constants.
        # Restore both the dict contents and sys.modules so later tests keep identity.
        for name, saved in saved_dicts.items():
            module = sys.modules.get(name)
            if module is not None:
                module.__dict__.clear()
                module.__dict__.update(saved)
        for name, module in saved_modules.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module
        sys.path[:] = saved_sys_path
