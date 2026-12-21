"""Атомарная публикация CKB wiki snapshot (P0-D).

Протокол (DB authority + FS CURRENT pointer):
1. Создать staging dir: <root>/<case_id>/.staging/<build_id>/...
2. Записать файлы snapshot + manifest.json, fsync файлов и каталога.
3. Посчитать SHA-256 manifest/content и сверить.
4. Применить publish gate (P0-G): unresolved/open questions, unresolved contradictions,
   non-verified/ambiguous/invalid source spans => publish запрещён.
5. Вызвать repo.publish_wiki_version_candidate() (DB flush) — фиксирует intent в DB.
6. Атомарно записать CURRENT.tmp -> CURRENT (os.replace, same volume).
7. Read-back verify: CURRENT -> manifest -> checksums -> DB version.
8. Caller commit-ит DB transaction. При ошибке после rename до commit вызывается
   rollback_current_pointer() для восстановления previous CURRENT.

Crash-point поведение:
- до шага 6: staging остаётся мусором, CURRENT/DB current не меняются.
- после шага 6, до commit DB: publisher пытается восстановить previous CURRENT и
  пометить ошибку в pointer; caller делает rollback DB tx.
- после commit DB, но при сбое verify: считаем инцидентом; DB уже authoritative,
  указатель должен быть восстановлен на committed version.

Ограничения:
- no in-place overwrite published snapshot dir;
- unique current per case обеспечивается DB partial unique index + idempotency/lock token;
- никаких wall-clock значений в контенте snapshot.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.ckb_repository import CkbPublishCandidateResult, CkbRepository
from app.services.ckb.wiki_materializer import CkbWikiSnapshot, RenderedWiki, manifest_to_bytes

PUBLISHER_VERSION = "ckb-publisher-v1"
logger = logging.getLogger(__name__)


class CkbPublishError(RuntimeError):
    """Ошибка публикации CKB snapshot."""


class CkbPublishBlockedError(CkbPublishError):
    """Публикация заблокирована publish-gate (P0-G)."""


def evaluate_publish_gate(snapshot: CkbWikiSnapshot) -> list[str]:
    """Возвращает причины блокировки публикации. Пустой список = можно публиковать."""

    reasons: list[str] = []
    for question in snapshot.questions:
        if str(question.status).lower() in {"open", "deferred"}:
            reasons.append(f"unresolved_question:{question.id}:{question.status}")
    for contradiction in snapshot.contradictions:
        if str(contradiction.resolution_status).lower() != "resolved":
            reasons.append(
                "unresolved_contradiction:"
                f"{contradiction.id}:{contradiction.resolution_status}"
            )
    for span in snapshot.source_spans:
        status = str(span.validation_status).lower()
        if status != "verified":
            reasons.append(f"non_verified_anchor:{span.id}:{status}")
    for assertion in snapshot.assertions:
        if str(assertion.truth_status) != "UNDETERMINED":
            reasons.append(f"invalid_truth_status:{assertion.id}:{assertion.truth_status}")
    return reasons


@dataclass(frozen=True, slots=True)
class CkbPublishResult:
    case_id: str
    wiki_version_id: str
    build_id: str
    snapshot_path: str
    current_pointer_path: str
    manifest_sha256: str
    previous_version_id: str | None
    idempotent: bool


def _fsync_file(path: Path) -> None:
    with path.open("rb") as fh:
        os.fsync(fh.fileno())


def _fsync_dir(path: Path) -> None:
    # На Windows fsync каталога может быть недоступен; это best-effort.
    try:
        fd = os.open(str(path), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        # Не падаем на платформах без dir fsync; файлы уже fsync-нуты.
        return
    finally:
        os.close(fd)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    _fsync_dir(path.parent)


def _safe_case_root(storage_root: Path, case_id: str) -> Path:
    # case_id должен быть безопасным именем каталога (UUID/slug без traversal).
    safe = str(case_id).strip()
    if not safe or "/" in safe or "\\" in safe or ".." in safe or ":" in safe:
        raise CkbPublishError("invalid case_id for filesystem path")
    # abspath/normcase не трогают FS, поэтому нет гонки resolve() при
    # параллельном создании каталогов разными publish-потоками.
    base = Path(os.path.abspath(storage_root / "ckb"))
    root = Path(os.path.abspath(base / safe))
    base_cmp = os.path.normcase(str(base))
    root_cmp = os.path.normcase(str(root))
    if os.path.commonpath([base_cmp, root_cmp]) != base_cmp or root_cmp == base_cmp:
        raise CkbPublishError("case path escapes ckb storage root")
    return root


def _read_current(path: Path) -> str | None:
    if not path.exists():
        return None
    value = path.read_text(encoding="utf-8").strip()
    return value or None


def _write_current_atomic(current_path: Path, snapshot_rel_path: str) -> None:
    _atomic_write_bytes(current_path, (snapshot_rel_path + "\n").encode("utf-8"))


def rollback_current_pointer(*, current_path: Path, previous_pointer: str | None) -> None:
    """Восстанавливает CURRENT после неудачной публикации после rename."""

    if previous_pointer is None:
        if current_path.exists():
            current_path.unlink()
        return
    _write_current_atomic(current_path, previous_pointer)


def _verify_snapshot(snapshot_dir: Path, expected_manifest_sha256: str) -> dict[str, Any]:
    manifest_path = snapshot_dir / "manifest.json"
    if not manifest_path.is_file():
        raise CkbPublishError("manifest.json missing in snapshot")
    manifest_raw = manifest_path.read_bytes()
    manifest_obj = json.loads(manifest_raw.decode("utf-8"))
    if not isinstance(manifest_obj, dict):
        raise CkbPublishError("manifest is invalid")
    manifest: dict[str, Any] = manifest_obj
    actual_manifest_sha = manifest.get("manifest_sha256")
    canonical = manifest_to_bytes(manifest)
    canonical_obj_raw = json.loads(canonical.decode("utf-8"))
    if not isinstance(canonical_obj_raw, dict):
        raise CkbPublishError("canonical manifest is invalid")
    canonical_obj: dict[str, Any] = canonical_obj_raw
    if canonical_obj.get("manifest_sha256") != expected_manifest_sha256:
        raise CkbPublishError("manifest sha256 mismatch")
    if actual_manifest_sha != expected_manifest_sha256:
        raise CkbPublishError("manifest sha256 field mismatch")
    checksums = manifest.get("checksums")
    if not isinstance(checksums, dict):
        raise CkbPublishError("manifest checksums missing")
    for rel_path, expected_sha in checksums.items():
        if not isinstance(rel_path, str) or not isinstance(expected_sha, str):
            raise CkbPublishError("invalid checksum entry")
        file_path = snapshot_dir / rel_path
        if not file_path.is_file():
            raise CkbPublishError(f"snapshot file missing: {rel_path}")
        actual = hashlib.sha256(file_path.read_bytes()).hexdigest()
        if actual != expected_sha:
            raise CkbPublishError(f"checksum mismatch: {rel_path}")
    return manifest


class CkbWikiPublisher:
    def __init__(self, *, storage_root: Path) -> None:
        self._storage_root = storage_root

    def case_root(self, case_id: str) -> Path:
        return _safe_case_root(self._storage_root, case_id)

    def current_pointer_path(self, case_id: str) -> Path:
        return self.case_root(case_id) / "CURRENT"

    def snapshot_dir_for_build(self, case_id: str, build_id: str) -> Path:
        return self.case_root(case_id) / "snapshots" / str(build_id)

    def staging_dir_for_build(self, case_id: str, build_id: str) -> Path:
        return self.case_root(case_id) / ".staging" / str(build_id)

    def write_staging_snapshot(self, *, case_id: str, build_id: str, rendered: RenderedWiki) -> Path:  # noqa: E501
        """Пишет snapshot в staging. Не трогает CURRENT и published snapshots."""

        final_dir = self.snapshot_dir_for_build(case_id, build_id)
        if final_dir.exists():
            # No in-place overwrite: существующий immutable snapshot не перезаписываем.
            raise CkbPublishError("snapshot directory already exists")
        staging = self.staging_dir_for_build(case_id, build_id)
        if staging.exists():
            # Предыдущий staging мог остаться после crash; удаляем только staging.
            # Это не published snapshot.
            for child in sorted(staging.rglob("*"), reverse=True):
                if child.is_file():
                    child.unlink()
                elif child.is_dir():
                    child.rmdir()
            staging.rmdir()
        staging.mkdir(parents=True, exist_ok=False)

        for page in rendered.pages:
            target = staging / page.path
            target.parent.mkdir(parents=True, exist_ok=True)
            data = page.content.encode("utf-8")
            with target.open("wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            actual_sha = hashlib.sha256(data).hexdigest()
            if actual_sha != page.sha256:
                raise CkbPublishError(f"page checksum mismatch during staging: {page.path}")

        manifest_bytes = manifest_to_bytes(rendered.manifest)
        manifest_path = staging / "manifest.json"
        with manifest_path.open("wb") as fh:
            fh.write(manifest_bytes)
            fh.flush()
            os.fsync(fh.fileno())
        _fsync_dir(staging)

        # Проверяем staging до любых pointer/DB действий.
        _verify_snapshot(staging, rendered.manifest_sha256)

        # Перемещаем staging -> immutable snapshot dir (atomic rename on same volume).
        final_dir.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staging, final_dir)
        _fsync_dir(final_dir.parent)
        return final_dir

    def _snapshot_rel_path(self, snapshot_dir: Path, case_id: str) -> str:
        root = self.case_root(case_id)
        return snapshot_dir.resolve().relative_to(root.resolve()).as_posix()

    def acquire_publish_lock(self, *, case_id: str, idempotency_key: str) -> Path:
        """Простой lock/idempotency guard для publish.

        Один active lock на case. Тот же idempotency_key может переиспользовать lock
        (idempotent retry). Другой key при активном lock блокируется.
        """

        case_root = self.case_root(case_id)
        case_root.mkdir(parents=True, exist_ok=True)
        lock_path = case_root / ".publish.lock"
        payload = json.dumps(
            {"idempotency_key": idempotency_key, "case_id": case_id},
            ensure_ascii=False,
            sort_keys=True,
        )
        if lock_path.exists():
            try:
                existing = json.loads(lock_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                existing = {}
            if existing.get("idempotency_key") == idempotency_key:
                return lock_path
            raise CkbPublishError("publish lock is active for another idempotency key")
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError as exc:
            raise CkbPublishError("publish lock is active") from exc
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        return lock_path

    def release_publish_lock(self, lock_path: Path) -> None:
        if lock_path.exists():
            lock_path.unlink()

    async def publish_rendered(
        self,
        *,
        session: AsyncSession,
        case_id: uuid.UUID,
        build_id: uuid.UUID,
        wiki_version_id: uuid.UUID,
        rendered: RenderedWiki,
        idempotency_key: str | None = None,
        expected_previous_version_id: uuid.UUID | None = None,
        snapshot: CkbWikiSnapshot | None = None,
        enforce_gate: bool = True,
    ) -> CkbPublishResult:
        """Публикует уже отрендеренный snapshot.

        Caller управляет DB transaction commit/rollback. Этот метод делает flush DB
        через repository и затем переключает CURRENT. Если после rename произойдёт
        ошибка до commit, метод попытается восстановить previous CURRENT.
        """

        case_id_str = str(case_id)
        build_id_str = str(build_id)
        case_root = self.case_root(case_id_str)
        case_root.mkdir(parents=True, exist_ok=True)
        current_path = self.current_pointer_path(case_id_str)
        previous_pointer = _read_current(current_path)

        lock_path: Path | None = None
        if idempotency_key:
            lock_path = self.acquire_publish_lock(case_id=case_id_str, idempotency_key=idempotency_key)  # noqa: E501

        try:
            # Идемпотентность: если pointer уже указывает на тот же build snapshot и DB current совпадает.  # noqa: E501
            repo = CkbRepository(session)
            current_db = await repo.get_current_published_wiki_version(case_id)
            target_snapshot_dir = self.snapshot_dir_for_build(case_id_str, build_id_str)
            target_rel = self._snapshot_rel_path(target_snapshot_dir, case_id_str)
            if (
                current_db is not None
                and str(current_db.id) == str(wiki_version_id)
                and previous_pointer == target_rel
            ):
                return CkbPublishResult(
                    case_id=case_id_str,
                    wiki_version_id=str(wiki_version_id),
                    build_id=build_id_str,
                    snapshot_path=target_rel,
                    current_pointer_path=current_path.as_posix(),
                    manifest_sha256=rendered.manifest_sha256,
                    previous_version_id=(
                        str(current_db.previous_version_id)
                        if current_db.previous_version_id
                        else None
                    ),
                    idempotent=True,
                )

            # P0-G publish gate.
            if enforce_gate:
                if snapshot is None:
                    raise CkbPublishBlockedError("publish gate requires snapshot")
                reasons = evaluate_publish_gate(snapshot)
                if reasons:
                    raise CkbPublishBlockedError("publish blocked: " + "; ".join(reasons))

            # Snapshot write (staging -> immutable dir). No in-place overwrite.
            if target_snapshot_dir.exists():
                # Если snapshot уже существует, проверяем checksum и используем его (idempotent retry).  # noqa: E501
                _verify_snapshot(target_snapshot_dir, rendered.manifest_sha256)
            else:
                self.write_staging_snapshot(
                    case_id=case_id_str, build_id=build_id_str, rendered=rendered
                )

            # DB candidate (flush only; commit by caller).
            publish_result: CkbPublishCandidateResult = await repo.publish_wiki_version_candidate(
                case_id,
                wiki_version_id,
                published_at=datetime.now(UTC),
                publish_idempotency_key=idempotency_key,
            )

            # Optional safety check against lost update.
            if expected_previous_version_id is not None:
                actual_prev = publish_result.wiki_version.previous_version_id
                if actual_prev is not None and str(actual_prev) != str(expected_previous_version_id):  # noqa: E501
                    raise CkbPublishError("previous_version_id mismatch (concurrent publish)")

            # Atomic CURRENT switch.
            try:
                _write_current_atomic(current_path, target_rel)
                # Read-back verify FS + manifest.
                current_value = _read_current(current_path)
                if current_value != target_rel:
                    raise CkbPublishError("CURRENT read-back mismatch")
                _verify_snapshot(target_snapshot_dir, rendered.manifest_sha256)
            except Exception as exc:
                # Rollback pointer to previous value when possible.
                try:
                    rollback_current_pointer(
                        current_path=current_path, previous_pointer=previous_pointer
                    )
                except Exception as rollback_exc:
                    # Pointer rollback failure is surfaced as publish error; DB tx should be rolled back by caller.  # noqa: E501
                    logger.warning("CURRENT rollback failed: %s", rollback_exc)
                raise CkbPublishError(f"publish failed after staging/DB flush: {exc}") from exc

            return CkbPublishResult(
                case_id=case_id_str,
                wiki_version_id=str(publish_result.wiki_version.id),
                build_id=build_id_str,
                snapshot_path=target_rel,
                current_pointer_path=current_path.as_posix(),
                manifest_sha256=rendered.manifest_sha256,
                previous_version_id=(
                    str(publish_result.wiki_version.previous_version_id)
                    if publish_result.wiki_version.previous_version_id
                    else None
                ),
                idempotent=False,
            )
        finally:
            # Lock освобождается после завершения попытки publish. DB commit/rollback — ответственность caller.  # noqa: E501
            if lock_path is not None:
                self.release_publish_lock(lock_path)

    def read_published_manifest(self, *, case_id: str) -> dict[str, Any] | None:
        """Читает manifest опубликованного snapshot по CURRENT. Read-only."""

        current_path = self.current_pointer_path(case_id)
        current = _read_current(current_path)
        if not current:
            return None
        snapshot_dir = (self.case_root(case_id) / current).resolve()
        root = self.case_root(case_id).resolve()
        if root not in snapshot_dir.parents and snapshot_dir != root:
            raise CkbPublishError("CURRENT points outside case root")
        manifest_path = snapshot_dir / "manifest.json"
        if not manifest_path.is_file():
            raise CkbPublishError("CURRENT points to missing manifest")
        manifest_obj = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest_obj, dict):
            raise CkbPublishError("published manifest is invalid")
        manifest: dict[str, Any] = manifest_obj
        manifest_sha = manifest.get("manifest_sha256")
        if not isinstance(manifest_sha, str):
            raise CkbPublishError("published manifest missing sha256")
        _verify_snapshot(snapshot_dir, manifest_sha)
        return manifest
