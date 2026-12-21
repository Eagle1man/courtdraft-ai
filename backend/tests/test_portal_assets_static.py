"""Static checks for the local legal-acceptance portal assets.

These tests guard recent frontend fixes (PII cleanup after signing, reduced-motion
scrolling, gate focus) without starting the portal or using the network.
"""
from __future__ import annotations

import re
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1] / "scripts" / "legal_acceptance_assets"
APP_JS = ASSETS / "app.js"
GATE_JS = ASSETS / "gate.js"
INDEX_HTML = ASSETS / "index.html"
GATE_HTML = ASSETS / "gate.html"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _html_ids(html: str) -> set[str]:
    return set(re.findall(r"\bid\s*=\s*[\"']([^\"']+)[\"']", html))


def _js_dollar_ids(js: str) -> set[str]:
    return set(re.findall(r"""\$\(\s*['"]([^'"]+)['"]\s*\)""", js))


def _js_getelementbyid_ids(js: str) -> set[str]:
    return set(re.findall(r"""getElementById\(\s*['"]([^'"]+)['"]\s*\)""", js))


def _js_created_ids(js: str) -> set[str]:
    # Covers literal id: 'x' and template prefixes used by this codebase.
    ids = set(re.findall(r"""\bid\s*:\s*['"]([^'"]+)['"]""", js))
    prefixes = re.findall(r"""\bid\s*:\s*`([^$`]+)\$\{""", js)
    for prefix in prefixes:
        # dynamic ids like check-${item.id} / decision-${item.id}
        ids.add(prefix + "*")
    return ids


def _function_block(js: str, name: str) -> str:
    marker = f"function {name}("
    start = js.find(marker)
    assert start != -1, f"{name} not found"
    # Next function declaration at the same indentation level.
    tail = js[start + len(marker):]
    match = re.search(r"\n  function [a-zA-Z0-9_]+\(", tail)
    end = start + len(marker) + (match.start() if match else len(tail))
    return js[start:end]


def test_app_referenced_ids_exist_in_index_or_are_created() -> None:
    app = _read(APP_JS)
    index_ids = _html_ids(_read(INDEX_HTML))
    created = _js_created_ids(app)
    referenced = _js_dollar_ids(app) | _js_getelementbyid_ids(app)
    missing = []
    for ref in referenced:
        if ref in index_ids:
            continue
        if any(ref.startswith(prefix[:-1]) for prefix in created if prefix.endswith("*")):
            continue
        if ref in created:
            continue
        missing.append(ref)
    assert not missing, f"app.js references ids missing from index.html: {sorted(missing)}"


def test_gate_referenced_ids_exist_in_gate_html() -> None:
    gate = _read(GATE_JS)
    gate_ids = _html_ids(_read(GATE_HTML))
    referenced = _js_getelementbyid_ids(gate) | _js_dollar_ids(gate)
    missing = sorted(referenced - gate_ids)
    assert not missing, f"gate.js references ids missing from gate.html: {missing}"


def test_app_clears_sensitive_form_after_successful_signature_and_has_no_innerhtml() -> None:
    app = _read(APP_JS)
    assert "innerHTML" not in app

    clear_block = _function_block(app, "clearSensitiveForm")
    # Sensitive fields must actually be cleared/reset.
    for needle in ("full-name", "remarks", "confirm", "setAllChecklist(false)"):
        assert needle in clear_block, f"clearSensitiveForm must handle {needle}"

    submit_block = _function_block(app, "submitAcceptance")
    ok_guard = "if (!response.ok)"
    clear_call = "clearSensitiveForm();"
    receipt_build = "buildReceipt(record"
    assert ok_guard in submit_block
    assert clear_call in submit_block
    assert receipt_build in submit_block
    ok_index = submit_block.index(ok_guard)
    clear_index = submit_block.index(clear_call, ok_index)
    receipt_index = submit_block.index(receipt_build, clear_index)
    assert ok_index < clear_index < receipt_index

    reset_block = _function_block(app, "resetForNewAct")
    assert clear_call in reset_block


def test_scroll_uses_reduced_motion_safe_helper() -> None:
    app = _read(APP_JS)
    assert "prefers-reduced-motion" in app
    assert "function scrollIntoViewSafe(" in app
    assert "window.matchMedia" in app
    # No raw scrollIntoView calls outside the safe helper.
    raw_calls = re.findall(r"(?<!function )\bscrollIntoView\s*\(", app)
    # Only the definition line contains scrollIntoView( as a direct call target;
    # actual invocations must go through scrollIntoViewSafe(.
    assert raw_calls == ["scrollIntoView("], (
        "Only the safe wrapper may call scrollIntoView() directly: "
        f"{raw_calls!r}"
    )
    assert "scrollIntoViewSafe(" in app


def test_assets_have_no_external_http_urls_except_allowed_pravo() -> None:
    allowed_host = "actual.pravo.gov.ru"
    url_re = re.compile(r"https?://[^\s\"'<>)]+")

    for path in sorted(ASSETS.iterdir()):
        if path.is_dir():
            continue
        text = _read(path)
        urls = url_re.findall(text)
        for url in urls:
            assert allowed_host in url, f"Unexpected external URL in {path.name}: {url}"

    # Sanity: the allowed host is actually referenced by the code (guard, not dead test).
    app = _read(APP_JS)
    assert allowed_host in app


def test_gate_focus_is_not_unconditional_domcontentloaded_listener() -> None:
    gate = _read(GATE_JS)
    # Must not attach DOMContentLoaded listener unconditionally.
    unconditional = re.findall(
        r"^\s*(?:window|document)\.addEventListener\(\s*['\"]DOMContentLoaded['\"]",
        gate,
        flags=re.MULTILINE,
    )
    assert not unconditional, (
        "gate.js must not attach DOMContentLoaded unconditionally: "
        f"{unconditional!r}"
    )
    # Current safe pattern: focus immediately when already loaded, otherwise listen.
    assert "document.readyState" in gate
    assert "input.focus()" in gate
