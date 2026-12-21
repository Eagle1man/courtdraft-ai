"""Offline collector package: request/manifest/verify/stage-import.

Designed for the correspondent machine workflow:
- local machine creates a request (no PII)
- collector machine collects files and builds a manifest
- local machine verifies hashes/allowlist and stages files for review

No network access is performed by this script.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

TOOL_VERSION = "collector_package/1"
SCHEMA_VERSION = 1
ALLOWED_EXTENSIONS = {".html", ".htm", ".txt", ".json", ".jsonl", ".pdf", ".rtf", ".odt", ".md"}
LAW_SOURCE_HOSTS = frozenset({"pravo.gov.ru", "publication.pravo.gov.ru", "vsrf.ru"})
DEFAULT_SOURCE_HOSTS = LAW_SOURCE_HOSTS
MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024
USER_AGENT = "CourtDraft-Collector/1"


class CollectorError(ValueError):
    """User-facing validation error."""


def _now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise CollectorError(f"Файл не найден: {path}") from exc
    except OSError as exc:
        raise CollectorError(f"Не удалось прочитать {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise CollectorError(f"Битый JSON в {path}: {exc.msg}") from exc


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _require_str(obj: dict[str, Any], key: str, where: str) -> str:
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        raise CollectorError(f"{where}: поле {key!r} должно быть непустой строкой")
    return value.strip()


def _validate_source_url(url: str, *, where: str, allow_hosts: set[str]) -> None:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host:
        raise CollectorError(f"{where}: source_url должен быть https URL")
    if host not in allow_hosts:
        raise CollectorError(f"{where}: source_url host {host!r} не в allowlist")


def _validate_request(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise CollectorError("request.json должен быть JSON-объектом")
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise CollectorError("request.json: schema_version должен быть 1")
    _require_str(payload, "request_id", "request.json")
    items = payload.get("items")
    if not isinstance(items, list) or not items:
        raise CollectorError("request.json: items должен быть непустым списком")
    seen: set[str] = set()
    for i, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            raise CollectorError(f"request.json: item #{i} должен быть объектом")
        item_id = _require_str(item, "item_id", f"request item #{i}")
        if item_id in seen:
            raise CollectorError(f"request.json: дублирующийся item_id {item_id!r}")
        seen.add(item_id)
        _require_str(item, "kind", f"request item {item_id}")
        _require_str(item, "query", f"request item {item_id}")
    return payload


def _validate_manifest(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise CollectorError("manifest.json должен быть JSON-объектом")
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise CollectorError("manifest.json: schema_version должен быть 1")
    _require_str(payload, "package_id", "manifest.json")
    _require_str(payload, "request_id", "manifest.json")
    items = payload.get("items")
    if not isinstance(items, list):
        raise CollectorError("manifest.json: items должен быть списком")
    seen: set[str] = set()
    for i, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            raise CollectorError(f"manifest.json: item #{i} должен быть объектом")
        item_id = _require_str(item, "item_id", f"manifest item #{i}")
        if item_id in seen:
            raise CollectorError(f"manifest.json: дублирующийся item_id {item_id!r}")
        seen.add(item_id)
        status = _require_str(item, "status", f"manifest item {item_id}")
        if status not in {"collected", "not_found", "skipped"}:
            raise CollectorError(f"manifest item {item_id}: недопустимый status {status!r}")
        if status == "collected":
            _require_str(item, "filename", f"manifest item {item_id}")
            _require_str(item, "sha256", f"manifest item {item_id}")
            _require_str(item, "source_url", f"manifest item {item_id}")
    return payload


@dataclass
class VerifyResult:
    ok: bool
    errors: list[str]
    checked_files: int


def verify_package(package_dir: Path, *, allow_hosts: set[str]) -> VerifyResult:
    errors: list[str] = []
    manifest_path = package_dir / "manifest.json"
    request_path = package_dir / "request.json"
    manifest = _validate_manifest(_load_json(manifest_path))
    request = _validate_request(_load_json(request_path))
    if manifest.get("request_id") != request.get("request_id"):
        errors.append("request_id в manifest.json и request.json не совпадает")
    request_ids = {
        _require_str(item, "item_id", "request item")
        for item in request.get("items", [])
        if isinstance(item, dict)
    }
    checked = 0
    for item in manifest.get("items", []):
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("item_id", "?"))
        if item_id not in request_ids:
            errors.append(f"{item_id}: отсутствует в request.json")
        status = item.get("status")
        if status != "collected":
            continue
        filename = _require_str(item, "filename", f"manifest item {item_id}")
        rel = Path(filename)
        if rel.is_absolute() or ".." in rel.parts:
            errors.append(f"{item_id}: небезопасный путь filename")
            continue
        if rel.suffix.lower() not in ALLOWED_EXTENSIONS:
            errors.append(f"{item_id}: недопустимое расширение {rel.suffix!r}")
            continue
        file_path = package_dir / rel
        if not file_path.exists():
            errors.append(f"{item_id}: файл не найден: {filename}")
            continue
        actual = _sha256(file_path)
        expected = _require_str(item, "sha256", f"manifest item {item_id}").lower()
        if actual.lower() != expected:
            errors.append(f"{item_id}: sha256 не совпадает")
            continue
        source_url = _require_str(item, "source_url", f"manifest item {item_id}")
        try:
            _validate_source_url(
                source_url,
                where=f"manifest item {item_id}",
                allow_hosts=allow_hosts,
            )
        except CollectorError as exc:
            errors.append(str(exc))
            continue
        checked += 1
    return VerifyResult(ok=not errors, errors=errors, checked_files=checked)


def cmd_init_request(args: argparse.Namespace) -> int:
    out = Path(args.out)
    if out.exists() and not args.force:
        raise CollectorError(f"Файл уже существует: {out} (используйте --force)")
    payload = {
        "schema_version": SCHEMA_VERSION,
        "request_id": args.request_id,
        "created_at": _now_iso(),
        "purpose": args.purpose,
        "items": [],
        "notes": "Без ПДн. Только обезличенный запрос на материалы.",
    }
    _write_json(out, payload)
    print(f"created: {out}")
    return 0


def cmd_init_package(args: argparse.Namespace) -> int:
    package_dir = Path(args.package_dir)
    package_dir.mkdir(parents=True, exist_ok=True)
    (package_dir / "files").mkdir(exist_ok=True)
    request = _validate_request(_load_json(Path(args.request)))
    manifest_path = package_dir / "manifest.json"
    if manifest_path.exists() and not args.force:
        raise CollectorError(f"Файл уже существует: {manifest_path} (используйте --force)")
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "package_id": args.package_id,
        "request_id": request["request_id"],
        "created_at": _now_iso(),
        "collector": {"name": "collector", "version": TOOL_VERSION},
        "items": [],
    }
    _write_json(manifest_path, manifest)
    shutil.copy2(Path(args.request), package_dir / "request.json")
    print(f"created: {package_dir}")
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    package_dir = Path(args.package_dir)
    manifest_path = package_dir / "manifest.json"
    manifest = _validate_manifest(_load_json(manifest_path))
    request = _validate_request(_load_json(package_dir / "request.json"))
    request_ids = {item["item_id"] for item in request["items"] if isinstance(item, dict)}
    item_id = args.item_id
    if item_id not in request_ids:
        raise CollectorError(f"item_id {item_id!r} отсутствует в request.json")
    items = manifest["items"]
    items = [it for it in items if not (isinstance(it, dict) and it.get("item_id") == item_id)]
    if args.status != "collected":
        items.append(
            {
                "item_id": item_id,
                "kind": args.kind,
                "status": args.status,
                "note": args.note or "",
            }
        )
        manifest["items"] = items
        _write_json(manifest_path, manifest)
        print(f"updated: {item_id} -> {args.status}")
        return 0
    if not args.file or not args.source_url:
        raise CollectorError("для status=collected нужны --file и --source-url")
    src = Path(args.file)
    if not src.exists():
        raise CollectorError(f"Файл не найден: {src}")
    if src.suffix.lower() not in ALLOWED_EXTENSIONS:
        raise CollectorError(f"Недопустимое расширение: {src.suffix}")
    allow_hosts = set(DEFAULT_SOURCE_HOSTS)
    if args.allow_host:
        allow_hosts.update(h.lower().strip() for h in args.allow_host)
    _validate_source_url(args.source_url, where=item_id, allow_hosts=allow_hosts)
    dest_name = args.name or src.name
    dest_rel = Path("files") / dest_name
    if dest_rel.is_absolute() or ".." in dest_rel.parts:
        raise CollectorError("Недопустимое имя файла")
    dest = package_dir / dest_rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    items.append({
        "item_id": item_id,
        "kind": args.kind,
        "status": "collected",
        "filename": dest_rel.as_posix(),
        "sha256": _sha256(dest),
        "source_url": args.source_url,
        "retrieved_at": args.retrieved_at or _now_iso(),
        "content_type": args.content_type or "application/octet-stream",
        "edition_date": args.edition_date or "",
        "verified": False,
        "note": args.note or "редакция/источник требуют проверки специалистом",
    })
    manifest["items"] = items
    _write_json(manifest_path, manifest)
    print(f"added: {item_id} -> {dest_rel.as_posix()}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    allow_hosts = set(DEFAULT_SOURCE_HOSTS)
    if args.allow_host:
        allow_hosts.update(h.lower().strip() for h in args.allow_host)
    result = verify_package(Path(args.package_dir), allow_hosts=allow_hosts)
    if result.ok:
        print(f"OK: package verified, files={result.checked_files}")
        return 0
    print(f"FAILED: {len(result.errors)} error(s)")
    for err in result.errors:
        print(f"- {err}")
    return 2




def cmd_fetch(args: argparse.Namespace) -> int:
    package_dir = Path(args.package_dir)
    manifest_path = package_dir / "manifest.json"
    manifest = _validate_manifest(_load_json(manifest_path))
    request = _validate_request(_load_json(package_dir / "request.json"))
    request_ids = {item["item_id"] for item in request["items"] if isinstance(item, dict)}
    item_id = args.item_id
    if item_id not in request_ids:
        raise CollectorError(f"item_id {item_id!r} отсутствует в request.json")
    allow_hosts = set(DEFAULT_SOURCE_HOSTS)
    if args.allow_host:
        allow_hosts.update(h.lower().strip() for h in args.allow_host)
    _validate_source_url(args.source_url, where=item_id, allow_hosts=allow_hosts)
    #: Расширение и имя проверяем ДО сети: иначе неверный --ext уходит в
    #: реальную загрузку и падает сетевым исключением вместо понятной ошибки.
    ext = args.ext or ".html"
    if not ext.startswith("."):
        ext = "." + ext
    if ext.lower() not in ALLOWED_EXTENSIONS:
        raise CollectorError(f"Недопустимое расширение: {ext}")
    dest_name = args.name or f"{item_id}{ext}"
    dest_rel = Path("files") / dest_name
    if dest_rel.is_absolute() or ".." in dest_rel.parts:
        raise CollectorError("Недопустимое имя файла")
    req = Request(args.source_url, headers={"User-Agent": USER_AGENT})  # noqa: S310
    with urlopen(req, timeout=args.timeout) as resp:  # noqa: S310 - allowlist validated
        content_type = str(resp.headers.get("Content-Type") or "application/octet-stream")
        data = resp.read(MAX_DOWNLOAD_BYTES + 1)
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise CollectorError(f"{item_id}: файл слишком большой (> {MAX_DOWNLOAD_BYTES} bytes)")
    dest = package_dir / dest_rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    items = [
        it
        for it in manifest["items"]
        if not (isinstance(it, dict) and it.get("item_id") == item_id)
    ]
    items.append({
        "item_id": item_id,
        "kind": args.kind,
        "status": "collected",
        "filename": dest_rel.as_posix(),
        "sha256": _sha256(dest),
        "source_url": args.source_url,
        "retrieved_at": _now_iso(),
        "content_type": content_type.split(";")[0].strip(),
        "edition_date": args.edition_date or "",
        "verified": False,
        "note": args.note or "источник скачан collector; требует проверки специалистом",
    })
    manifest["items"] = items
    _write_json(manifest_path, manifest)
    print(f"fetched: {item_id} -> {dest_rel.as_posix()} ({len(data)} bytes)")
    return 0
def cmd_stage_import(args: argparse.Namespace) -> int:
    package_dir = Path(args.package_dir)
    allow_hosts = set(DEFAULT_SOURCE_HOSTS)
    if args.allow_host:
        allow_hosts.update(h.lower().strip() for h in args.allow_host)
    result = verify_package(package_dir, allow_hosts=allow_hosts)
    if not result.ok:
        print(f"FAILED: {len(result.errors)} error(s)")
        for err in result.errors:
            print(f"- {err}")
        return 2
    manifest = _validate_manifest(_load_json(package_dir / "manifest.json"))
    package_id = str(manifest["package_id"])
    inbox = Path(args.inbox) / package_id
    if inbox.exists() and not args.force:
        raise CollectorError(f"Папка уже существует: {inbox} (используйте --force)")
    (inbox / "files").mkdir(parents=True, exist_ok=True)
    shutil.copy2(package_dir / "manifest.json", inbox / "manifest.json")
    shutil.copy2(package_dir / "request.json", inbox / "request.json")
    copied = 0
    for item in manifest["items"]:
        if not isinstance(item, dict) or item.get("status") != "collected":
            continue
        filename = str(item["filename"])
        src = package_dir / filename
        dest = inbox / filename
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        copied += 1
    report = {
        "tool_version": TOOL_VERSION,
        "imported_at": _now_iso(),
        "package_id": package_id,
        "request_id": manifest["request_id"],
        "files_copied": copied,
        "status": "staged",
        "note": "Файлы только staged. Индексация/использование после ручной проверки.",
    }
    _write_json(inbox / "import_report.json", report)
    print(f"staged: {inbox} (files={copied})")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Offline collector package tool")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("init-request", help="Create request.json template")
    r.add_argument("--out", required=True)
    r.add_argument("--request-id", required=True)
    r.add_argument("--purpose", default="law")
    r.add_argument("--force", action="store_true")
    r.set_defaults(func=cmd_init_request)

    ip = sub.add_parser("init-package", help="Create package from request")
    ip.add_argument("--package-dir", required=True)
    ip.add_argument("--request", required=True)
    ip.add_argument("--package-id", required=True)
    ip.add_argument("--force", action="store_true")
    ip.set_defaults(func=cmd_init_package)

    a = sub.add_parser("add", help="Add collected file or status to manifest")
    a.add_argument("--package-dir", required=True)
    a.add_argument("--item-id", required=True)
    a.add_argument("--kind", default="law")
    a.add_argument("--status", default="collected", choices=["collected", "not_found", "skipped"])
    a.add_argument("--file")
    a.add_argument("--name")
    a.add_argument("--source-url")
    a.add_argument("--retrieved-at")
    a.add_argument("--content-type")
    a.add_argument("--edition-date")
    a.add_argument("--note")
    a.add_argument("--allow-host", action="append")
    a.set_defaults(func=cmd_add)

    v = sub.add_parser("verify", help="Verify package hashes and manifest")
    v.add_argument("--package-dir", required=True)
    v.add_argument("--allow-host", action="append")
    v.set_defaults(func=cmd_verify)

    si = sub.add_parser("stage-import", help="Verify and copy package into local inbox")
    si.add_argument("--package-dir", required=True)
    si.add_argument("--inbox", default="data/collector/inbox")
    si.add_argument("--allow-host", action="append")
    si.add_argument("--force", action="store_true")
    si.set_defaults(func=cmd_stage_import)

    f = sub.add_parser("fetch", help="Download URL from allowlist into package")
    f.add_argument("--package-dir", required=True)
    f.add_argument("--item-id", required=True)
    f.add_argument("--kind", default="law")
    f.add_argument("--source-url", required=True)
    f.add_argument("--name")
    f.add_argument("--ext", default=".html")
    f.add_argument("--timeout", type=int, default=30)
    f.add_argument("--edition-date")
    f.add_argument("--note")
    f.add_argument("--allow-host", action="append")
    f.set_defaults(func=cmd_fetch)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except CollectorError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
