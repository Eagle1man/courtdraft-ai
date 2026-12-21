"""Local legal snapshot/provisions/editions loader (Stage 2 scaffold).

Imports metadata from existing `data/laws` JSON registry into legal_* tables
as a traceable snapshot with honest provenance/limitations.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.case_evidence import (
    LegalActRepository,
    LegalEditionRepository,
    LegalProvisionRepository,
    LegalSourceSnapshotRepository,
)
from app.verification.laws import FILE_CODES, KNOWN_CODES, _parse_date


def _file_code_to_code(stem: str) -> str:
    return FILE_CODES.get(stem.upper(), stem.upper())


def _snapshot_manifest(laws_dir: Path) -> tuple[list[Path], str]:
    files = (
        sorted(p for p in laws_dir.glob("*.json") if p.is_file())
        if laws_dir.exists()
        else []
    )
    manifest_src = "|".join(
        f"{p.name}:{p.stat().st_size}:{int(p.stat().st_mtime)}" for p in files
    )
    manifest_hash = (
        hashlib.sha256(manifest_src.encode("utf-8")).hexdigest()
        if files
        else hashlib.sha256(str(laws_dir).encode()).hexdigest()
    )
    return files, manifest_hash


def _read_law_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


async def load_local_legal_snapshot(session: AsyncSession, laws_dir: Path) -> dict[str, Any]:
    """Load local laws metadata into legal registry tables (idempotent upsert-style by IDs)."""
    acts = LegalActRepository(session)
    provisions = LegalProvisionRepository(session)
    editions = LegalEditionRepository(session)
    snapshots = LegalSourceSnapshotRepository(session)

    files, manifest_hash = await asyncio.to_thread(_snapshot_manifest, laws_dir)
    snapshot_id = f"local-laws-{manifest_hash[:16]}"

    imported_acts = 0
    imported_provisions = 0
    imported_editions = 0
    codes: list[str] = []

    for path in files:
        code = _file_code_to_code(path.stem)
        if code not in KNOWN_CODES:
            continue
        codes.append(code)
        data = await asyncio.to_thread(_read_law_json, path)
        act_external_id = f"ru:{code.lower()}"
        act = await acts.upsert(
            act_id=act_external_id,
            jurisdiction="RU",
            act_type="code",
            code=code,
            act_number="",
            act_date=None,
            title=str(data.get("title") or code),
            source_metadata={
                "source": "local_data_laws",
                "file": path.name,
                "snapshot_id": snapshot_id,
            },
        )
        imported_acts += 1

        for item in data.get("articles", []):
            article = str(item.get("article") or "").strip()
            if not article:
                continue
            provision_external_id = f"{act_external_id}:art:{article}"
            title = str(item.get("title") or "")
            text_hash = hashlib.sha256(f"{code}|{article}|{title}".encode()).hexdigest()
            prov = await provisions.upsert(
                act_id=act.id,
                provision_id=provision_external_id,
                article=article,
                part=None,
                point=None,
                paragraph=None,
                text="",  # metadata-only in local scaffold
                text_hash=text_hash,
                metadata_json={
                    "source": "local_data_laws",
                    "file": path.name,
                    "snapshot_id": snapshot_id,
                },
            )
            imported_provisions += 1

            vf = _parse_date(item.get("valid_from"))
            vt = _parse_date(item.get("valid_to"))
            history_available = bool(vf or vt)
            edition_external_id = (
                f"{provision_external_id}:ed:"
                f"{vf.isoformat() if vf else 'na'}:"
                f"{vt.isoformat() if vt else 'open'}"
            )
            record_src = f"{provision_external_id}|{vf}|{vt}|{history_available}|local_data_laws"
            # Listing editions to emulate an upsert is costly; query by edition_id instead.
            from sqlalchemy import select

            from app.models.entities import LegalEdition as LegalEditionModel

            existing = (
                await session.execute(
                    select(LegalEditionModel).where(
                        LegalEditionModel.edition_id == edition_external_id
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                await editions.add(
                    provision_id=prov.id,
                    edition_id=edition_external_id,
                    effective_from=vf,
                    effective_to=vt,
                    consolidation_status="history_unverified"
                    if not history_available
                    else "derived_consolidation",
                    source_status="secondary_dataset",
                    history_available=history_available,
                    source_name="local_data_laws",
                    source_url="",
                    source_artifact_sha256=manifest_hash,
                    retrieved_at=datetime.now(UTC),
                    extractor_version="laws.json.metadata.v1",
                    record_hash=hashlib.sha256(record_src.encode("utf-8")).hexdigest(),
                    limitations=[
                        "metadata_only_no_full_text",
                        "edition_history_not_verified",
                    ],
                    metadata_json={"snapshot_id": snapshot_id, "file": path.name},
                )
                imported_editions += 1

    snapshot = await snapshots.upsert(
        snapshot_id=snapshot_id,
        provider="local",
        retrieved_at=datetime.now(UTC),
        manifest_hash=manifest_hash,
        coverage_stats={
            "codes": sorted(set(codes)),
            "acts": imported_acts,
            "provisions": imported_provisions,
            "editions_imported": imported_editions,
            "files": len(files),
        },
        limitations=[
            "local_registry_metadata_only",
            "no_full_provision_text",
            "history_unverified",
            "not_official_pravo_gov_snapshot",
        ],
        metadata_json={"laws_dir": str(laws_dir)},
    )
    await session.commit()
    return {
        "snapshot_id": snapshot.snapshot_id,
        "manifest_hash": manifest_hash,
        "codes": sorted(set(codes)),
        "acts": imported_acts,
        "provisions": imported_provisions,
        "editions_imported": imported_editions,
    }


def load_local_legal_snapshot_sync(db_path: Path, laws_dir: Path) -> dict[str, Any] | None:
    """Sync, idempotent import of local laws metadata into legal_* tables (SQLite).

    Used to ensure imported DB snapshot entities exist for sync callers
    (resolver/verification/rag). Honest provenance/limitations preserved.
    """
    import json as _json
    import sqlite3
    import uuid as _uuid
    from datetime import UTC
    from datetime import datetime as _dt

    files, manifest_hash = _snapshot_manifest(laws_dir)
    snapshot_id = f"local-laws-{manifest_hash[:16]}"

    if not db_path.exists():
        return None
    try:
        conn = sqlite3.connect(str(db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
    except Exception:
        return None
    try:
        # ensure tables exist (created by migrations/create_all in normal flows)
        cur = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='legal_source_snapshots'"
        )
        if cur.fetchone() is None:
            return None
        # if same snapshot already present, skip heavy work
        row = conn.execute(
            "SELECT snapshot_id FROM legal_source_snapshots WHERE snapshot_id=?", (snapshot_id,)
        ).fetchone()
        if row is not None:
            # still ensure counts reflect? minimal: return existing meta
            return {"snapshot_id": snapshot_id, "manifest_hash": manifest_hash, "skipped": True}

        now = _dt.now(UTC).isoformat()
        imported_acts = 0
        imported_provisions = 0
        imported_editions = 0
        codes: list[str] = []

        def upsert_act(
            act_external_id: str,
            code: str,
            title: str,
            source_metadata: dict[str, Any],
        ) -> str:
            nonlocal imported_acts
            ex = conn.execute(
                "SELECT id FROM legal_acts WHERE act_id=?", (act_external_id,)
            ).fetchone()
            if ex:
                conn.execute(
                    "UPDATE legal_acts SET code=?, title=?, source_metadata=?, "
                    "updated_at=? WHERE id=?",
                    (code, title, _json.dumps(source_metadata, ensure_ascii=False), now, ex["id"]),
                )
                return str(ex["id"])
            aid = str(_uuid.uuid4())
            conn.execute(
                "INSERT INTO legal_acts(id,act_id,jurisdiction,act_type,code,"
                "act_number,act_date,title,source_metadata,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    aid,
                    act_external_id,
                    "RU",
                    "code",
                    code,
                    "",
                    None,
                    title,
                    _json.dumps(source_metadata, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            imported_acts += 1
            return aid

        def upsert_provision(
            act_db_id: str,
            provision_external_id: str,
            article: str,
            title: str,
            text_hash: str,
            metadata_json: dict[str, Any],
        ) -> str:
            nonlocal imported_provisions
            ex = conn.execute(
                "SELECT id FROM legal_provisions WHERE provision_id=?", (provision_external_id,)
            ).fetchone()
            meta = dict(metadata_json or {})
            if title:
                meta.setdefault("title", title)
            if ex:
                conn.execute(
                    "UPDATE legal_provisions SET article=?, text_hash=?, metadata=?, "
                    "updated_at=? WHERE id=?",
                    (article, text_hash, _json.dumps(meta, ensure_ascii=False), now, ex["id"]),
                )
                return str(ex["id"])
            pid = str(_uuid.uuid4())
            conn.execute(
                "INSERT INTO legal_provisions(id,act_id,provision_id,article,part,"
                "point,paragraph,text,text_hash,metadata,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    pid,
                    act_db_id,
                    provision_external_id,
                    article,
                    None,
                    None,
                    None,
                    "",
                    text_hash,
                    _json.dumps(meta, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            imported_provisions += 1
            return pid

        for path in files:
            code = _file_code_to_code(path.stem)
            if code not in KNOWN_CODES:
                continue
            codes.append(code)
            data = _read_law_json(path)
            act_external_id = f"ru:{code.lower()}"
            act_db_id = upsert_act(
                act_external_id,
                code,
                str(data.get("title") or code),
                {"source": "local_data_laws", "file": path.name, "snapshot_id": snapshot_id},
            )
            for item in data.get("articles", []):
                article = str(item.get("article") or "").strip()
                if not article:
                    continue
                provision_external_id = f"{act_external_id}:art:{article}"
                title = str(item.get("title") or "")
                text_hash = hashlib.sha256(f"{code}|{article}|{title}".encode()).hexdigest()
                prov_db_id = upsert_provision(
                    act_db_id,
                    provision_external_id,
                    article,
                    title,
                    text_hash,
                    {"source": "local_data_laws", "file": path.name, "snapshot_id": snapshot_id},
                )
                vf = _parse_date(item.get("valid_from"))
                vt = _parse_date(item.get("valid_to"))
                history_available = bool(vf or vt)
                edition_external_id = (
                    f"{provision_external_id}:ed:"
                    f"{vf.isoformat() if vf else 'na'}:"
                    f"{vt.isoformat() if vt else 'open'}"
                )
                ex_ed = conn.execute(
                    "SELECT id FROM legal_editions WHERE edition_id=?", (edition_external_id,)
                ).fetchone()
                if ex_ed is None:
                    record_src = (
                        f"{provision_external_id}|{vf}|{vt}|{history_available}|local_data_laws"
                    )
                    conn.execute(
                        "INSERT INTO legal_editions(id,provision_id,edition_id,"
                        "effective_from,effective_to,consolidation_status,source_status,"
                        "history_available,source_name,source_url,source_artifact_sha256,"
                        "retrieved_at,extractor_version,record_hash,limitations,metadata,"
                        "created_at,updated_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            str(_uuid.uuid4()),
                            prov_db_id,
                            edition_external_id,
                            vf.isoformat() if vf else None,
                            vt.isoformat() if vt else None,
                            "history_unverified"
                            if not history_available
                            else "derived_consolidation",
                            "secondary_dataset",
                            1 if history_available else 0,
                            "local_data_laws",
                            "",
                            manifest_hash,
                            now,
                            "laws.json.metadata.v1",
                            hashlib.sha256(record_src.encode("utf-8")).hexdigest(),
                            _json.dumps(
                                ["metadata_only_no_full_text", "edition_history_not_verified"],
                                ensure_ascii=False,
                            ),
                            _json.dumps(
                                {"snapshot_id": snapshot_id, "file": path.name}, ensure_ascii=False
                            ),
                            now,
                            now,
                        ),
                    )
                    imported_editions += 1

        # upsert snapshot
        coverage = {
            "codes": sorted(set(codes)),
            "acts": imported_acts,
            "provisions": imported_provisions,
            "editions_imported": imported_editions,
            "files": len(files),
        }
        limitations = [
            "local_registry_metadata_only",
            "no_full_provision_text",
            "history_unverified",
            "not_official_pravo_gov_snapshot",
        ]
        exs = conn.execute(
            "SELECT id FROM legal_source_snapshots WHERE snapshot_id=?", (snapshot_id,)
        ).fetchone()
        if exs:
            conn.execute(
                "UPDATE legal_source_snapshots SET manifest_hash=?, coverage_stats=?, "
                "limitations=?, metadata=?, retrieved_at=?, updated_at=? "
                "WHERE snapshot_id=?",
                (
                    manifest_hash,
                    _json.dumps(coverage, ensure_ascii=False),
                    _json.dumps(limitations, ensure_ascii=False),
                    _json.dumps({"laws_dir": str(laws_dir)}, ensure_ascii=False),
                    now,
                    now,
                    snapshot_id,
                ),
            )
        else:
            conn.execute(
                "INSERT INTO legal_source_snapshots(id,snapshot_id,provider,retrieved_at,"
                "manifest_hash,coverage_stats,limitations,metadata,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    str(_uuid.uuid4()),
                    snapshot_id,
                    "local",
                    now,
                    manifest_hash,
                    _json.dumps(coverage, ensure_ascii=False),
                    _json.dumps(limitations, ensure_ascii=False),
                    _json.dumps({"laws_dir": str(laws_dir)}, ensure_ascii=False),
                    now,
                    now,
                ),
            )
        conn.commit()
        return {
            "snapshot_id": snapshot_id,
            "manifest_hash": manifest_hash,
            "codes": sorted(set(codes)),
            "acts": imported_acts,
            "provisions": imported_provisions,
            "editions_imported": imported_editions,
        }
    except Exception:
        with contextlib.suppress(Exception):
            conn.rollback()
        return None
    finally:
        with contextlib.suppress(Exception):
            conn.close()
