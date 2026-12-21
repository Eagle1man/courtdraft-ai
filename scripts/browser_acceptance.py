"""Браузерная приёмка UI маскирования."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import time
import zipfile
from pathlib import Path

import httpx
from docx import Document
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(r"C:\Users\diorl\AppData\Local\Temp\opencode\browser_acceptance")
if TMP.exists():
    shutil.rmtree(TMP, ignore_errors=True)
TMP.mkdir(parents=True, exist_ok=True)
PORT = 8019
BASE = f"http://127.0.0.1:{PORT}"
STUDENT = "S01"
CASE_NUMBER = "BROWSER-1"
RAW = (
    "Истец Воронцова Мария Андреевна, ответчик Соколов Артём Викторович, "
    "РПО 10900000001234, телефон +7 999 123-45-67"
)
RAW_FRAGMENTS = [
    "Воронцова Мария Андреевна",
    "Соколов Артём Викторович",
    "10900000001234",
    "999 123-45-67",
]


def env() -> dict[str, str]:
    values = dict(os.environ)
    values.update(
        {
            "PYTHONIOENCODING": "utf-8",
            "APP_ENV": "development",
            "PORT": str(PORT),
            "HOST": "127.0.0.1",
            "DEBUG": "true",
            "LLM_PROVIDER": "mock",
            "EMBEDDING_PROVIDER": "mock",
            "PASSPORT_LLM_MODE": "mock",
            "ALLOW_CLOUD_LLM": "false",
            "DATABASE_URL": f"sqlite+aiosqlite:///{TMP / 'browser.db'}",
            "STORAGE_DIR": str(TMP / "cases"),
            "DOCUMENTS_DIR": str(TMP / "cases" / "documents"),
            "FRONTEND_DIR": str(ROOT / "frontend"),
            "TESSERACT_CMD": r"C:\Program Files\Tesseract-OCR\tesseract.exe",
            "TESSDATA_PREFIX": r"C:\Pomoshnik-v-sude\runtime\tessdata",
        }
    )
    return values


def wait_api() -> None:
    with httpx.Client(timeout=2) as client:
        for _ in range(80):
            try:
                if client.get(f"{BASE}/api/health").status_code < 500:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.25)
    raise RuntimeError("backend не поднялся")


def prepare_case() -> tuple[str, str]:
    with httpx.Client(timeout=30) as client:
        created = client.post(
            f"{BASE}/api/cases",
            json={
                "case_number": CASE_NUMBER,
                "court_name": "Тестовый суд",
                "case_type": "civil",
                "is_synthetic": True,
                "student_code": STUDENT,
            },
            params={"student_code": STUDENT},
        )
        if created.status_code >= 400:
            raise RuntimeError(f"create: {created.status_code} {created.text[:300]}")
        case_id = created.json()["id"]
        word = Document()
        word.add_paragraph(RAW)
        content = io.BytesIO()
        word.save(content)
        document = client.post(
            f"{BASE}/api/cases/{case_id}/documents/upload",
            params={"student_code": STUDENT},
            files={
                "file": (
                    "01-Карточка-сторон.docx",
                    content.getvalue(),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
        )
        if document.status_code >= 400:
            raise RuntimeError(f"document: {document.status_code} {document.text[:300]}")
        return case_id, document.json()["id"]


def contains_raw(value: str) -> bool:
    return any(item in value for item in RAW_FRAGMENTS)


def main() -> int:
    log = (TMP / "server.log").open("w", encoding="utf-8")
    proc = subprocess.Popen(
        [
            r"C:\Pomoshnik-v-sude\runtime\python\python.exe",
            "-X",
            "utf8",
            str(ROOT / "backend" / "app" / "main.py"),
        ],
        cwd=ROOT,
        env=env(),
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    try:
        wait_api()
        case_id, document_id = prepare_case()
        network_hits: list[str] = []
        report: dict[str, object] = {}

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                headless=True,
                executable_path=r"C:\Users\diorl\AppData\Local\ms-playwright\chromium_headless_shell-1248\chrome-headless-shell-win64\chrome-headless-shell.exe",
            )
            context = browser.new_context(accept_downloads=True)
            context.add_init_script(
                "sessionStorage.setItem('courtdraft_student_code', 'S01');"
            )
            page = context.new_page()

            def on_request(request: object) -> None:
                data = request.post_data or ""
                if contains_raw(data):
                    network_hits.append(f"REQUEST {request.url}")

            def on_response(response: object) -> None:
                try:
                    body = response.text()
                except Exception:  # noqa: BLE001
                    return
                if contains_raw(body):
                    network_hits.append(f"RESPONSE {response.url}")

            page.on("request", on_request)
            page.on("response", on_response)
            page.goto(f"{BASE}/app/?student_code={STUDENT}", wait_until="networkidle")

            gate = page.locator("#student-gate")
            if gate.is_visible():
                page.fill("#gate-student", STUDENT)
                page.click("#gate-submit")
            page.wait_for_selector("#case-list .case", timeout=20000)
            page.click("#case-list .case")
            page.wait_for_selector("#masking-panel:not([hidden])", timeout=20000)
            page.select_option("#masking-target", index=0)
            page.click("#btn-masking-preview")
            page.wait_for_selector("#masking-result:not([hidden])", timeout=30000)

            preview = page.inner_text("#masked-preview")
            if contains_raw(preview):
                raise AssertionError("сырые PII видны в предпросмотре")
            if "<ФИО1>" not in preview or "<РПО1>" not in preview:
                raise AssertionError("токены не показаны в предпросмотре")

            dom = page.evaluate("document.body.innerText")
            storage = page.evaluate(
                "JSON.stringify({local: localStorage, session: sessionStorage})"
            )
            if contains_raw(dom) or contains_raw(storage):
                raise AssertionError("сырые PII видны в DOM/storage")

            page.check("#masking-confirm")
            page.click("#btn-masking-apply")
            page.wait_for_selector("#btn-masking-download:not([hidden])", timeout=30000)
            with page.expect_download() as download_info:
                page.click("#btn-masking-download")
            download = download_info.value
            artifact = TMP / "masked_download.docx"
            download.save_as(artifact)
            with zipfile.ZipFile(artifact) as archive:
                xml = "\n".join(
                    archive.read(name).decode("utf-8", errors="ignore")
                    for name in archive.namelist()
                    if name.endswith((".xml", ".rels"))
                )
            if contains_raw(xml):
                raise AssertionError("сырые PII есть в скачанном DOCX")

            page.screenshot(path=str(TMP / "masking_ui.png"), full_page=True)
            report = {
                "case_id": case_id,
                "document_id": document_id,
                "network_raw_hits": network_hits,
                "dom_raw": contains_raw(dom),
                "storage_raw": contains_raw(storage),
                "preview_tokens": [
                    token for token in ("<ФИО1>", "<ФИО2>", "<РПО1>") if token in preview
                ],
                "download": str(artifact),
                "screenshot": str(TMP / "masking_ui.png"),
            }
            browser.close()
    finally:
        log.close()
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()

    (TMP / "browser_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report.get("network_raw_hits"):
        return 2
    print("BROWSER_ACCEPTANCE_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
